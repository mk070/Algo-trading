// Cloudflare Worker adapter, intentionally no deploy config, cron registration,
// or credential. Calls GitHub's dispatch API, not Render or market providers.
import calendar from "./calendar.mjs";
import { dispatchOnce } from "./dispatcher.mjs";

export function d1Ledger(db) {
  return {
    async claim(planned, claimedAt) {
      const result = await db.prepare(
        "INSERT INTO dispatch_claim (slot_key, intended_at, claimed_at, outcome) VALUES (?, ?, ?, 'CLAIMED') ON CONFLICT(slot_key) DO NOTHING"
      ).bind(planned.slotKey, planned.intendedAt, claimedAt).run();
      if (result.success !== true || ![0, 1].includes(result.meta?.changes)) throw Error("Claim unavailable");
      return result.meta.changes === 1;
    },
    async finish(planned, receipt) {
      const result = await db.prepare(
        "UPDATE dispatch_claim SET outcome=?, http_status=?, workflow_run_id=? WHERE slot_key=? AND outcome='CLAIMED'"
      ).bind(receipt.status, receipt.httpStatus, receipt.runId, planned.slotKey).run();
      if (result.success !== true || result.meta?.changes !== 1) throw Error("Outcome unavailable");
    }
  };
}

export default {
  async scheduled(controller, env) {
    const ledger = env.CLAIMS ? d1Ledger(env.CLAIMS) : {};
    const receipt = await dispatchOnce(controller.scheduledTime, env, { calendar, ...ledger });
    // Small, credential-free receipt. No private backend response or URL.
    console.log(JSON.stringify(receipt));
    if (["CLAIM_UNAVAILABLE", "DISPATCH_UNKNOWN", "REJECTED_OR_UNKNOWN", "AUDIT_UPDATE_UNAVAILABLE"].includes(receipt.status))
      throw new Error("Paper schedule dispatch not verified; no blind retry");
  }
};
