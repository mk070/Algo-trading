import { useEffect, useState } from 'react';
import { Eye, RefreshCw } from 'lucide-react';
import { API_BASE, fetchJson } from '../api/client';

type QuoteFact = { price:number; source:string; price_kind:string; exchange_ts:string; provider_ts:string; received_ts:string; observed_at:string; instrument_key:string; entry_relation:string; stop_relation:string };
type RecordFact = { target_id:string; kind:string; strategy_id:string; symbol:string; recorded_paper_state:string; reference_entry:number; stop_price:number|null; qty:number; state:string; reason:string|null; sample_count:number; last:QuoteFact|null };
type Evidence = {
  status:string; study_id:string; enabled:boolean; observation_only:true; durable:false; automated:false;
  candidate_validation:'NOT_EVALUATED'; risk_validation:'NOT_EVALUATED'; records:RecordFact[];
  session_date?:string; data_through_date?:string; started_at?:string; finished_at?:string;
  coverage?:string; target_count?:number; observed_target_count?:number; excluded_count?:number; reason?:string;
};
const positive=(v:unknown):v is number=>typeof v==='number'&&Number.isFinite(v)&&v>0;
const price=(v:unknown)=>positive(v)?v.toLocaleString('en-IN',{style:'currency',currency:'INR',maximumFractionDigits:4}):'Not recorded';
function stamp(v?:string|null) {
  if(typeof v!=='string'||!/(Z|[+-]\d{2}:\d{2})$/.test(v))return 'Not recorded';
  const d=new Date(v);
  return Number.isFinite(d.valueOf())?new Intl.DateTimeFormat('en-IN',{day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23',timeZone:'Asia/Kolkata'}).format(d)+' IST':'Not recorded';
}
function validated(value:unknown,id:string):Evidence {
  const d=value as Evidence;
  if(!d||d.study_id!==id||typeof d.status!=='string'||typeof d.enabled!=='boolean'||d.observation_only!==true||d.durable!==false||d.automated!==false||
    d.candidate_validation!=='NOT_EVALUATED'||d.risk_validation!=='NOT_EVALUATED'||!Array.isArray(d.records))throw new Error('Shadow evidence is not verified.');
  return d;
}
const labels:Record<string,string>={
  DISABLED:'Development observer disabled',NO_SAMPLE:'No shadow sample recorded',SAMPLING:'Shadow price sample in progress',
  SAMPLE_FINISHED:'Bounded shadow sample finished',MARKET_CLOSED:'Regular NSE session closed',
  COOLDOWN:'Sample cooldown',BUSY:'Observer busy',NO_ELIGIBLE_TARGETS:'No certified current targets',
  NO_ELIGIBLE_STUDY:'Study not eligible',NOT_READY:'Observation scope not verified',CAPACITY:'Target capacity exceeded',UNAVAILABLE:'Observation unavailable',
};
const relations:Record<string,string>={
  AT_OR_ABOVE_ENTRY_REFERENCE:'At or above entry reference',BELOW_ENTRY_REFERENCE:'Below entry reference',
  AT_OR_BELOW_STOP_REFERENCE:'At or below stop reference',ABOVE_STOP_REFERENCE:'Above stop reference',NO_RECORDED_STOP:'No recorded stop',
};
function human(v?:string|null){return v?v.replace(/_/g,' ').toLowerCase().replace(/^./,c=>c.toUpperCase()):'Not recorded';}

export function SwingShadowObserver({studyId,refreshKey}:{studyId:string;refreshKey:number}) {
  const [read,setRead]=useState<Evidence|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(false);
  const [requestKey,setRequestKey]=useState(0);
  // Read memory-only status once on explicit record refresh or study change.
  // Nothing subscribes to quotes or launches a sampler on mount.
  useEffect(()=>{
    const controller=new AbortController();
    setRead(null);setError(false);
    const timer=window.setTimeout(()=>fetchJson<unknown>(API_BASE+'/lab/swing-shadow/status?study_id='+encodeURIComponent(studyId),{signal:controller.signal})
      .then(v=>{if(!controller.signal.aborted)setRead(validated(v,studyId));})
      .catch(()=>{if(!controller.signal.aborted)setError(true);}),0);
    return()=>{window.clearTimeout(timer);controller.abort();};
  },[studyId,refreshKey,requestKey]);
  const sample=async()=>{
    if(busy||read?.enabled!==true)return;
    setBusy(true);setError(false);
    try{
      const result=validated(await fetchJson<unknown>(API_BASE+'/lab/swing-shadow/sample?study_id='+encodeURIComponent(studyId),{method:'POST'}),studyId);
      setRead(result);
    }catch{setError(true);}
    finally{setBusy(false);}
  };
  const current=read?.study_id===studyId?read:null;
  return <section data-testid="swing-shadow-observer" aria-label="Prospective Swing price observations" className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/60 p-3 space-y-2">
    <div className="flex flex-wrap items-start justify-between gap-2"><div><h2 className="text-sm font-semibold flex items-center gap-1.5 text-slate-100"><Eye className="w-4 h-4 text-indigo-400"/> Intraday shadow observations</h2><p className="text-xs text-slate-400 mt-1">Development-only, price-level evidence. Current study remains daily EOD paper evaluation.</p></div><span className="text-[11px] rounded-md border border-slate-700 px-2 py-1 text-slate-300">{busy?'Sampling':error?'Status unavailable':current?labels[current.status]||human(current.status):'Reading status'}</span></div>
    <p className="text-xs text-slate-400">Not a continuous feed audit. Last-traded prices are not executable quotes. Candidate and risk validation are not performed; no paper entry/exit, broker order or alert is generated.</p>
    {current?.enabled&&<div className="flex flex-wrap gap-2"><button type="button" disabled={busy||current.status==='SAMPLING'} onClick={()=>void sample()} className="min-h-[44px] rounded-md bg-slate-800 border border-indigo-800/60 px-3 text-xs text-indigo-200 disabled:opacity-50">Capture bounded 20s price sample</button><button type="button" disabled={busy} onClick={()=>setRequestKey(k=>k+1)} className="min-h-[44px] rounded-md border border-slate-700 px-3 text-xs text-slate-300 inline-flex gap-1.5 items-center"><RefreshCw className="w-3.5 h-3.5"/> Read saved sample</button></div>}
    {error&&<p className="text-xs text-amber-300">Observer evidence unavailable; this does not mean no setup, no signal or no price observed.</p>}
    {current?.enabled===false&&<p className="text-xs text-slate-400">No observation sample initiated. Enable only in the private local backend after approval. No hosted activation.</p>}
    {current?.enabled&&current.status==='NO_SAMPLE'&&<p className="text-xs text-slate-400">No memory-only sample stored; missing evidence is not a no-signal result.</p>}
    {current?.enabled&&<><ScopePreview studyId={studyId}/><LocalShadowSession studyId={studyId} refreshKey={refreshKey}/></>}
    {current?.reason&&<p className="text-xs text-slate-400 break-words">{human(current.reason)}</p>}
    {current?.session_date&&<p className="text-[11px] text-slate-400">Sample session {current.session_date} · Setup evidence through {current.data_through_date||'Not recorded'} · Captured {stamp(current.started_at)} to {stamp(current.finished_at)}. Memory only; lost on restart.</p>}
    {current?.status==='SAMPLE_FINISHED'&&<p className="text-xs text-slate-300"><b>{current.observed_target_count??'—'}/{current.target_count??'—'}</b> eligible targets had at least one sample · {current.excluded_count??'—'} excluded · sampled targets do not establish full session coverage.</p>}
    {!!current?.records.length&&<div className="grid grid-cols-1 xl:grid-cols-2 gap-2">{current.records.map((row,i)=>{
      const q=row?.last;
      const verified=row?.state==='PRICE_OBSERVED'&&q?.source==='UPSTOX_LTPC_DISPLAY'&&q?.price_kind==='LAST_TRADED_PRICE_NOT_EXECUTABLE'&&positive(q.price)&&stamp(q.exchange_ts)!=='Not recorded';
      return <article key={row?.target_id||i} className="rounded-lg border border-slate-800 bg-slate-950/30 p-3 space-y-1.5 min-w-0">
        <div className="flex flex-wrap gap-2 justify-between"><b className="text-sm text-slate-100 break-words">{row?.symbol||'Unknown instrument'} <span className="text-[11px] text-slate-400">{row?.strategy_id}</span></b><span className={'text-[11px] '+(verified?'text-indigo-200':'text-amber-300')}>{verified?'Price sample recorded':'Observation unverified'}</span></div>
        <p className="text-xs text-slate-400">Recorded paper state: {human(row?.recorded_paper_state)} · reference entry {price(row?.reference_entry)} · stop reference {price(row?.stop_price)}</p>
        {verified&&q?<><p className="font-semibold text-sm text-slate-200">Observed last-traded price {price(q.price)}</p><p className="text-xs text-slate-300">{relations[q.entry_relation]||'Entry relation unverified'} · {relations[q.stop_relation]||'Stop relation unverified'}</p><p className="text-[11px] text-slate-400 break-words">Exchange {stamp(q.exchange_ts)} · Provider {stamp(q.provider_ts)} · Received {stamp(q.received_ts)} · Observed {stamp(q.observed_at)}. {row.sample_count} sampled trade event(s), not continuous ticks.</p></>:<p className="text-xs text-amber-200">{human(row?.reason)}. Do not infer no signal or no fill from missing observations.</p>}
        <p className="text-[11px] text-slate-500">Candidate and risk not evaluated. No paper outcome changed.</p>
      </article>;
    })}</div>}
    {current?.enabled&&current.status==='SAMPLE_FINISHED'&&<p className="text-[11px] text-slate-400">This is a historical bounded sample, not a live quote, strategy decision or automated-monitoring proof.</p>}
  </section>;
}

type SessionEvidence = Evidence & {slots_total?:number; attempted?:number; observed_windows?:number; partial_windows?:number; unavailable_windows?:number; missed_windows?:number; cutoff_at?:string; last_window_at?:string; last_window_status?:string;last_window_reason?:string};
function LocalShadowSession({studyId,refreshKey}:{studyId:string;refreshKey:number}) {
  const [state,setState]=useState<SessionEvidence|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(false);
  const call=async(action:'status'|'start'|'stop')=>{
    setBusy(true);setError(false);
    try {setState(validated(await fetchJson<unknown>(API_BASE+'/lab/swing-shadow/session/'+action+'?study_id='+encodeURIComponent(studyId),{method:action==='status'?'GET':'POST'}),studyId));}
    catch {setError(true);} finally {setBusy(false);}
  };
  useEffect(()=>{void call('status');},[studyId,refreshKey]);
  const current=state?.study_id===studyId?state:null;
  return <div className="rounded-md border border-indigo-900/60 p-3 space-y-2" aria-label="Local shadow session">
    <h3 className="text-sm font-semibold text-slate-100">Local shadow session</h3>
    <p className="text-xs text-slate-400">Explicit owner start only. Runs in the local backend even when this chart or browser is closed; your laptop and backend must stay running. At most 20 seconds per minute in the regular NSE session. Missed windows are not replayed. Memory only, not continuous coverage or execution proof.</p>
    <div className="flex flex-wrap gap-2"><button type="button" disabled={busy||current?.status==='RUNNING'} onClick={()=>void call('start')} className="min-h-[44px] px-3 rounded-md border border-indigo-700 text-xs text-indigo-200 disabled:opacity-50">Start local shadow session</button><button type="button" disabled={busy||current?.status!=='RUNNING'} onClick={()=>void call('stop')} className="min-h-[44px] px-3 rounded-md border border-slate-600 text-xs text-slate-200 disabled:opacity-50">Stop local shadow session</button><button type="button" disabled={busy} onClick={()=>void call('status')} className="min-h-[44px] px-3 rounded-md border border-slate-600 text-xs text-slate-200 disabled:opacity-50">Read session status</button></div>
    <p className="text-xs text-slate-300">{error?'Session status unavailable':current?human(current.status):'Reading session status'} {current?.reason&&' — '+human(current.reason)}</p>
    {current?.slots_total!==undefined&&<><p className="text-xs text-slate-300">Attempted {current.attempted??0}/{current.slots_total} windows · All targets observed {current.observed_windows??0} · Partial {current.partial_windows??0} · Unavailable {current.unavailable_windows??0} · Missed {current.missed_windows??0}</p><p className="text-xs text-slate-400">Started {stamp(current.started_at)} · Last window {stamp(current.last_window_at)} · Cutoff {stamp(current.cutoff_at)}</p><p className="text-xs text-slate-400">Latest window {human(current.last_window_status)} {current.last_window_reason&&' — '+human(current.last_window_reason)}</p></>}
  </div>;
}

type ScopeEvidence=Evidence&{symbols:string[];symbol_cap:number;target_cap:number;target_count?:number;excluded_count?:number};
function ScopePreview({studyId}:{studyId:string}) {
  const [scope,setScope]=useState<ScopeEvidence|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(false);
  const preview=async()=>{
    setBusy(true);setError(false);setScope(null);
    try{
      const d=validated(await fetchJson<unknown>(API_BASE+'/lab/swing-shadow/scope?study_id='+encodeURIComponent(studyId)),studyId) as ScopeEvidence;
      if(!Array.isArray(d.symbols)||!d.symbols.every(s=>typeof s==='string'&&/^[A-Z0-9][A-Z0-9&-]{0,39}$/.test(s))||d.symbol_cap!==8||d.target_cap!==24||d.symbols.length>d.symbol_cap)throw new Error('Unverified scope');
      setScope(d);
    }catch{setError(true);}finally{setBusy(false);}
  };
  return <div className="rounded-md border border-slate-800 p-3 space-y-2" aria-label="Local watch scope">
    <h3 className="text-sm font-semibold text-slate-100">Active watch scope</h3><p className="text-xs text-slate-400">Only certified current pending setups and open holdings; max 8 unique NSE equities and 24 study target rows. No whole-universe scan. Over-cap scope is blocked, not silently narrowed. Preview only; does not activate monitoring or resolve live instruments.</p>
    <button type="button" disabled={busy} onClick={()=>void preview()} className="min-h-[44px] px-3 rounded-md border border-slate-600 text-xs text-slate-200 disabled:opacity-50">Review eligible scope</button>
    {error&&<p className="text-xs text-amber-300">Scope read unavailable; no evidence of an empty watchlist.</p>}
    {scope&&<><p className="text-xs text-slate-200">{human(scope.status)} {scope.reason&&' — '+human(scope.reason)}</p>{scope.status==='READY'&&<p className="text-xs text-slate-300">{scope.symbols.length}/{scope.symbol_cap} symbols · {scope.target_count??'Unknown'}/{scope.target_cap} target rows · {scope.excluded_count??'Unknown'} excluded · {scope.symbols.join(', ')}</p>}<p className="text-[11px] text-slate-400">Session {scope.session_date||'Not verified'} · Setup data through {scope.data_through_date||'Not verified'}. Preview is not live market identity or signal certification; scope revalidated before each sample.</p></>}
  </div>;
}
