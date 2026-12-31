import { StockLogo } from './StockLogo';
import { useEffect, useState } from 'react';
import { ArrowDown, Clock, ListChecks, Loader2, Telescope } from 'lucide-react';
import { HintPopover } from './HintPopover';
import { API_BASE, fetchJson } from '../api/client';

type SetupStatus = 'PENDING'|'FILLED'|'SKIPPED'|'CANCELLED'|'EXITED'|'UNRESOLVED';
type PaperTarget = {kind:'REFERENCE_2R'|'MODEL_TARGET'|'UNAVAILABLE';price?:number|null;fixed_model_target?:boolean|null};
type Setup = {
  order_key: string;
  study_id: string;
  study_name?: string | null;
  strategy_id: string;
  symbol: string;
  signal_date: string;
  next_session?: string | null;
  planned_entry?: number | null;
  stop_price?: number | null;
  research_qty?: number | null;
  practical_qty?: number | null;
  risk_qty?: number | null;
  estimated_stop_risk?: number | null;
  initial_capital?: number | null;
  data_through_date?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  planned_exit_date?: string | null;
  holding_days_target?: number | null;
  planned_target?: PaperTarget | null;
  fill_target?: PaperTarget | null;
  model_exit_rule?: string | null;
  fill_model_exit_rule?: string | null;
  signal_reason?: string | null;
  status: SetupStatus;
  fill?: {entry_date?:string|null;entry_price?:number|null;stop_price?:number|null;qty?:number|null;recorded_at?:string|null;trade_key?:string|null}|null;
  exit?: {exit_date?:string|null;exit_price?:number|null;net_pnl?:number|null;reason?:string|null;trade_id?:number|null;recorded_at?:string|null}|null;
  outcome?: {session_date?:string|null;status?:string|null;reason?:string|null;recorded_at?:string|null;evaluation_id?:string|null}|null;
};
type Watchlist = {
  server_time: string;
  session_date: string;
  source_data_through_date?: string | null;
  storage_available: boolean;
  coverage?: {reason?:string|null;history_complete?:boolean|null};
  setups: Setup[];
};
type Filter = 'all'|'waiting'|'open'|'finished';
const statuses:Record<SetupStatus,{label:string;tone:string;group:Filter}> = {
  PENDING:{label:'Waiting for next session',tone:'text-indigo-200 bg-indigo-950/40 border-indigo-800/60',group:'waiting'},
  FILLED:{label:'Paper entry recorded',tone:'text-emerald-200 bg-emerald-950/30 border-emerald-800/60',group:'open'},
  SKIPPED:{label:'Skipped — no entry',tone:'text-slate-300 bg-slate-950/40 border-slate-700',group:'finished'},
  CANCELLED:{label:'Cancelled — no entry',tone:'text-slate-300 bg-slate-950/40 border-slate-700',group:'finished'},
  EXITED:{label:'Paper exit recorded',tone:'text-slate-200 bg-slate-800/60 border-slate-700',group:'finished'},
  UNRESOLVED:{label:'Status unresolved',tone:'text-amber-200 bg-amber-950/20 border-amber-800/60',group:'finished'},
};
const finite=(v:unknown):v is number=>typeof v==='number'&&Number.isFinite(v);
const money=(v:unknown)=>finite(v)?v.toLocaleString('en-IN',{style:'currency',currency:'INR',minimumFractionDigits:2,maximumFractionDigits:2}):'—';
const whole=(v:unknown)=>finite(v)&&v>0&&Number.isInteger(v)?v.toLocaleString('en-IN'):'—';
function validDate(v?:string|null):v is string {
  if(typeof v!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(v))return false;
  const date=new Date(v+'T00:00:00Z');
  // Do not accept a normalized impossible date, e.g. February 31.
  return Number.isFinite(date.valueOf())&&date.toISOString().slice(0,10)===v;
}
type PendingStage = {label:string;tone:string;message:string};
function pendingStage(s:Setup,sessionDate:string):PendingStage {
  // The server's IST calendar date (not browser clock or price timestamp)
  // is the comparison basis. This never infers market state or a fill.
  const reviewTone='text-amber-200 bg-amber-950/20 border-amber-800/60';
  if(!validDate(sessionDate)||!validDate(s.next_session)||s.next_session<=s.signal_date)return {
    label:'Session not verified',tone:reviewTone,
    message:'Planned session is not verified. Outcome requires a completed-session evaluation.',
  };
  if(s.next_session<sessionDate)return {
    label:'Evaluation overdue / not verified',tone:reviewTone,
    message:'Planned session has passed without a recorded outcome. Do not assume a fill or cancellation; a completed-session evaluation must verify it.',
  };
  if(s.next_session===sessionDate)return {
    label:"Today's setup — Awaiting evaluation",tone:statuses.PENDING.tone,
    message:'Planned for today. Daily paper outcome is recorded by evaluation after the planned session completes.',
  };
  return {
    label:statuses.PENDING.label,tone:statuses.PENDING.tone,
    message:'Watch only. Daily paper outcome is recorded by evaluation after the planned session completes.',
  };
}
function day(v?:string|null){return validDate(v)?new Intl.DateTimeFormat('en-IN',{day:'2-digit',month:'short',year:'numeric',timeZone:'Asia/Kolkata'}).format(new Date(v+'T00:00:00+05:30')):'Not recorded';}
function stamp(v?:string|null){
  // A recorded date must never be converted into a midnight fill timestamp.
  if(validDate(v))return day(v)+' (date only)';
  if(!v||!/(Z|[+-]\d{2}:?\d{2})$/i.test(v))return 'Time not recorded';
  const d=new Date(v);
  return Number.isFinite(d.valueOf())?new Intl.DateTimeFormat('en-IN',{day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZone:'Asia/Kolkata'}).format(d)+' IST':'Time not recorded';
}
function isWatchlist(value:unknown):value is Watchlist {
  const v=value as Watchlist;
  return !!v && typeof v==='object'&&validDate(v.session_date)&&typeof v.server_time==='string'&&typeof v.storage_available==='boolean'&&Array.isArray(v.setups)&&v.setups.every(s=>!!s&&typeof s==='object'&&typeof s.order_key==='string'&&typeof s.study_id==='string'&&typeof s.strategy_id==='string'&&typeof s.symbol==='string'&&validDate(s.signal_date)&&Object.prototype.hasOwnProperty.call(statuses,s.status));
}
function plannedQty(s:Setup) {return s.risk_qty===undefined?s.research_qty:s.risk_qty;}
function stopRisk(s:Setup) {
  // Current study's virtual sizing is research_qty; never infer quantity from practical/display size.
  if(s.estimated_stop_risk!==undefined)return finite(s.estimated_stop_risk)&&s.estimated_stop_risk>=0?s.estimated_stop_risk:null;
  const qty=plannedQty(s);
  return finite(s.planned_entry)&&finite(s.stop_price)&&finite(qty)&&s.planned_entry>s.stop_price&&s.stop_price>0&&qty>0&&Number.isInteger(qty)?(s.planned_entry-s.stop_price)*qty:null;
}
function targetLabel(t?:PaperTarget|null) {
  if(t?.kind==='REFERENCE_2R'&&t.fixed_model_target===false)return '2R reference target';
  if(t?.kind==='MODEL_TARGET'&&t.fixed_model_target===true)return 'Model target';
  return 'Target';
}
function targetPrice(t?:PaperTarget|null) {
  return ((t?.kind==='REFERENCE_2R'&&t.fixed_model_target===false)||(t?.kind==='MODEL_TARGET'&&t.fixed_model_target===true))
    &&finite(t.price)&&t.price>0?money(t.price):'Unavailable';
}
function targetNote(t?:PaperTarget|null) {
  if(t?.kind==='REFERENCE_2R'&&t.fixed_model_target===false&&finite(t.price)&&t.price>0)return '2R reference, not model exit. No fixed target.';
  if(t?.kind==='MODEL_TARGET'&&t.fixed_model_target===true&&finite(t.price)&&t.price>0)return 'Recorded model target.';
  return t?.fixed_model_target===false?'Reference unavailable. No fixed target.':'Target not verified.';
}
function Field({label,value}:{label:string;value:React.ReactNode}) {
  return <div className="min-w-0 rounded-md bg-slate-950/35 p-2"><p className="text-[11px] text-slate-400">{label}</p><p className="mt-0.5 text-sm font-semibold tabular-nums break-words text-slate-100">{value}</p></div>;
}
function SetupCard({setup:s,name,onActivity,sessionDate}:{setup:Setup;name:string;onActivity:(date:string)=>void;sessionDate:string}){
  const pending=s.status==='PENDING'?pendingStage(s,sessionDate):null;
  const info=pending||statuses[s.status];
  const recorded=s.exit?.recorded_at||s.fill?.recorded_at||s.outcome?.recorded_at||s.created_at;
  // Select a genuine lifecycle date, not the planned next-session date.
  const activityDay=[s.exit?.exit_date,s.fill?.entry_date,s.outcome?.session_date,s.signal_date].find(v=>validDate(v)&&v! <= sessionDate);
  return <article className="min-w-0 rounded-lg border border-slate-800 bg-slate-950/25 p-3 space-y-2.5" data-testid={'paper-setup-'+s.order_key}>
    <div className="flex flex-wrap items-start justify-between gap-2"><div className="min-w-0"><h3 className="flex min-w-0 items-center gap-2 font-semibold text-base text-slate-100 break-words"><StockLogo symbol={s.symbol} market="IN" exchange="NSE" size={24}/><span className="min-w-0 break-words">{s.symbol}</span></h3><p className="mt-0.5 text-xs text-slate-300 break-words">{name}</p>{s.study_name&&<p className="text-[11px] text-slate-400 break-words">{s.study_name}</p>}</div><div className="flex items-center gap-1 flex-wrap"><span className={'rounded-md border px-2 py-1 text-[11px] font-semibold '+info.tone}>{info.label}</span><HintPopover label={'Setup reasons for '+s.symbol}><div className="space-y-2"><p>{s.signal_reason||'No recorded setup reason.'}</p>{s.outcome?.reason&&<p><b>Outcome: </b>{s.outcome.reason}</p>}{s.exit?.reason&&<p><b>Exit: </b>{s.exit.reason}</p>}{validDate(s.planned_exit_date)&&<p>Planned exit date {day(s.planned_exit_date)}</p>}{finite(s.practical_qty)&&<p>Practical quantity {s.practical_qty} (not the paper fill quantity)</p>}{finite(s.initial_capital)&&<p>Starting virtual capital {money(s.initial_capital)}</p>}{s.updated_at&&<p>Record updated {stamp(s.updated_at)} (not execution time)</p>}</div></HintPopover></div></div>
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-400"><span>Setup date <b className="text-slate-200">{day(s.signal_date)}</b></span><span>Planned session <b className="text-slate-200">{day(s.next_session)}</b></span></div>
    <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5">
      <Field label="Planned entry" value={money(s.planned_entry)}/><Field label="Stop-loss" value={money(s.stop_price)}/><Field label={targetLabel(s.planned_target)} value={targetPrice(s.planned_target)}/>
      <Field label="Planned paper qty" value={whole(plannedQty(s))}/><Field label="Est. stop risk" value={money(stopRisk(s))}/>
    </div>
    <p className="text-[11px] text-slate-300">{targetNote(s.planned_target)}{s.model_exit_rule&&<span> {s.model_exit_rule}.</span>}</p>
    <p className="text-[11px] text-slate-400">Planned levels only. Stop-distance risk excludes fees and price gaps; not a fill or guaranteed loss limit.</p>
    {pending&&<p className={'text-xs '+(pending.tone===statuses.PENDING.tone?'text-indigo-200':'text-amber-200')}>{pending.message}{!s.fill&&' No recorded paper buy.'}</p>}
    {s.fill&&<div className="border-t border-slate-800 pt-2 text-xs space-y-1"><p className="font-semibold text-emerald-200">Recorded paper entry · {day(s.fill.entry_date)}</p><p className="text-slate-200 tabular-nums">{money(s.fill.entry_price)} · {whole(s.fill.qty)} units</p><div className="grid grid-cols-2 gap-1.5"><Field label="Recorded fill stop-loss" value={money(s.fill.stop_price)}/><Field label={'Fill '+targetLabel(s.fill_target)} value={targetPrice(s.fill_target)}/></div><p className="text-slate-300">{targetNote(s.fill_target)}{s.fill_model_exit_rule&&<span> {s.fill_model_exit_rule}.</span>}</p><p className="text-slate-400">Daily simulated fill; exact exchange execution time not recorded.</p></div>}
    {s.exit&&<div className="border-t border-slate-800 pt-2 text-xs space-y-1"><p className="font-semibold text-slate-100">Recorded paper exit · {day(s.exit.exit_date)}</p><p className="text-slate-200 tabular-nums">Exit {money(s.exit.exit_price)} · Net paper P&amp;L {money(s.exit.net_pnl)}</p></div>}
    {s.status==='UNRESOLVED'&&<p className="text-xs text-amber-200">No verified terminal outcome; do not assume a fill or cancellation.</p>}
    <div className="flex flex-wrap gap-x-3 gap-y-1 items-center justify-between border-t border-slate-800 pt-2"><div className="min-w-0 text-[11px] text-slate-400">Source: recorded strategy study · {recorded?('Recorded '+stamp(recorded)):'Setup date only'}{validDate(s.data_through_date)&&<span className="block">Setup data through {day(s.data_through_date)}</span>}</div>{activityDay&&<button type="button" aria-label={'View recorded activity for '+s.symbol+', '+activityDay} onClick={()=>onActivity(activityDay)} className="inline-flex items-center gap-1.5 min-h-[44px] rounded-md border border-slate-700 px-2.5 text-xs font-semibold text-slate-200"><ArrowDown className="w-3.5 h-3.5"/> View activity</button>}</div>

  </article>;
}

