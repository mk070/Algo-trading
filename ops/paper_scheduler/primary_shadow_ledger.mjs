/**
 * LOCAL TIMING-SHADOW prototype. No network path, provider credentials,
 * strategy access, external database adapter, broker or paper invocation.
 * SQLite is a durable reference implementation to test lease/CAS semantics;
 * it is NOT a shared hosted ledger or a production migration.
 */
import {DatabaseSync} from "node:sqlite";
import {existsSync,lstatSync,openSync,closeSync,realpathSync} from "node:fs";
import {basename,isAbsolute} from "node:path";
import {planDispatch} from "./dispatcher.mjs";
import {expectedShadowSlots} from "./shadow_clock.mjs";

const MODE="TIMING_SHADOW_ONLY";
const SCOPE="nitiarc-paper-clock-shadow-v1";
const LEASE_MS=90_000;
const MAX_SKEW_MS=2_000;
const idOK=value=>typeof value==="string"&&/^[A-Za-z0-9:_-]{1,160}$/.test(value);
const clockOK=value=>Number.isSafeInteger(value)&&value>=0&&Number.isFinite(new Date(value).valueOf());
const sameToken=(token,row)=>token&&token.scope===SCOPE&&token.owner===row.owner&&token.fence===row.fence;
const result=(status,extra={})=>({status,evidence:"LOCAL_SHADOW_TIMING_ONLY",...extra});

const SCHEMA=`
CREATE TABLE control(id INTEGER PRIMARY KEY CHECK(id=1), marker TEXT NOT NULL, version INTEGER NOT NULL);
INSERT INTO control VALUES(1,'nitiarc-paper-clock-shadow-v1',1);
CREATE TABLE lease(id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT, fence INTEGER NOT NULL,
 expiry_ms INTEGER NOT NULL, highwater_ms INTEGER NOT NULL,
 CHECK(fence>=0), CHECK(expiry_ms>=0), CHECK(highwater_ms>=0));
INSERT INTO lease VALUES(1,NULL,0,0,0);
CREATE TABLE heartbeat(id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT NOT NULL,
 fence INTEGER NOT NULL, beat_ms INTEGER NOT NULL);
CREATE TABLE slot_event(slot_key TEXT PRIMARY KEY, intended_ms INTEGER NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('fno','swing')), invocation_id TEXT NOT NULL UNIQUE,
 owner TEXT NOT NULL, fence INTEGER NOT NULL, claimed_ms INTEGER NOT NULL,
 outcome TEXT NOT NULL CHECK(outcome IN ('CLAIMED','TIMING_RECORDED')),
 completed_ms INTEGER, CHECK((outcome='CLAIMED' AND completed_ms IS NULL) OR
 (outcome='TIMING_RECORDED' AND completed_ms IS NOT NULL)));
`;

function requireShadowFile(path){
  if(typeof path!=="string"||!isAbsolute(path)||!basename(path).endsWith(".shadow.sqlite"))
    throw Error("Explicit local .shadow.sqlite fixture path required");
}
function markerOK(db){
  const row=db.prepare("SELECT marker,version FROM control WHERE id=1").get();
  return row?.marker===SCOPE&&row?.version===1;
}

/** Test/local preparation only. Never creates a file implicitly or overwrites one. */
export function createLocalShadowFixture(path,{mode}={}){
  if(mode!==MODE)throw Error("Disabled by default");
  requireShadowFile(path);
  const fd=openSync(path,"wx");closeSync(fd);
  const db=new DatabaseSync(path);
  try{db.exec(SCHEMA);}finally{db.close();}
}

