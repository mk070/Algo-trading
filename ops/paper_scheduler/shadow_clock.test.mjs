import test from "node:test";
import assert from "node:assert/strict";
import calendar from "./calendar.mjs";
import { classifyShadow, recordShadow, expectedShadowSlots, summarizeShadow } from "./shadow_clock.mjs";
import worker, { shadowLedger } from "./shadow_worker.mjs";
import { dispatchOnce } from "./dispatcher.mjs";

const parse = Date.parse;
const date = "2026-12-29";
const first = parse(date + "T04:02:00Z");
const fullDay = parse(date + "T23:59:59Z");
const slots = expectedShadowSlots(date, calendar);

function fixtures(rows = new Map()) {
  return {
    rows,
    async save(r) {
      const existing = rows.get(r.slotKey) || {
        slot_key: r.slotKey, kind: r.kind, intended_at: r.intendedAt,
        first_received_at: r.receivedAt, last_received_at: r.receivedAt,
        receipts: 0, early_receipts: 0, on_time_receipts: 0, late_receipts: 0
      };
      existing.first_received_at = [existing.first_received_at, r.receivedAt].sort()[0];
      existing.last_received_at = [existing.last_received_at, r.receivedAt].sort()[1];
      existing.receipts++;
      if (r.status === "EARLY") existing.early_receipts++;
      if (r.status === "ON_TIME") existing.on_time_receipts++;
      if (r.status === "LATE") existing.late_receipts++;
      rows.set(r.slotKey, existing); return true;
    },
    report(asOf = fullDay) { return summarizeShadow(date, [...rows.values()], asOf, calendar); }
  };
}

test("Dec 29 regular session exact 24 F&O and two Swing; holiday and unknown year suppressed", () => {
  assert.equal(slots.filter(s => s.kind === "fno").length, 24);
  assert.equal(slots.filter(s => s.kind === "swing").length, 2);
  assert.equal(slots[0].intendedAt, "2026-12-29T04:02:00.000Z");
  assert.equal(slots.filter(s => s.kind === "fno").at(-1).intendedAt, "2026-12-29T09:47:00.000Z");
  assert.equal(slots.at(-1).intendedAt, "2026-12-29T13:45:00.000Z");
  assert.deepEqual(expectedShadowSlots("2026-12-25", calendar), []);
  assert.deepEqual(expectedShadowSlots("2028-01-03", calendar), []);
  assert.throws(() => expectedShadowSlots("2026-02-30", calendar));
});

test("shadow classification retains original intended time and never converts stale delivery to a later slot", () => {
  assert.equal(classifyShadow(first, first - 1, calendar).status, "EARLY");
  assert.equal(classifyShadow(first, first + 179999, calendar).status, "ON_TIME");
  assert.equal(classifyShadow(first, first + 180000, calendar).status, "LATE");
  let result = classifyShadow(first, first + 15 * 60000, calendar);
  assert.equal(result.status, "LATE"); assert.equal(result.intendedAt, "2026-12-29T04:02:00.000Z");
  assert.equal(classifyShadow(first + 1, first, calendar).status, "IGNORED");
  assert.equal(classifyShadow(first, Number.NaN, calendar).status, "IGNORED");
  const swing = parse(date + "T11:45:00Z");
  assert.equal(classifyShadow(swing, swing + 299999, calendar).status, "ON_TIME");
  assert.equal(classifyShadow(swing, swing + 300000, calendar).status, "LATE");
});

test("shadow records audit success only after durable timing acknowledgement, not live claim", async () => {
  const f = fixtures();
  assert.equal((await recordShadow(first, first, calendar, f.save)).audit, "RECORDED");
  assert.equal((await recordShadow(first, first + 180000, calendar, f.save)).audit, "RECORDED");
  assert.equal(f.rows.size, 1);
  const row = [...f.rows.values()][0];
  assert.equal(row.receipts, 2); assert.equal(row.on_time_receipts, 1);
  assert.equal(row.late_receipts, 1);
  assert.equal((await recordShadow(first, first, calendar)).audit, "UNAVAILABLE");
  assert.equal((await recordShadow(first, first, calendar, async () => { throw Error("storage unavailable"); })).audit, "UNAVAILABLE");
});

test("synthetic full-day independent clock: all slots on time, no paper evidence implied", async () => {
  const f = fixtures();
  for (const s of slots) await recordShadow(s.scheduledMs, s.scheduledMs + 8000, calendar, f.save);
  const report = f.report();
  assert.deepEqual(report.counts.fno, { expected: 24, due: 24, onTime: 24, lateOnly: 0, earlyOnly: 0, missing: 0, waiting: 0, future: 0, duplicates: 0 });
  assert.equal(report.counts.swing.onTime, 2);
  assert.equal(report.evidence, "SHADOW_TIMING_ONLY_NOT_PAPER_EXECUTION");
});

test("synthetic habitual 15-minute jitter misses every F&O dispatch admission; one missing, one duplicate", async () => {
  const f = fixtures();
  const fno = slots.filter(s => s.kind === "fno");
  for (const s of fno.slice(0, -1)) await recordShadow(s.scheduledMs, s.scheduledMs + 15 * 60000, calendar, f.save);
  await recordShadow(first, first + 16 * 60000, calendar, f.save);
  const report = f.report();
  assert.equal(report.counts.fno.expected, 24);
  assert.equal(report.counts.fno.onTime, 0);
  assert.equal(report.counts.fno.lateOnly, 23);
  assert.equal(report.counts.fno.missing, 1);
  assert.equal(report.counts.fno.duplicates, 1);
  assert.equal(report.counts.swing.missing, 2);
});

