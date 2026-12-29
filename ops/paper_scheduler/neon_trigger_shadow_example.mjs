/**
 * Credential-free LOCAL example, not a deployable Neon HTTP handler.
 * It only accepts an already verified trigger delivery in an injected
 * test harness. A future hosted adapter MUST authenticate using the official
 * parseTriggerDelivery SDK and an allowed branch+trigger id before calling
 * equivalent logic. Never trust a raw client header outside Neon's ingress.
 */
export function mapNeonScheduleDelivery(delivery,{allowedTriggerIds}={}){
  if(!delivery||delivery.version!==1||delivery.trigger?.type!=="schedule"||
     !Array.isArray(allowedTriggerIds)||!allowedTriggerIds.includes(delivery.trigger.id)||
     typeof delivery.invocation_id!=="string"||!/^[A-Za-z0-9:_-]{1,160}$/.test(delivery.invocation_id))
    return {status:"UNVERIFIED_DELIVERY"};
  const stamp=delivery.data?.scheduled_at;
  if(typeof stamp!=="string"||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00(?:\.000)?Z$/.test(stamp))
    return {status:"INVALID_INTENDED_TIME"};
  const intendedMs=Date.parse(stamp);
  if(!Number.isSafeInteger(intendedMs)||new Date(intendedMs).toISOString()!==stamp.replace(/:00Z$/,":00.000Z"))
    return {status:"INVALID_INTENDED_TIME"};
  // The original occurrence id and scheduled_at stay the same on retries.
  // Never derive the intended slot from current receipt time.
  return {status:"MAPPED_SHADOW_ONLY",intendedMs,invocationId:delivery.invocation_id};
}

export function runLocalNeonShadowFixture(delivery,{allowedTriggerIds,ledger,owner,now=Date.now}={}){
  // No environment credentials, fetch, backend or provider connection.
  // The ledger is an explicitly local shadow fixture only.
  const mapped=mapNeonScheduleDelivery(delivery,{allowedTriggerIds});
  if(mapped.status!=="MAPPED_SHADOW_ONLY")return mapped;
  if(!ledger||typeof ledger.acquire!=="function")return {status:"SHADOW_DISABLED"};
  const a=ledger.acquire(owner,now());
  if(a.status!=="LEASE_ACQUIRED")return a;
  try{
    const c=ledger.claim(a.token,mapped.intendedMs,mapped.invocationId,now());
    if(c.status!=="SHADOW_CLAIMED")return c;
    return ledger.finish(a.token,c.slotKey,now());
  }finally{ledger.release(a.token,now());}
}
