import test from "node:test";
import assert from "node:assert/strict";
import {mkdtempSync,rmSync,writeFileSync,existsSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {DatabaseSync} from "node:sqlite";
import {createLocalShadowFixture,openLocalShadowLedger} from "./primary_shadow_ledger.mjs";
import {mapNeonScheduleDelivery,runLocalNeonShadowFixture} from "./neon_trigger_shadow_example.mjs";
import calendar from "./calendar.mjs";
const mode="TIMING_SHADOW_ONLY",date="2026-12-29", first=Date.parse(date+"T04:02:00Z");
const delivery=(stamp=date+"T04:02:00Z",invocation="fixture-invocation")=>({
  version:1,invocation_id:invocation,trigger:{type:"schedule",id:"fixture-trigger"},
  data:{scheduled_at:stamp},previous_attempts:[],previous_attempts_omitted:0
});

function fixture(t){
  const dir=mkdtempSync(join(tmpdir(),"nitiarc-lease-fixture-")),path=join(dir,"ledger.shadow.sqlite");
  const ledgers=[];let actual=first;
  const newLedger=()=>{
    const opened=openLocalShadowLedger(path,{mode,calendar,authorityClock:()=>actual});
    assert.equal(opened.status,"READY_SHADOW_ONLY");
    ledgers.push(opened.ledger);
    return opened.ledger;
  };
  t.after(()=>{
    // All files created by this test are under a fresh test temp directory.
    for(const l of ledgers){try{l.close()}catch{}}
    rmSync(dir,{recursive:true,force:true});
  });
  createLocalShadowFixture(path,{mode});
  return {dir,path,newLedger,now:()=>actual,set:v=>{actual=v;}};
}

test("disabled startup and missing/unmarked local file never initialize implicitly",t=>{
  const f=fixture(t);
  const absent=join(f.dir,"absent.shadow.sqlite");
  assert.deepEqual(openLocalShadowLedger(absent),{status:"DISABLED"});
  assert.equal(openLocalShadowLedger(absent,{mode,calendar}).status,"STORAGE_NOT_INITIALIZED");
  assert.equal(existsSync(absent),false);
  assert.throws(()=>createLocalShadowFixture(f.path,{mode}));
  assert.throws(()=>createLocalShadowFixture(absent,{}));
  const unmarked=join(f.dir,"unmarked.shadow.sqlite");
  writeFileSync(unmarked,"not a database");
  assert.equal(openLocalShadowLedger(unmarked,{mode,calendar}).status,"STORAGE_NOT_INITIALIZED");
  assert.throws(()=>openLocalShadowLedger("production.sqlite",{mode,calendar}));
});

test("one durable lease, fences and heartbeat independent of any archive or paper state",t=>{
  const f=fixture(t),a=f.newLedger(),b=f.newLedger();
  const empty=a.read(date,f.now());
  assert.equal(empty.heartbeat.status,"NOT_RECORDED");
  assert.equal(empty.providerObservations,null);assert.equal(empty.paperEvaluations,null);
  const active=a.acquire("runner-a",f.now());
  assert.equal(active.status,"LEASE_ACQUIRED");
  assert.equal(b.acquire("runner-b",f.now()).status,"LEASE_BUSY");
  assert.equal(a.acquire("runner-a",f.now()).status,"LEASE_BUSY");
  assert.equal(b.read(date,f.now()).heartbeat.status,"LEASE_ACTIVE");
  f.set(first+60_000);
  assert.equal(a.heartbeat(active.token,f.now()).status,"HEARTBEAT_RECORDED");
  assert.equal(b.read(date,f.now()).heartbeat.lastActualHeartbeatMs,first+60_000);
  assert.equal(a.release(active.token,f.now()).status,"LEASE_RELEASED");
  assert.equal(b.read(date,f.now()).heartbeat.status,"RELEASED");
  const next=b.acquire("runner-b",f.now());
  assert.equal(next.token.fence,active.token.fence+1);
});

test("crash after claim survives reopening; lost lease cannot finish; consumed slot never retries",t=>{
  const f=fixture(t),a=f.newLedger();
  const origin=a.acquire("runner-a",f.now()),claim=a.claim(origin.token,first,"occurrence-1",f.now());
  assert.equal(claim.status,"SHADOW_CLAIMED");
  // Simulate abrupt exit: close connection without finishing or releasing.
  a.close();
  const b=f.newLedger();
  assert.equal(b.acquire("runner-b",f.now()).status,"LEASE_BUSY");
  f.set(first+91_000);  // lease expired, original slot still inside 3m window
  const next=b.acquire("runner-b",f.now());
  assert.equal(next.status,"LEASE_ACQUIRED");
  assert.equal(next.token.fence,origin.token.fence+1);
  assert.equal(b.finish(origin.token,claim.slotKey,f.now()).status,"LEASE_LOST");
  assert.equal(b.heartbeat(origin.token,f.now()).status,"LEASE_LOST");
  assert.equal(b.release(origin.token,f.now()).status,"LEASE_LOST");
  assert.equal(b.claim(next.token,first,"occurrence-1",f.now()).status,"ALREADY_CONSUMED");
  assert.equal(b.claim(next.token,first,"other-occurrence",f.now()).status,"ALREADY_CONSUMED");
  assert.equal(b.read(date,f.now()).slots[0].status,"CLAIM_UNKNOWN");
  assert.equal(b.read(date,f.now()).providerObservations,null);
});

test("finish CAS cannot overwrite; same invocation with different intended slot is denied",t=>{
  const f=fixture(t),a=f.newLedger();
  const l=a.acquire("runner-a",f.now()),c=a.claim(l.token,first,"occurrence-1",f.now());
  assert.equal(a.finish(l.token,c.slotKey,f.now()).status,"SHADOW_TIMING_RECORDED");
  assert.equal(a.finish(l.token,c.slotKey,f.now()).status,"NO_OWNED_CLAIM");
  assert.equal(a.claim(l.token,first,"another-id",f.now()).status,"ALREADY_CONSUMED");
  assert.equal(a.release(l.token,f.now()).status,"LEASE_RELEASED");
  f.set(first+900_000);
  const second=a.acquire("runner-a",f.now());
  assert.equal(a.claim(second.token,first+900_000,"occurrence-1",f.now()).status,"ALREADY_CONSUMED");
  assert.equal(a.claim(second.token,first+900_000,"occurrence-2",f.now()).status,"SHADOW_CLAIMED");
});

test("clock skew or backward authority fails closed; expired old lease does not revive",t=>{
  const f=fixture(t),a=f.newLedger();
  assert.equal(a.acquire("runner-a",first+2001).status,"CLOCK_UNVERIFIED");
  const l=a.acquire("runner-a",f.now());
  f.set(first-1);
  assert.equal(a.heartbeat(l.token,f.now()).status,"CLOCK_UNVERIFIED");
  assert.equal(a.claim(l.token,first,"occurrence-1",f.now()).status,"CLOCK_UNVERIFIED");
  f.set(first+90_000);
  assert.equal(a.heartbeat(l.token,f.now()).status,"LEASE_LOST");
  assert.equal(a.claim(l.token,first,"occurrence-1",f.now()).status,"LEASE_LOST");
  assert.equal(a.read(date,f.now()).heartbeat.status,"EXPIRED");
  const next=a.acquire("runner-a",f.now());
  assert.equal(next.token.fence,l.token.fence+1);
});

test("future, late, off-minute and nonregular events never claim or backfill",t=>{
  const f=fixture(t),a=f.newLedger();
  let l=a.acquire("runner-a",f.now());
  assert.equal(a.claim(l.token,first+15*60_000,"future",f.now()).status,"SKIPPED_WINDOW");
  assert.equal(a.claim(l.token,first+1,"bad-minute",f.now()).status,"SKIPPED_WINDOW");
  assert.equal(a.claim(l.token,first,"late-caller",first-1).status,"SKIPPED_WINDOW");
  assert.equal(a.release(l.token,f.now()).status,"LEASE_RELEASED");
  f.set(first+180_000);
  l=a.acquire("runner-b",f.now());
  assert.equal(a.claim(l.token,first,"expired-intent",f.now()).status,"SKIPPED_WINDOW");
  assert.equal(a.read(date,f.now()).slots[0].status,"MISSING_TIMING_CLAIM");
  a.release(l.token,f.now());
  const closed=Date.parse("2027-01-02T04:02:00Z");f.set(closed);
  l=a.acquire("runner-c",f.now());
  assert.equal(a.claim(l.token,closed,"weekend",f.now()).status,"SKIPPED_WINDOW");
  assert.equal(a.read("2027-01-02",f.now()).slots.length,0);
});

test("expired claim window cannot be finished even with renewed active lease",t=>{
  const f=fixture(t),a=f.newLedger();
  f.set(first+170_000);
  const l=a.acquire("runner-a",f.now()),c=a.claim(l.token,first,"occurrence-1",f.now());
  assert.equal(c.status,"SHADOW_CLAIMED");
  f.set(first+180_000);
  assert.equal(a.finish(l.token,c.slotKey,f.now()).status,"CLAIM_WINDOW_EXPIRED");
  assert.equal(a.read(date,f.now()).slots[0].status,"CLAIM_UNKNOWN");
});

test("storage contention is unavailable, not a claim or a successful heartbeat",t=>{
  const f=fixture(t),a=f.newLedger(),lock=new DatabaseSync(f.path);
  try{
    lock.exec("BEGIN IMMEDIATE");
    assert.equal(a.acquire("runner-a",f.now()).status,"STORAGE_UNAVAILABLE");
    lock.exec("ROLLBACK");
  }finally{lock.close();}
  const r=a.read(date,f.now());
  assert.equal(r.heartbeat.status,"NOT_RECORDED");
  assert.equal(r.slots[0].status,"AWAITING_TIMING");
  assert.equal(a.acquire("runner-a",f.now()).status,"LEASE_ACQUIRED");
});

test("24 F&O exact scheduled minutes and two Swing windows; only timing metadata",t=>{
  const f=fixture(t),a=f.newLedger(),r=a.read(date,f.now());
  const fno=r.slots.filter(s=>s.kind==="fno"),swing=r.slots.filter(s=>s.kind==="swing");
  assert.equal(fno.length,24);assert.equal(swing.length,2);
  assert.equal(fno[0].intendedAt,date+"T04:02:00.000Z");
  assert.equal(fno[23].intendedAt,date+"T09:47:00.000Z");
  assert.equal(swing[0].intendedAt,date+"T11:45:00.000Z");
  assert.equal(swing[1].intendedAt,date+"T13:45:00.000Z");
  assert.equal(r.heartbeat.status,"NOT_RECORDED");
  assert.equal(r.providerObservations,null);assert.equal(r.paperEvaluations,null);
});

test("Neon example maps only allowed verified original occurrence including fixed schedule id",()=>{
  const options={allowedTriggerIds:["fixture-trigger"]};
  const mapped=mapNeonScheduleDelivery(delivery(),options);
  assert.deepEqual(mapped,{status:"MAPPED_SHADOW_ONLY",intendedMs:first,invocationId:"fixture-invocation"});
  assert.equal(mapNeonScheduleDelivery(delivery(),{}).status,"UNVERIFIED_DELIVERY");
  assert.equal(mapNeonScheduleDelivery({...delivery(),trigger:{type:"storage_object_created",id:"fixture-trigger"}},options).status,"UNVERIFIED_DELIVERY");
  assert.equal(mapNeonScheduleDelivery(delivery(date+"T04:02:01Z"),options).status,"INVALID_INTENDED_TIME");
  assert.equal(mapNeonScheduleDelivery(delivery("2026-02-30T04:02:00Z"),options).status,"INVALID_INTENDED_TIME");
});

test("Neon retry envelope is timing-only, idempotent and late deliveries cannot be backfilled",t=>{
  const f=fixture(t),a=f.newLedger();
  const cfg={allowedTriggerIds:["fixture-trigger"],ledger:a,now:f.now,owner:"fixture-owner"};
  const fetchBefore=globalThis.fetch;
  globalThis.fetch=async()=>{throw Error("No network may be called");};
  try{
    assert.equal(runLocalNeonShadowFixture(delivery(),{...cfg,ledger:undefined}).status,"SHADOW_DISABLED");
    assert.equal(runLocalNeonShadowFixture(delivery(),cfg).status,"SHADOW_TIMING_RECORDED");
    const retry={...delivery(),previous_attempts:[{status_code:503,timestamp:date+"T04:02:01Z"}]};
    assert.equal(runLocalNeonShadowFixture(retry,cfg).status,"ALREADY_CONSUMED");
    f.set(first+180_000);
    assert.equal(runLocalNeonShadowFixture(delivery(date+"T04:02:00Z","other-invocation"),cfg).status,"SKIPPED_WINDOW");
    assert.equal(a.read(date,f.now()).providerObservations,null);
  }finally{globalThis.fetch=fetchBefore;}
});
