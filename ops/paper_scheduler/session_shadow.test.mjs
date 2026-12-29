import test from "node:test";
import assert from "node:assert/strict";
import calendar from "./calendar.mjs";
import {sessionPlan,runSessionShadow} from "./session_shadow.mjs";
const day="2026-12-29", first=Date.parse(day+"T04:02:00Z");
test("single session exact 24 original times and <360 minute runtime",()=>{
  const p=sessionPlan(day,calendar);
  assert.equal(p.status,"PLANNED");assert.equal(p.slots.length,24);
  assert.equal(p.slots[0].intendedAt,day+"T04:02:00.000Z");
  assert.equal(p.slots[23].intendedAt,day+"T09:47:00.000Z");
  assert.equal(p.startNotBefore,first-300000);
  assert.ok(p.plannedMaxMinutes<360);
  assert.equal(sessionPlan("2026-12-25",calendar).status,"NO_REGULAR_FNO_SESSION");
  assert.equal(sessionPlan("2028-01-03",calendar).status,"NO_REGULAR_FNO_SESSION");
  assert.throws(()=>sessionPlan("2026-02-30",calendar));
});
test("synthetic pre-open shadow reaches 24 on time with no network or credentials",async()=>{
  const initial=first-240000;let now=initial;
  const recorded=[];
  const result=await runSessionShadow(day,{calendar,now:()=>now,sleep:async ms=>{assert.ok(ms<=30000);now+=ms;},report:r=>recorded.push(r)});
  assert.equal(result.status,"SHADOW_FINISHED");assert.equal(result.onTime,24);
  assert.equal(result.evidence,"TIMING_ONLY");assert.equal(recorded.length,24);
  assert.ok(recorded.every(t=>t.lagMs===0&&t.status==="TIMING_TICK"));
  assert.equal(new Set(recorded.map(r=>r.slotKey)).size,24);
  assert.ok(now-initial<360*60000);
});
test("past or too-early start rejects entire trial, no backfill or duplicate restart",async()=>{
  for(const started of [first-300001,first,first+1,first+3600000]){
    const r=await runSessionShadow(day,{calendar,now:()=>started,sleep:async()=>assert.fail("must not wait"),report:()=>assert.fail("must not observe")});
    assert.equal(r.status,"OUTSIDE_SINGLE_SESSION_START_WINDOW");assert.deepEqual(r.ticks,[]);
  }
});
test("late timer jumps keep original slot identities, no catch-up action",async()=>{
  let now=first-30000, jumped=false;
  const r=await runSessionShadow(day,{calendar,now:()=>now,sleep:async ms=>{now+=ms;if(!jumped){jumped=true;now+=16*60000;}}});
  assert.equal(r.ticks[0].status,"UNOBSERVED_TIMER_WINDOW");
  assert.equal(r.ticks[0].intendedAt,day+"T04:02:00.000Z");
  assert.equal(r.ticks[1].status,"TIMING_TICK");
  assert.equal(r.ticks[1].intendedAt,day+"T04:17:00.000Z");
  assert.equal(r.onTime,23);
});
test("backward clock or failed timing report stops without claiming coverage",async()=>{
  let now=first-30000;
  let r=await runSessionShadow(day,{calendar,now:()=>now,sleep:async()=>{now-=1;}});
  assert.equal(r.status,"SHADOW_INTERRUPTED");assert.equal(r.ticks.length,0);
  now=first-30000;
  r=await runSessionShadow(day,{calendar,now:()=>now,sleep:async ms=>{now+=ms;},report:()=>{throw Error("failed report");}});
  assert.equal(r.status,"SHADOW_INTERRUPTED");assert.equal(r.ticks.length,1);
});
