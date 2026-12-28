/**
 * Separately deployable SHADOW clock candidate, intentionally NOT configured.
 * No HTTP handler, external fetch, token access or paper endpoint present.
 * The only optional external write is the isolated shadow timing table.
 */
import calendar from "./calendar.mjs";
import { recordShadow } from "./shadow_clock.mjs";

export function shadowLedger(db) {
  return async function save(timing) {
    const early = timing.status === "EARLY" ? 1 : 0;
    const onTime = timing.status === "ON_TIME" ? 1 : 0;
    const late = timing.status === "LATE" ? 1 : 0;
    const result = await db.prepare(
      "INSERT INTO shadow_timing (slot_key, kind, intended_at, first_received_at, last_received_at, receipts, early_receipts, on_time_receipts, late_receipts) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?) ON CONFLICT(slot_key) DO UPDATE SET first_received_at=MIN(first_received_at, excluded.first_received_at), last_received_at=MAX(last_received_at, excluded.last_received_at), receipts=receipts+1, early_receipts=early_receipts+excluded.early_receipts, on_time_receipts=on_time_receipts+excluded.on_time_receipts, late_receipts=late_receipts+excluded.late_receipts"
    ).bind(timing.slotKey, timing.kind, timing.intendedAt, timing.receivedAt, timing.receivedAt, early, onTime, late).run();
    return result.success === true && result.meta?.changes === 1;
  };
}

export default {
  async scheduled(controller, env) {
    // Capture actual start before DB availability or logging. Only the known
    // original intended timestamp may be compared. Never use Date.now() to
    // synthesize a missing intended minute.
    const receivedMs = Date.now();
    const receipt = await recordShadow(controller.scheduledTime, receivedMs, calendar, env.SHADOW_TIMING ? shadowLedger(env.SHADOW_TIMING) : undefined);
    console.log(JSON.stringify(receipt));
    if (receipt.audit === "UNAVAILABLE") throw new Error("Shadow evidence storage unavailable");
  }
};
