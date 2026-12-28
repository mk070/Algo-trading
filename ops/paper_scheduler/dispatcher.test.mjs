import test from "node:test";
import assert from "node:assert/strict";
import calendar from "./calendar.mjs";
import { planDispatch, dispatchOnce } from "./dispatcher.mjs";
import { d1Ledger } from "./worker_candidate.mjs";
const t = (s) => Date.parse(s);
const first = t("2026-12-28T04:02:00Z");
const env = { LIVE_DISPATCH: "true", PRIMARY_CLOCK: "external",
  ACTIVE_FROM_UTC: "2026-12-28T00:00:00Z", GITHUB_ACTIONS_TOKEN: "fixture-token" };

function fixture() {
  const keys = new Set(), finishes = [], calls = [];
  return { keys, finishes, calls, calendar, now: () => first + 1000,
    async claim(p) { if (keys.has(p.slotKey)) return false; keys.add(p.slotKey); return true; },
    async finish(p, result) { finishes.push([p, result]); },
    async fetchImpl(url, options) {
      calls.push([url, options]);
      return { status: 200, async json() { return { workflow_run_id: 42 }; } };
    }
  };
}

test("exact current frozen UTC slots: 24 FNO, two Swing", () => {
  const start = t("2026-12-28T00:00:00Z"); const counts = { fno: 0, swing: 0 };
  for (let i = 0; i < 1440; i++) {
    const at = start + i * 60000, p = planDispatch(at, at, calendar);
    if (p.kind) counts[p.kind]++;
  }
  assert.deepEqual(counts, { fno: 24, swing: 2 });
  assert.equal(planDispatch(t("2026-12-28T09:47:00Z"), t("2026-12-28T09:47:30Z"), calendar).kind, "fno");
});
test("reject holiday, special, weekend, unknown year and wrong minute", () => {
  for (const stamp of ["2026-12-25T04:02:00Z", "2027-10-29T04:02:00Z", "2026-12-27T04:02:00Z",
                       "2028-01-03T04:02:00Z", "2026-12-28T04:00:00Z"]) {
    assert.equal(planDispatch(t(stamp), t(stamp), calendar).kind, undefined);
  }
});
test("late and future triggers never drift into another slot", () => {
  for (const now of [first - 1, first + 180000, first + 15*60000, first + 24*3600000])
    assert.equal(planDispatch(first, now, calendar).reason, "STALE_OR_FUTURE_INTENDED_SLOT");
  assert.equal(planDispatch(first + 1, first + 1, calendar).reason, "INVALID_SLOT");
});
test("dry run defaults: no claim, no network", async () => {
  const f = fixture(); const r = await dispatchOnce(first, {}, f);
  assert.equal(r.status, "DRY_RUN"); assert.equal(f.keys.size, 0); assert.equal(f.calls.length, 0);
});
test("must be explicit effective single-primary and have credential", async () => {
  const f = fixture();
  assert.equal((await dispatchOnce(first, { ...env, ACTIVE_FROM_UTC: "2026-12-29T00:00:00Z" }, f)).reason, "ACTIVATION_NOT_EFFECTIVE");
  assert.equal((await dispatchOnce(first, { ...env, GITHUB_ACTIONS_TOKEN: "" }, f)).reason, "MISSING_SCOPED_CREDENTIAL_OR_DURABLE_CLAIM");
  assert.equal(f.calls.length, 0);
});
test("one claim and bounded dispatch with run receipt; duplicate cannot re-dispatch", async () => {
  const f = fixture();
  const rs = await Promise.all([dispatchOnce(first, env, f), dispatchOnce(first, env, f)]);
  assert.deepEqual(rs.map(v=>v.status).sort(), ["ACCEPTED","ALREADY_CLAIMED"]);
  assert.equal(f.calls.length, 1); assert.equal(f.finishes[0][1].runId, 42);
  assert.match(f.calls[0][0], /api.github.com\/repos\/mk070\/Algo-trading\/actions\/workflows\/fno_signals.yml\/dispatches$/);
  const body = JSON.parse(f.calls[0][1].body);
  assert.equal(body.inputs.intended_at, "2026-12-28T04:02:00.000Z");
  assert.equal(body.inputs.preflight_only, false);
  assert.equal(f.calls[0][1].redirect, "error");
});
test("claim failure is fail-closed before any network; expired during claim no POST", async () => {
  const f=fixture(); let r=await dispatchOnce(first, env, {...f, async claim(){ throw Error("test"); }});
  assert.equal(r.status,"CLAIM_UNAVAILABLE"); assert.equal(f.calls.length,0);
  let count=0; r=await dispatchOnce(first,env,{...f,now:()=>count++===0?first:first+180001});
  assert.equal(r.status,"EXPIRED_AFTER_CLAIM"); assert.equal(f.calls.length,0);
});
test("ambiguous request and receipt audit failure cannot trigger repeat", async () => {
  const f=fixture();
  let r=await dispatchOnce(first,env,{...f,async fetchImpl(){ throw Error("request unknown"); }});
  assert.equal(r.status,"DISPATCH_UNKNOWN");
  r=await dispatchOnce(first,env,f); assert.equal(r.status,"ALREADY_CLAIMED");
  const f2=fixture(); r=await dispatchOnce(first,env,{...f2,async finish(){throw Error("audit unavailable");}});
  assert.equal(r.status,"AUDIT_UPDATE_UNAVAILABLE");
  assert.equal((await dispatchOnce(first,env,f2)).status,"ALREADY_CLAIMED");
  assert.equal(f2.calls.length,1);
});
test("204 or an unreadable 200 only proves dispatch accepted unlinked", async () => {
  for (const res of [{status:204},{status:200,async json(){throw Error("malformed receipt");}}]) {
    const f=fixture(); assert.equal((await dispatchOnce(first,env,{...f,async fetchImpl(){return res;}})).status,"ACCEPTED_UNLINKED");
  }
});
test("non-200/204 does not retry, does not imply runner failure or success", async () => {
  const f=fixture(); let n=0;
  const deps={...f,async fetchImpl(){n++;return {status:429};}};
  assert.equal((await dispatchOnce(first,env,deps)).status,"REJECTED_OR_UNKNOWN");
  assert.equal((await dispatchOnce(first,env,deps)).status,"ALREADY_CLAIMED");
  assert.equal(n,1);
});
test("D1 adapter checks atomic claim result, binds data, requires exact write", async () => {
  const calls=[]; let changes=1;
  const db={prepare(sql){return {bind(...args){calls.push([sql,args]);return {async run(){return {success:true,meta:{changes}};}};}};}};
  const ledger=d1Ledger(db), p=planDispatch(first,first,calendar);
  assert.equal(await ledger.claim(p,"fixture-clock"),true);
  changes=0; assert.equal(await ledger.claim(p,"fixture-clock"),false);
  changes=1; await ledger.finish(p,{status:"ACCEPTED",httpStatus:200,runId:42});
  assert.match(calls[0][0], /ON CONFLICT\(slot_key\) DO NOTHING/);
  assert.equal(calls[0][1][0],p.slotKey);
  changes=0; await assert.rejects(ledger.finish(p,{status:"ACCEPTED",httpStatus:200,runId:42}));
});
