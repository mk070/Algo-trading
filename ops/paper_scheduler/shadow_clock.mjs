/**
 * Credential-free timing pilot only. No dispatch, provider request or paper write.
 * Store one compact timing row for each valid intended slot, including duplicates.
 * No schedule is registered by this module.
 */
import { planDispatch } from "./dispatcher.mjs";

const minute = 60_000;
const limits = { fno: 3 * minute, swing: 5 * minute };

export function classifyShadow(scheduledMs, receivedMs, calendar) {
  // Validate the intended minute and calendar independently of actual delay.
  // Late arrivals are evidence of clock failure, not permission to run.
  const intended = planDispatch(scheduledMs, scheduledMs, calendar);
  if (!intended.kind) return { status: "IGNORED", reason: intended.reason };
  if (!Number.isSafeInteger(receivedMs) || !Number.isFinite(new Date(receivedMs).valueOf()))
    return { status: "IGNORED", reason: "INVALID_RECEIPT_TIME" };
  const lagMs = receivedMs - scheduledMs;
  const status = lagMs < 0 ? "EARLY" : lagMs < limits[intended.kind] ? "ON_TIME" : "LATE";
  return {
    status,
    kind: intended.kind,
    slotKey: intended.slotKey,
    intendedAt: intended.intendedAt,
    receivedAt: new Date(receivedMs).toISOString(),
    lagMs
  };
}

export async function recordShadow(scheduledMs, receivedMs, calendar, saveTiming) {
  const timing = classifyShadow(scheduledMs, receivedMs, calendar);
  if (timing.status === "IGNORED") return timing;
  if (typeof saveTiming !== "function") return { ...timing, audit: "UNAVAILABLE" };
  try {
    if ((await saveTiming(timing)) !== true) return { ...timing, audit: "UNAVAILABLE" };
  } catch {
    return { ...timing, audit: "UNAVAILABLE" };
  }
  return { ...timing, audit: "RECORDED" };
}

export function expectedShadowSlots(day, calendar) {
  if (typeof day !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(day)) throw new Error("Expected UTC YYYY-MM-DD");
  const at = Date.parse(day + "T00:00:00Z");
  if (!Number.isFinite(at) || new Date(at).toISOString().slice(0, 10) !== day)
    throw new Error("Invalid UTC date");
  const slots = [];
  for (let offset = 0; offset < 1440; offset++) {
    const scheduledMs = at + offset * minute;
    const plan = planDispatch(scheduledMs, scheduledMs, calendar);
    if (plan.kind) slots.push({ ...plan, scheduledMs, deadlineMs: scheduledMs + limits[plan.kind] });
  }
  return slots;
}

function validRow(row, slot, asOfMs) {
  if (row.kind !== slot.kind || row.intended_at !== slot.intendedAt) return false;
  const counters = [row.receipts, row.early_receipts, row.on_time_receipts, row.late_receipts];
  if (!counters.every(n => Number.isSafeInteger(n) && n >= 0) || counters[0] < 1 ||
      counters[0] !== counters[1] + counters[2] + counters[3]) return false;
  const first = Date.parse(row.first_received_at), last = Date.parse(row.last_received_at);
  if (!Number.isFinite(first) || !Number.isFinite(last) || first > last || last > asOfMs || new Date(first).toISOString() !== row.first_received_at || new Date(last).toISOString() !== row.last_received_at) return false;
  if (counters[0] === 1 && first !== last) return false;
  if ((first < slot.scheduledMs) !== (counters[1] > 0)) return false;
  if ((last >= slot.deadlineMs) !== (counters[3] > 0)) return false;
  if (((first >= slot.scheduledMs && first < slot.deadlineMs) || (last >= slot.scheduledMs && last < slot.deadlineMs)) && counters[2] === 0) return false;
  if (first >= slot.deadlineMs || last < slot.scheduledMs) {
    if (counters[2] !== 0) return false;
  } else if (first >= slot.scheduledMs && last < slot.deadlineMs && counters[2] !== counters[0]) return false;
  return true;
}

/** Offline local analysis only: "ON_TIME" is timing evidence, never paper evaluation. */
export function summarizeShadow(day, rows, asOfMs, calendar) {
  if (!Array.isArray(rows) || !Number.isSafeInteger(asOfMs) || !Number.isFinite(new Date(asOfMs).valueOf()))
    throw new Error("Invalid shadow report input");
  const slots = expectedShadowSlots(day, calendar);
  const expected = new Map(slots.map(s => [s.slotKey, s]));
  const rowsByKey = new Map();
  for (const row of rows) {
    const slot = expected.get(row?.slot_key);
    if (!slot || rowsByKey.has(row.slot_key) || !validRow(row, slot, asOfMs))
      throw new Error("Unexpected, duplicate or invalid shadow audit row");
    rowsByKey.set(row.slot_key, row);
  }
  const tally = () => ({ expected: 0, due: 0, onTime: 0, lateOnly: 0, earlyOnly: 0, missing: 0, waiting: 0, future: 0, duplicates: 0 });
  const counts = { fno: tally(), swing: tally() };
  const detail = slots.map(slot => {
    const row = rowsByKey.get(slot.slotKey), c = counts[slot.kind];
    c.expected++;
    c.duplicates += row ? row.receipts - 1 : 0;
    let result;
    if (slot.scheduledMs > asOfMs) {
      c.future++;
      result = "FUTURE";
    } else {
      // A slot is due only once its entire admission window has elapsed.
      // This preserves neither future slots nor waiting slots as missing.
      if (asOfMs >= slot.deadlineMs || row?.on_time_receipts > 0) c.due++;
      if (row?.on_time_receipts > 0) { c.onTime++; result = "ON_TIME"; }
      else if (asOfMs < slot.deadlineMs) { c.waiting++; result = "WAITING"; }
      else if (row?.late_receipts > 0) { c.lateOnly++; result = "LATE_ONLY"; }
      else if (row?.early_receipts > 0) { c.earlyOnly++; result = "EARLY_ONLY"; }
      else { c.missing++; result = "MISSING"; }
    }
    return { intendedAt: slot.intendedAt, kind: slot.kind, result, receipts: row?.receipts ?? 0 };
  });
  const verifiedYear = calendar?.known_years?.includes(Number(day.slice(0, 4)));
  const calendarStatus = !verifiedYear ? "UNVERIFIED_YEAR" : slots.length ? "REGULAR_BY_REPOSITORY_CALENDAR" : "NO_ELIGIBLE_BY_REPOSITORY_CALENDAR";
  return { day, asOfUtc: new Date(asOfMs).toISOString(), calendarStatus, counts, detail, evidence: "SHADOW_TIMING_ONLY_NOT_PAPER_EXECUTION" };
}