export function openLocalShadowLedger(path,{mode,authorityClock,calendar}={}){
  // No storage opens unless explicitly enabled for this local shadow mode.
  if(mode!==MODE)return {status:"DISABLED"};
  requireShadowFile(path);
  if(!existsSync(path)||!lstatSync(path).isFile()||lstatSync(path).isSymbolicLink())
    return {status:"STORAGE_NOT_INITIALIZED"};
  const resolved=realpathSync(path);
  requireShadowFile(resolved);
  let db;
  try{
    db=new DatabaseSync(resolved);
    if(!markerOK(db))throw Error("Unexpected marker");
    db.exec("PRAGMA busy_timeout=250");
  }catch{
    try{db?.close()}catch{}
    return {status:"STORAGE_NOT_INITIALIZED"};
  }
  // SQLite's clock is local-host only. Test injection simulates an
  // authoritative clock; any future shared Postgres adapter must use DB time.
  const readClock=authorityClock??(()=>Math.floor(db.prepare("SELECT unixepoch('subsec')*1000 AS value").get().value));
  const readLease=()=>db.prepare("SELECT * FROM lease WHERE id=1").get();
  const heartbeatRow=()=>db.prepare("SELECT * FROM heartbeat WHERE id=1").get();
  const current=(runnerMs,row)=>{
    const at=readClock();
    if(!clockOK(runnerMs)||!clockOK(at)||Math.abs(at-runnerMs)>MAX_SKEW_MS||at<row.highwater_ms)
      return null;
    return at;
  };
  const validLease=(token,row,at)=>sameToken(token,row)&&at<row.expiry_ms&&row.owner!==null;
  const storeBeat=(owner,fence,at)=>db.prepare("INSERT INTO heartbeat VALUES(1,?,?,?) ON CONFLICT(id) DO UPDATE SET owner=excluded.owner,fence=excluded.fence,beat_ms=excluded.beat_ms").run(owner,fence,at);
  const transaction=(fn)=>{
    let began=false;
    try{
      db.exec("BEGIN IMMEDIATE");began=true;
      if(!markerOK(db))throw Error("Unexpected marker");
      const r=fn(readLease());
      db.exec("COMMIT");return r;
    }catch{
      if(began){try{db.exec("ROLLBACK")}catch{}}
      return result("STORAGE_UNAVAILABLE");
    }
  };
  const touch=(row,at)=>db.prepare("UPDATE lease SET highwater_ms=? WHERE id=1 AND fence=? AND owner=?").run(at,row.fence,row.owner);
  const api={
    acquire(owner,runnerMs){
      if(!idOK(owner))return result("INVALID_OWNER");
      return transaction(row=>{
        const at=current(runnerMs,row);
        if(at===null)return result("CLOCK_UNVERIFIED");
        if(row.owner!==null&&at<row.expiry_ms)return result("LEASE_BUSY");
        // Each new acquisition gets a larger fencing generation; an old
        // process cannot renew, claim, release or finish after takeover.
        const fence=row.fence+1;
        if(!Number.isSafeInteger(fence))return result("FENCE_EXHAUSTED");
        const change=db.prepare("UPDATE lease SET owner=?,fence=?,expiry_ms=?,highwater_ms=? WHERE id=1 AND fence=? AND (owner IS NULL OR expiry_ms<=?)")
          .run(owner,fence,at+LEASE_MS,at,row.fence,at);
        if(change.changes!==1)throw Error("CAS failed");
        storeBeat(owner,fence,at);
        return result("LEASE_ACQUIRED",{token:{scope:SCOPE,owner,fence},expiresAtMs:at+LEASE_MS});
      });
    },
    heartbeat(token,runnerMs){
      return transaction(row=>{
        const at=current(runnerMs,row);
        if(at===null)return result("CLOCK_UNVERIFIED");
        if(!validLease(token,row,at))return result("LEASE_LOST");
        const change=db.prepare("UPDATE lease SET expiry_ms=?,highwater_ms=? WHERE id=1 AND owner=? AND fence=? AND expiry_ms>?")
          .run(at+LEASE_MS,at,row.owner,row.fence,at);
        if(change.changes!==1)throw Error("CAS failed");
        storeBeat(row.owner,row.fence,at);
        return result("HEARTBEAT_RECORDED",{atMs:at,expiresAtMs:at+LEASE_MS});
      });
    },
    claim(token,intendedMs,invocation,runnerMs){
      if(!idOK(invocation))return result("INVALID_INVOCATION_ID");
      return transaction(row=>{
        const at=current(runnerMs,row);
        if(at===null)return result("CLOCK_UNVERIFIED");
        if(!validLease(token,row,at))return result("LEASE_LOST");
        // Gate both clocks, never floor receipt time into a newer intended
        // minute. No claim, dispatch or backfill for late/early/closed slots.
        const plan=planDispatch(intendedMs,at,calendar), runnerPlan=planDispatch(intendedMs,runnerMs,calendar);
        if(!plan.kind||!runnerPlan.kind)return result("SKIPPED_WINDOW",{reason:plan.reason??runnerPlan.reason});
        // A slot is consumed BEFORE its shadow outcome; a crash leaves a
        // CLAIMED record and a restart must never process it again.
        const write=db.prepare("INSERT INTO slot_event (slot_key,intended_ms,kind,invocation_id,owner,fence,claimed_ms,outcome,completed_ms) VALUES(?,?,?,?,?,?,?,'CLAIMED',NULL) ON CONFLICT DO NOTHING")
          .run(plan.slotKey,intendedMs,plan.kind,invocation,row.owner,row.fence,at);
        if(write.changes===0)return result("ALREADY_CONSUMED");
        if(write.changes!==1||touch(row,at).changes!==1)throw Error("Claim CAS failed");
        return result("SHADOW_CLAIMED",{slotKey:plan.slotKey,kind:plan.kind,fence:row.fence});
      });
    },
    finish(token,slotKey,runnerMs){
      if(typeof slotKey!=="string")return result("INVALID_SLOT");
      return transaction(row=>{
        const at=current(runnerMs,row);
        if(at===null)return result("CLOCK_UNVERIFIED");
        if(!validLease(token,row,at))return result("LEASE_LOST");
        const claim=db.prepare("SELECT intended_ms FROM slot_event WHERE slot_key=? AND owner=? AND fence=? AND outcome='CLAIMED'").get(slotKey,row.owner,row.fence);
        if(!claim)return result("NO_OWNED_CLAIM");
        // Preserve an unfinished claim as ambiguous if the timing window
        // expires; a later run cannot turn it into a verified observation.
        if(!planDispatch(claim.intended_ms,at,calendar).kind||!planDispatch(claim.intended_ms,runnerMs,calendar).kind)
          return result("CLAIM_WINDOW_EXPIRED");
        const change=db.prepare("UPDATE slot_event SET outcome='TIMING_RECORDED',completed_ms=? WHERE slot_key=? AND owner=? AND fence=? AND outcome='CLAIMED'")
          .run(at,slotKey,row.owner,row.fence);
        if(change.changes!==1||touch(row,at).changes!==1)throw Error("Finish CAS failed");
        return result("SHADOW_TIMING_RECORDED",{slotKey});
      });
    },
    release(token,runnerMs){
      return transaction(row=>{
        const at=current(runnerMs,row);
        if(at===null)return result("CLOCK_UNVERIFIED");
        if(!validLease(token,row,at))return result("LEASE_LOST");
        const change=db.prepare("UPDATE lease SET owner=NULL,expiry_ms=?,highwater_ms=? WHERE id=1 AND owner=? AND fence=? AND expiry_ms>?")
          .run(at,at,row.owner,row.fence,at);
        if(change.changes!==1)throw Error("Release CAS failed");
        // Keep the recorded actual last heartbeat; release isn't a new
        // heartbeat or a paper/provider observation.
        return result("LEASE_RELEASED");
      });
    },
    read(day,runnerMs){
      try{
        if(!markerOK(db))throw Error("Unexpected marker");
        const row=readLease(),at=current(runnerMs,row);
        if(at===null)return result("CLOCK_UNVERIFIED");
        const beat=heartbeatRow();
        const expected=expectedShadowSlots(day,calendar);
        const events=new Map(db.prepare("SELECT * FROM slot_event WHERE intended_ms>=? AND intended_ms<?").all(Date.parse(day+"T00:00:00Z"),Date.parse(day+"T00:00:00Z")+86_400_000).map(e=>[e.slot_key,e]));
        const slots=expected.map(slot=>{
          const e=events.get(slot.slotKey);
          const status=e?(e.outcome==="TIMING_RECORDED"?"TIMING_RECORDED":"CLAIM_UNKNOWN"):
            at>=slot.deadlineMs?"MISSING_TIMING_CLAIM":at<slot.scheduledMs?"UPCOMING":"AWAITING_TIMING";
          return {slotKey:slot.slotKey,intendedAt:slot.intendedAt,kind:slot.kind,status};
        });
        return result("READ_ONLY",{heartbeat:{status:!beat?"NOT_RECORDED":row.owner===null?"RELEASED":at>=row.expiry_ms?"EXPIRED":"LEASE_ACTIVE",
          lastActualHeartbeatMs:beat?.beat_ms??null,fence:row.fence,expiresAtMs:row.owner===null?null:row.expiry_ms},
          slots,providerObservations:null,paperEvaluations:null});
      }catch{return result("STORAGE_UNAVAILABLE");}
    },
    close(){db.close();}
  };
  return {status:"READY_SHADOW_ONLY",ledger:api};
}
