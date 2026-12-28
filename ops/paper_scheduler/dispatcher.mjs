/**
 * Optional external clock; NOT deployed and NOT connected to market data.
 * Claims an intended slot before ONE GitHub workflow dispatch. A dispatch
 * receipt is never a report that the runner, provider or paper evaluator ran.
 */
const REPO = "mk070/Algo-trading";
const REF = "main";
const LIMIT = { fno: 3 * 60_000, swing: 5 * 60_000 };
const WORKFLOWS = { fno: "fno_signals.yml", swing: "lab_nightly.yml" };

export function planDispatch(scheduledMs, nowMs, calendar) {
  if (!Number.isSafeInteger(scheduledMs) || !Number.isSafeInteger(nowMs) || scheduledMs % 60_000 !== 0)
    return { reason: "INVALID_SLOT" };
  const d = new Date(scheduledMs);
  if (!Number.isFinite(d.valueOf())) return { reason: "INVALID_SLOT" };
  const day = d.toISOString().slice(0, 10);
  if (!calendar?.known_years?.includes(d.getUTCFullYear()) ||
      !Array.isArray(calendar.closures) || !Array.isArray(calendar.special) ||
      d.getUTCDay() === 0 || d.getUTCDay() === 6 || calendar.closures.includes(day) || calendar.special.includes(day))
    return { reason: "UNVERIFIED_OR_NONREGULAR_NSE_SESSION" };
  const h = d.getUTCHours(), m = d.getUTCMinutes();
  const kind = h >= 4 && h <= 9 && [2, 17, 32, 47].includes(m) ? "fno" :
    [11, 13].includes(h) && m === 45 ? "swing" : null;
  if (!kind) return { reason: "NOT_CONFIGURED_SLOT" };
  const lag = nowMs - scheduledMs;
  if (lag < 0 || lag >= LIMIT[kind]) return { reason: "STALE_OR_FUTURE_INTENDED_SLOT" };
  const intendedAt = d.toISOString();
  return { kind, workflow: WORKFLOWS[kind], intendedAt, slotKey: kind + ":" + intendedAt };
}

export async function dispatchOnce(scheduledMs, env, { calendar, claim, finish, fetchImpl = fetch, now = Date.now } = {}) {
  const planned = planDispatch(scheduledMs, now(), calendar);
  if (!planned.kind) return { status: "SKIPPED", reason: planned.reason };
  const base = { slotKey: planned.slotKey, intendedAt: planned.intendedAt, kind: planned.kind };
  // Both gates require deliberate configuration; code has no public HTTP trigger.
  if (env?.LIVE_DISPATCH !== "true" || env?.PRIMARY_CLOCK !== "external")
    return { ...base, status: "DRY_RUN" };
  const activationValue = env.ACTIVE_FROM_UTC || "";
  const activate = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{3})?Z$/.test(activationValue) ? Date.parse(activationValue) : NaN;
  if (!Number.isFinite(activate) || scheduledMs < activate)
    return { ...base, status: "SKIPPED", reason: "ACTIVATION_NOT_EFFECTIVE" };
  if (typeof env.GITHUB_ACTIONS_TOKEN !== "string" || !env.GITHUB_ACTIONS_TOKEN.trim() ||
      typeof claim !== "function" || typeof finish !== "function")
    return { ...base, status: "SKIPPED", reason: "MISSING_SCOPED_CREDENTIAL_OR_DURABLE_CLAIM" };
  let claimed;
  try { claimed = await claim(planned, new Date(now()).toISOString()); }
  catch { return { ...base, status: "CLAIM_UNAVAILABLE" }; }
  if (claimed !== true) return { ...base, status: claimed === false ? "ALREADY_CLAIMED" : "CLAIM_UNAVAILABLE" };
  const done = async (status, httpStatus = null, runId = null) => {
    try {
      await finish(planned, { status, httpStatus, runId });
      return { ...base, status, httpStatus, runId };
    } catch {
      // Existing durable claim remains consumed. Do not retry the POST.
      return { ...base, status: "AUDIT_UPDATE_UNAVAILABLE", originalStatus: status, httpStatus, runId };
    }
  };
  if (!planDispatch(scheduledMs, now(), calendar).kind) return done("EXPIRED_AFTER_CLAIM");
  let res;
  try {
    res = await fetchImpl("https://api.github.com/repos/" + REPO + "/actions/workflows/" + planned.workflow + "/dispatches", {
      method: "POST", redirect: "error", signal: AbortSignal.timeout(15_000),
      headers: {
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + env.GITHUB_ACTIONS_TOKEN,
        "X-GitHub-Api-Version": "2026-03-10",
        "Content-Type": "application/json", "User-Agent": "algo-paper-scheduler"
      },
      body: JSON.stringify({ ref: REF, inputs: { preflight_only: false, intended_at: planned.intendedAt } })
    });
  } catch {
    return done("DISPATCH_UNKNOWN");
  }
  if (res.status === 204) return done("ACCEPTED_UNLINKED", 204);
  if (res.status !== 200) return done("REJECTED_OR_UNKNOWN", res.status);
  let runId = null;
  try {
    const receipt = await res.json();
    if (Number.isSafeInteger(receipt?.workflow_run_id) && receipt.workflow_run_id > 0) runId = receipt.workflow_run_id;
  } catch { /* a dispatch response can be accepted without readable metadata */ }
  return done(runId ? "ACCEPTED" : "ACCEPTED_UNLINKED", 200, runId);
}