test("early-only, future and waiting slots are distinguished from elapsed missing slots", async () => {
  const f = fixtures();
  await recordShadow(first, first - 1, calendar, f.save);
  let report = f.report(first + 1000);
  assert.equal(report.counts.fno.waiting, 1);
  assert.equal(report.counts.fno.future, 23);
  assert.equal(report.counts.fno.missing, 0);
  report = f.report(first + 180000);
  assert.equal(report.counts.fno.earlyOnly, 1);
  assert.equal(report.counts.fno.due, 1);
  assert.equal(report.counts.fno.future, 23);
});

test("shadow report rejects fabricated or contradictory audit rows and timestamp strings", async () => {
  const f = fixtures();
  await recordShadow(first, first + 1000, calendar, f.save);
  const row = [...f.rows.values()][0];
  for (const bad of [
    { ...row, receipts: 5 }, { ...row, kind: "swing" },
    { ...row, on_time_receipts: 0, late_receipts: 1 },
    { ...row, first_received_at: "2026-12-29T04:02:01+00:00" }
  ]) assert.throws(() => summarizeShadow(date, [bad], fullDay, calendar));
  assert.throws(() => summarizeShadow(date, [row,row], fullDay, calendar));
  assert.throws(() => summarizeShadow(date, [row], first, calendar));
});

test("mature optional live dispatcher remains dry-run with no claim/HTTP even at every shadow slot", async () => {
  const called = [];
  for (const s of slots) {
    const r = await dispatchOnce(s.scheduledMs, {}, {
      calendar, now: () => s.scheduledMs,
      claim: async () => {called.push("claim"); throw Error("must not");},
      finish: async () => {called.push("finish"); throw Error("must not");},
      fetchImpl: async () => {called.push("fetch"); throw Error("must not");}
    });
    assert.equal(r.status, "DRY_RUN");
  }
  assert.deepEqual(called, []);
});

test("shadow worker can't dispatch even when passed live-dispatch settings; separate timing table only", async () => {
  const originalNow = Date.now, originalFetch = globalThis.fetch, originalLog = console.log;
  const calls = [];
  Date.now = () => first + 1500;
  globalThis.fetch = async () => { throw Error("network must NEVER run"); };
  console.log = () => {};
  const db = { prepare(sql) { return {bind(...args) {calls.push([sql,args]); return {async run(){return {success:true,meta:{changes:1}};}};}};} };
  try {
    await worker.scheduled({ scheduledTime: first }, {
      LIVE_DISPATCH: "true", PRIMARY_CLOCK: "external", GITHUB_ACTIONS_TOKEN: "fixture-ignored", SHADOW_TIMING: db
    });
    assert.equal(calls.length, 1);
    assert.match(calls[0][0], /INSERT INTO shadow_timing/);
    assert.doesNotMatch(calls[0][0], /dispatch_claim/);
    assert.equal(calls[0][1].includes("fixture-ignored"), false);
    const failed = shadowLedger({prepare(){return {bind(){return {async run(){return {success:false};}};}};}});
    assert.equal(await failed(classifyShadow(first,first,calendar)), false);
    await assert.rejects(worker.scheduled({scheduledTime:first}, {}), /storage unavailable/);
  } finally { Date.now = originalNow; globalThis.fetch = originalFetch; console.log = originalLog; }
});

test("shadow report distinguishes unknown calendar year from known nonregular session", () => {
  assert.equal(summarizeShadow("2028-01-03", [], parse("2028-01-03T23:59:59Z"), calendar).calendarStatus, "UNVERIFIED_YEAR");
  assert.equal(summarizeShadow("2026-12-25", [], parse("2026-12-25T23:59:59Z"), calendar).calendarStatus, "NO_ELIGIBLE_BY_REPOSITORY_CALENDAR");
});

test("real in-memory SQLite schema verifies D1 SQL duplicate counting and chronological bounds", async (ctx) => {
  let DatabaseSync;
  try { ({DatabaseSync} = await import("node:sqlite")); }
  catch { ctx.skip("Node built-in SQLite unavailable"); return; }
  const {readFileSync} = await import("node:fs");
  const db = new DatabaseSync(":memory:");
  try {
    db.exec(readFileSync(new URL("./shadow_schema.sql", import.meta.url), "utf8"));
    const adapter = { prepare(sql) {return {bind(...args) {return {async run() {
      const write = db.prepare(sql).run(...args);
      return {success:true,meta:{changes:Number(write.changes)}};
    }};}};} };
    const save = shadowLedger(adapter);
    for (const timestamp of [first+180001,first+1000,first-1000,first+2000]) {
      assert.equal((await recordShadow(first,timestamp,calendar,save)).audit, "RECORDED");
    }
    const rows = db.prepare("SELECT * FROM shadow_timing ORDER BY slot_key").all();
    assert.equal(rows.length, 1);
    assert.equal(rows[0].receipts, 4);
    assert.equal(rows[0].on_time_receipts, 2);
    assert.equal(rows[0].early_receipts, 1);
    assert.equal(rows[0].late_receipts, 1);
    assert.equal(rows[0].first_received_at, new Date(first-1000).toISOString());
    assert.equal(rows[0].last_received_at, new Date(first+180001).toISOString());
    const report = summarizeShadow(date, rows, fullDay, calendar);
    assert.equal(report.counts.fno.onTime, 1);
    assert.equal(report.counts.fno.duplicates, 3);
  } finally { db.close(); }
});
