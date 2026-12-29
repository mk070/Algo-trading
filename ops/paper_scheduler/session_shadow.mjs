/**
 * Disabled single-runner timing experiment. It is intentionally incapable of
 * invoking GitHub Actions, the backend, market data, or paper evaluation.
 * Use only for a separately approved bounded repository integration test.
 */
import {planDispatch} from "./dispatcher.mjs";

const MINUTE=60_000, MAX_CLOCK_LAG=3*MINUTE;
export function sessionPlan(day,calendar){
  if(typeof day!=="string"||!/^\d{4}-\d{2}-\d{2}$/.test(day))throw Error("Expected UTC date");
  const start=Date.parse(day+"T00:00:00Z");
  if(!Number.isFinite(start)||new Date(start).toISOString().slice(0,10)!==day)throw Error("Invalid date");
  const slots=[];
  for(let index=0;index<1440;index++){
    const scheduledMs=start+index*MINUTE,plan=planDispatch(scheduledMs,scheduledMs,calendar);
    if(plan.kind==="fno")slots.push({scheduledMs,intendedAt:plan.intendedAt,slotKey:plan.slotKey});
  }
  if(slots.length!==24)return {status:"NO_REGULAR_FNO_SESSION",day,slots:[]};
  // The complete bounded day fits below the 360 minute runner limit with
  // headroom for checkout/cleanup, if the future trial starts in this window.
  const first=slots[0].scheduledMs,last=slots[23].scheduledMs;
  return {status:"PLANNED",day,slots,startNotBefore:first-5*MINUTE,startBefore:first,
    stopAt:last+4*MINUTE,plannedMaxMinutes:(last+4*MINUTE-(first-5*MINUTE))/MINUTE};
}

export async function runSessionShadow(day,{calendar,now=Date.now,sleep=(ms)=>new Promise(resolve=>setTimeout(resolve,ms)),report=()=>{}}={}){
  const plan=sessionPlan(day,calendar);
  if(plan.status!=="PLANNED")return {...plan,evidence:"TIMING_ONLY"};
  let previous=now();
  const clock=()=>{
    const value=now();
    if(!Number.isSafeInteger(value)||value<previous)throw Error("CLOCK_UNVERIFIED_OR_MOVED_BACKWARD");
    previous=value;return value;
  };
  if(!Number.isSafeInteger(previous)||previous<plan.startNotBefore||previous>=plan.startBefore)
    return {status:"OUTSIDE_SINGLE_SESSION_START_WINDOW",day,expected:24,ticks:[],evidence:"TIMING_ONLY"};
  const ticks=[];
  try{
    for(const slot of plan.slots){
      // Short waits notice clock corrections without running missed slots.
      let actual=clock();
      while(actual<slot.scheduledMs&&actual<plan.stopAt){
        await sleep(Math.min(30_000,slot.scheduledMs-actual,plan.stopAt-actual));
        actual=clock();
      }
      const lag=actual-slot.scheduledMs;
      const tick={slotKey:slot.slotKey,intendedAt:slot.intendedAt,actualAt:new Date(actual).toISOString(),
        lagMs:lag,status:actual>=plan.stopAt||lag>=MAX_CLOCK_LAG?"UNOBSERVED_TIMER_WINDOW":"TIMING_TICK"};
      ticks.push(tick);
      // Every item is timing-only, including missed clock windows. No catch-up
      // callback to production is possible: report receives metadata only.
      report(tick);
    }
  }catch{
    return {status:"SHADOW_INTERRUPTED",day,expected:24,ticks,evidence:"TIMING_ONLY"};
  }
  return {status:"SHADOW_FINISHED",day,expected:24,ticks,
    onTime:ticks.filter(t=>t.status==="TIMING_TICK").length,evidence:"TIMING_ONLY"};
}