export function SwingPaperWatchlist({refreshKey,names,onActivity,onAvailable}:{refreshKey:number;names:Record<string,string>;onActivity:(date:string)=>void;onAvailable:(available:boolean)=>void}) {
  const [data,setData]=useState<Watchlist|null>(null),[loading,setLoading]=useState(true),[error,setError]=useState(false);
  const [filter,setFilter]=useState<Filter>('all'),[expanded,setExpanded]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    setLoading(true);setError(false);setData(null);onAvailable(false);
    // Defer until the next task so React StrictMode's discarded mount cannot issue a duplicate DB read.
    const timer=window.setTimeout(()=>{void fetchJson<unknown>(API_BASE+'/lab/paper-watchlist',{signal:controller.signal}).then(value=>{
      if(controller.signal.aborted)return;
      if(!isWatchlist(value)||!value.storage_available)throw new Error('Watchlist evidence unavailable');
      setData(value);onAvailable(true);
    }).catch(()=>{if(!controller.signal.aborted){setError(true);onAvailable(false);}})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false);});},0);
    return()=>{window.clearTimeout(timer);controller.abort();};
  },[refreshKey,onAvailable]);
  const rows=data?.setups||[];
  const visible=rows.filter(s=>filter==='all'||statuses[s.status].group===filter);
  const sorted=[...visible].sort((a,b)=>{
    const rank=(s:Setup)=>s.status==='PENDING'?0:s.status==='FILLED'?1:2;
    return rank(a)-rank(b)||b.signal_date.localeCompare(a.signal_date)||a.symbol.localeCompare(b.symbol);
  });
  return <section data-testid="swing-paper-watchlist" aria-label="Automatic paper watchlist" className="min-w-0 rounded-xl border border-slate-700/80 bg-slate-900/65 p-3 sm:p-4 space-y-3">
    <div className="flex flex-wrap items-start justify-between gap-2"><div className="min-w-0"><h2 className="flex items-center gap-2 text-base font-semibold text-slate-100"><ListChecks className="w-4 h-4 shrink-0 text-indigo-400"/> Automatic paper watchlist</h2><p className="mt-1 text-xs text-slate-400">Strategy-generated Swing setups and recorded outcomes. Separate from your manual watchlist; no broker orders.</p></div><span className="rounded-md border border-slate-700 bg-slate-950/35 px-2 py-1 text-[11px] text-slate-300">Paper only</span></div>
    {loading?<p className="flex gap-2 items-center text-xs text-slate-400 py-2"><Loader2 className="w-4 h-4 animate-spin"/> Loading recorded setups...</p>:error?<div className="rounded-lg border border-slate-700 p-3 text-xs text-slate-300"><p className="font-semibold">Automatic watchlist records unavailable.</p><p className="mt-1">This does not mean no setups exist. The existing study records below remain separate; refresh records to retry.</p></div>:data&&<>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-400"><span>Data through <b className="text-slate-200">{day(data.source_data_through_date)}</b></span><span>Read {stamp(data.server_time)}</span></div>
      <div className="flex flex-wrap gap-1.5" aria-label="Filter automatic paper setups">{([{key:'all',label:'All'},{key:'waiting',label:'Waiting'},{key:'open',label:'In paper'},{key:'finished',label:'Finished / review'}] as {key:Filter;label:string}[]).map(x=><button type="button" key={x.key} aria-pressed={filter===x.key} onClick={()=>{setFilter(x.key);setExpanded(false);}} className={'min-h-[44px] px-3 rounded-md border text-xs font-medium '+(filter===x.key?'bg-indigo-950/50 border-indigo-700 text-indigo-200':'border-slate-700 text-slate-300')}>{x.label} ({x.key==='all'?rows.length:rows.filter(s=>statuses[s.status].group===x.key).length})</button>)}</div>
      {sorted.length===0?<p className="flex items-start gap-2 rounded-lg border border-dashed border-slate-700 p-3 text-xs text-slate-400"><Telescope className="w-4 h-4 shrink-0"/>{filter==='all'?'No recorded automatic setups in the available study history. This is not proof that no strategy was evaluated.':'No recorded setups in this group.'}</p>:<div className="grid grid-cols-1 xl:grid-cols-2 gap-2">{(expanded?sorted:sorted.slice(0,6)).map(s=><SetupCard key={s.order_key} setup={s} name={names[s.strategy_id]||s.strategy_id} onActivity={onActivity} sessionDate={data.session_date}/>)}</div>}
      {sorted.length>6&&<button type="button" aria-expanded={expanded} onClick={()=>setExpanded(v=>!v)} className="min-h-[44px] rounded-md border border-slate-700 px-3 text-xs font-semibold text-slate-300">{expanded?'Show fewer setups':'Show all '+sorted.length+' setups'}</button>}
      {data.coverage?.history_complete!==true&&<details className="text-[11px] text-slate-400"><summary className="cursor-pointer min-h-[32px] flex items-center gap-1.5"><Clock className="w-3.5 h-3.5"/> Recorded history is limited</summary><p>{data.coverage?.reason||'Earlier lifecycle records may not be available. Missing evidence is not a fill, skip or no-signal result.'}</p></details>}
    </>}
  </section>;
}
