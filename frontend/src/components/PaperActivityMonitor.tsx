import { StockLogo } from './StockLogo';
import { useEffect, useRef, useState } from 'react';
import { Activity, AlertCircle, CalendarDays, ChevronDown, Clock3, LineChart, Loader2, RefreshCw } from 'lucide-react';
import { API_BASE, fetchJson } from '../api/client';
import { ChartModal, type TradeChartContext } from './ChartModal';
import type { FnoContract } from '../types/fno';
import { FnoSlotCoverage } from './FnoSlotCoverage';
import { OpportunityPipeline } from './OpportunityPipeline';

type Mode = 'fno' | 'swing';
type CountKey = 'recorded_attempts'|'recorded_evaluations'|'open_entries_on_selected_day'|'completed_evaluations'|'verified_observations'|'signals'|'rejected'|'pending'|'cancelled'|'expired'|'expired_or_cutoff'|'entries'|'exits'|'unresolved'|'no_signal_latest';
type Counts = Partial<Record<CountKey, number | null>>;
type Position = { id?: number; symbol?: string; qty?: number; entry_date?: string; entry_price?: number; signal_key?: string; contract?: FnoContract; entered_at?: string; planned_exit_date?: string; planned_exit_at?: string };
type Pending = { symbol?: string; contract?: FnoContract; reason?: string; expires_at?: string; signal_date?: string; planned_entry?: number };
type Strategy = {
  study_id?: string; strategy_id: string; name?: string; enabled?: boolean | null; revision?: number | null;
  status?: string | null; reason?: string | null; balance_as_of_date?: string | null; balance_as_of_at?: string | null; pnl_scope?: string | null; cash?: number | null; equity?: number | null; realized_pnl?: number | null;
  open_position?: Position | null; holdings?: Position[] | null; pending_signal?: Pending | null; pending_orders?: Pending[] | null;
  counts?: Counts; latest_candidate?: { status?: string; reason?: string; technical_reason?: string; signal_timestamp?: string; total_risk?: number; quantity?: number } | null;
};
type ActivityRecord = {
  at?: string | null; started_at?: string | null; slot_start?: string | null; slot_end?: string | null; completed_evaluation?: boolean | null; kind: string; status?: string | null; reason?: string | null; strategy_id?: string | null; study_id?: string | null;
  slot_index?: number | null; session_date?: string | null; event_id?: string | null; event_type?: string | null; trade_id?: number | null; holding_id?: number | null; persisted_at?: string | null;
  symbol?: string | null; side?: string | null; contract?: FnoContract | null; quantity?: number | null; price?: number | null;
  fees?: number | null; total_risk?: number | null; net_pnl?: number | null; telegram_status?: string | null;
};
type Monitor = {
  session_date: string; server_time: string; paper_only: boolean; storage_available?: boolean | null;
  config: { paper_enabled?: boolean | null; provider_configured?: boolean | null; telegram_enabled?: boolean | null; telegram_configured?: boolean | null; alerts_enabled?: boolean | null };
  readiness: { status?: string | null; reason?: string | null; schema_status?: string | null; calendar_open?: boolean | null; calendar_verified?: boolean | null; daily_session_finalized?: boolean | null; run_allowed?: boolean | null };
  timing: { last_observation_at?: string | null; last_attempt_at?: string | null; last_evaluation_at?: string | null; next_intended_run_at?: string | null; market_open?: boolean | null };
  counts: Counts; coverage: {attempt_audit_complete?: boolean | null; latest_state_without_attempt_audit?: boolean | null; activity_truncated?: boolean | null; reason?: string | null};
  strategies: Strategy[]; activity: ActivityRecord[];
  slot_coverage?: unknown;
  continuous_observation?: {enabled?:boolean; status?:string; reason?:string; quote?:{price?:number;exchange_ts?:string}|null; distinct_trade_timestamps?:number|null; observed_gap_transitions?:number|null; provisional_reference?:{completed_bar_end?:string;levels?:Array<{strategy_id:string;strategy_revision:number;kind:string;high:number;low:number;relation:string}>}|null};
  risk_monitor?: { enabled?:boolean; mode?:string; interval_seconds?:number; always_on?:boolean; durable_coverage?:boolean; last_check?:{status?:string;checked_at?:string;observed_positions?:number;closed_positions?:number}|null };
  source_data_through_date?: string | null;
  studies?: Array<{study_id:string;name:string;status:string;start_date?:string;strategy_count?:number}>;
  job_telemetry?: {available?:boolean;reason?:string;recorded_jobs?:number|null;latest_job_at?:string|null};
};
type ChartSelection = {symbol:string;context:TradeChartContext};

const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);
const formatCount = (value: unknown) => finite(value) && value >= 0 && Number.isInteger(value) ? value.toLocaleString('en-IN') : '—';
const money = (value: unknown) => finite(value) ? value.toLocaleString('en-IN',{style:'currency',currency:'INR',maximumFractionDigits:2}) : '—';
const pnlTone = (value: unknown) => finite(value) ? value > 0 ? 'text-emerald-300' : value < 0 ? 'text-rose-300' : 'text-slate-300' : 'text-slate-500';
function todayInIst(value = new Date()) {
  if (!Number.isFinite(value.valueOf())) return '';
  const parts = new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(value);
  const part=(kind:Intl.DateTimeFormatPartTypes)=>parts.find(p=>p.type===kind)?.value;
  return `${part('year')}-${part('month')}-${part('day')}`;
}
function dateLabel(day?:string|null) {
  if (!day || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return 'Not recorded';
  const date=new Date(day+'T00:00:00+05:30');
  return Number.isFinite(date.valueOf()) ? new Intl.DateTimeFormat('en-IN',{day:'2-digit',month:'short',year:'numeric',timeZone:'Asia/Kolkata'}).format(date) : 'Not recorded';
}
function stamp(value?:string|null) {
  if (!value) return 'Not recorded';
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return `${dateLabel(value)} (date only)`;
  if (!/(Z|[+-]\d{2}:?\d{2})$/i.test(value)) return 'Time unverified';
  const date=new Date(value);
  if (!Number.isFinite(date.valueOf())) return 'Time unverified';
  return `${new Intl.DateTimeFormat('en-IN',{day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZone:'Asia/Kolkata'}).format(date)} IST`;
}
const clean = (value?:string|null) => value ? value.replace(/_/g,' ').toLowerCase().replace(/^./, c=>c.toUpperCase()) : 'Unknown';
function friendlyReason(reason?:string|null) {
  if(!reason) return '';
  const known: Record<string,string> = {
    FNO_DISABLED:'Local F&O paper execution is disabled.',
    LAB_PAPER_DISABLED:'Local Swing paper execution is disabled.',
    ONE_ATM_LOT_EXCEEDS_FULL_PREMIUM_RISK_OR_CASH_CAP:'One whole lot exceeds the allowed premium or cash limit. No paper entry.',
    NO_FRESH_OPENING_RANGE_BREAKOUT:'No confirmed opening-range breakout.',
    INSUFFICIENT_EXECUTABLE_BID_DEPTH:'Not enough available buy-side quantity.',
    INSUFFICIENT_EXECUTABLE_ASK_DEPTH:'Not enough available sell-side quantity.',
    SPREAD_TOO_WIDE:'Bid/ask spread exceeds the limit.',
    STALE_OPTION_QUOTE:'Option quote is too old.',
    NO_NEAR_ATM_CONTRACT_WITH_7_TO_21_DTE:'No eligible near-ATM option with 7–21 days to expiry.',
    TODAY_DAILY_SESSION_NOT_FINALIZED:'The exchange daily session has not finalized. No completed daily evaluation is implied.',
  };
  if(/^NO_\d+BAR_BREAKOUT_ALIGNED_WITH_EMA\d+$/.test(reason)) return 'No confirmed breakout aligned with the moving average.';
  return known[reason] || (/^[A-Z_0-9]+$/.test(reason)?clean(reason):reason);
}
function readinessLabel(status?:string|null) {
  if(status==='READY') return 'Ready to evaluate';
  if(status==='REJECTED') return 'Entry blocked';
  if(status==='MARKET_CLOSED') return 'Market closed';
  if(status==='RUNNING') return 'Attempt recorded'; // Never imply an active external workflow from a saved record.
  return clean(status);
}
function tone(status?:string|null) {
  if(status==='READY'||status==='VERIFIED'||status==='CLOSED'||status==='ENTRY'||status==='EXIT'||status==='COMPLETED') return 'border-emerald-800/70 text-emerald-300 bg-emerald-950/30';
  if(status && /FAILED|ERROR|UNAVAILABLE|STALE|BLOCK|REJECT|UNRESOLVED|REVIEW|EXPIRED|CANCEL/.test(status)) return 'border-amber-800/60 text-amber-300 bg-amber-950/30';
  return 'border-slate-700 text-slate-300 bg-slate-950/40';
}
function Badge({children,className=''}:{children:React.ReactNode;className?:string}) {
  return <span className={`inline-flex max-w-full break-words rounded-md border px-2 py-1 text-[11px] font-semibold ${className}`}>{children}</span>;
}
function ConfigBadge({name,value}:{name:string;value?:boolean|null}) {
  return <Badge className={value===true?'border-emerald-800/70 bg-emerald-950/30 text-emerald-300':value===false?'border-slate-700 bg-slate-950/40 text-slate-300':'border-amber-800/60 bg-amber-950/25 text-amber-200'}>{name} {value===true?'ON':value===false?'OFF':'unknown'}</Badge>;
}
const lifecycle: {key:CountKey;label:string}[]=[{key:'signals',label:'Eligible signals'},{key:'rejected',label:'Blocked setups'},{key:'pending',label:'Pending'},{key:'cancelled',label:'Cancelled'},{key:'expired_or_cutoff',label:'Expired / cutoff'},{key:'entries',label:'Paper entries'},{key:'exits',label:'Paper exits'},{key:'unresolved',label:'Unresolved'}];
function CountCell({label,value,hint}:{label:string;value:unknown;hint?:string}) {
  return <div className="min-w-0 rounded-lg border border-slate-800 bg-slate-950/35 px-2.5 py-2.5"><p className="text-[11px] leading-tight text-slate-400">{label}</p><p className="mt-1 text-base font-semibold tabular-nums text-slate-100 break-words">{formatCount(value)}</p>{hint&&<p className="mt-1 text-[10px] leading-snug text-slate-500">{hint}</p>}</div>;
}
function contractLabel(contract?:FnoContract|null) {
  if(!contract)return '';
  return [contract.option_type,finite(contract.strike)?String(contract.strike):null,contract.expiry].filter(Boolean).join(' · ');
}
function eventChart(mode:Mode,row:ActivityRecord):ChartSelection|null {
  if(row.kind!=='EVENT') return null;
  if(mode==='fno' && row.event_id && row.contract?.instrument_key) return {symbol:`NIFTY ${contractLabel(row.contract)}`,context:{tradeId:row.event_id,tradeType:'fno',chartPath:'/fno/events/'+encodeURIComponent(row.event_id)+'/chart',reason_text:row.reason}};
  if(mode==='swing' && row.event_type==='OPEN_HOLDING' && finite(row.holding_id) && Number.isInteger(row.holding_id) && row.holding_id>0 && row.symbol) return {symbol:row.symbol,context:{tradeId:row.holding_id,tradeType:'holding',chartPath:'/lab/trade/holding/'+encodeURIComponent(String(row.holding_id))+'/chart',reason_text:row.reason}};
  if(mode==='swing' && finite(row.trade_id) && Number.isInteger(row.trade_id) && row.trade_id>0 && row.symbol) return {symbol:row.symbol,context:{tradeId:row.trade_id,tradeType:'paper',chartPath:'/lab/trade/paper/'+encodeURIComponent(String(row.trade_id))+'/chart',reason_text:row.reason}};
  return null;
}
function positionChart(mode:Mode,strategy:Strategy,position:Position):ChartSelection|null {
  if(mode==='fno' && position.signal_key && position.contract?.instrument_key) return {symbol:`NIFTY ${contractLabel(position.contract)}`,context:{tradeId:position.signal_key,tradeType:'fno',chartPath:'/fno/positions/'+encodeURIComponent(strategy.strategy_id)+'/chart?signal_key='+encodeURIComponent(position.signal_key),entry_date:position.entered_at,entry_price:position.entry_price,planned_exit_date:position.planned_exit_at}};
  if(mode==='swing' && finite(position.id) && Number.isInteger(position.id) && position.id>0 && position.symbol) return {symbol:position.symbol,context:{tradeId:position.id,tradeType:'holding',chartPath:'/lab/trade/holding/'+encodeURIComponent(String(position.id))+'/chart',entry_date:position.entry_date,entry_price:position.entry_price,planned_exit_date:position.planned_exit_date}};
  return null;
}
function ChartButton({onClick,label}:{onClick:()=>void;label:string}) {
  return <button type="button" aria-label={label} onClick={onClick} className="min-h-[44px] inline-flex max-w-full items-center gap-1.5 rounded-md border border-indigo-800/60 bg-indigo-950/30 px-2.5 py-1.5 text-xs font-semibold text-indigo-300 hover:bg-indigo-950 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400"><LineChart className="w-4 h-4 shrink-0"/> View chart</button>;
}
function isStoredFill(mode:Mode,row:ActivityRecord) {
  return row.kind==='EVENT' && (row.event_type==='ENTRY'||row.event_type==='EXIT') && eventChart(mode,row)!==null;
}
function recordName(row:ActivityRecord, mode:Mode) {
  if(row.kind==='EVALUATION') return `Recorded daily evaluation · ${readinessLabel(row.status)}`;
  if(row.kind==='ATTEMPT') return `Evaluation attempt · ${readinessLabel(row.status)}`;
  if(row.kind==='OBSERVATION') return row.slot_index!=null ? 'Archived quote observation' : 'Recorded valuation';
  if(row.kind==='LATEST_STATE') return 'Latest saved state';
  if(row.kind==='STRATEGY_RESULT') return `Strategy evaluation · ${readinessLabel(row.status)}`;
  if(row.kind==='EVENT') {
    if((row.event_type==='ENTRY'||row.event_type==='EXIT')&&!isStoredFill(mode,row))return 'Unverified fill record';
    switch(row.event_type){case 'ENTRY':return 'Paper entry';case 'EXIT':return 'Paper exit';case 'OPEN_HOLDING':return 'Open paper holding';case 'SIGNAL':return 'Signal (not a fill)';case 'REJECTED':return 'Blocked setup';case 'CANCEL':case 'CANCELLED':return 'Cancelled signal';case 'EXPIRED':return 'Expired signal';case 'REVIEW_REQUIRED':return 'Unresolved / review required';default:return clean(row.event_type||row.status);}
  }
  return clean(row.kind);
}
function isMonitor(data:unknown):data is Monitor {
  const d=data as Monitor;
  return !!d && typeof d==='object' && typeof d.session_date==='string' && /^\d{4}-\d{2}-\d{2}$/.test(d.session_date) && typeof d.server_time==='string' && d.paper_only===true && !!d.config && !!d.readiness && !!d.timing && !!d.counts && !!d.coverage && Array.isArray(d.strategies)&&Array.isArray(d.activity);
}

function StrategyRow({strategy,mode,onChart,studyName,outcome}:{strategy:Strategy;mode:Mode;onChart:(chart:ChartSelection)=>void;studyName?:string;outcome?:ActivityRecord}) {
  const c=strategy.counts||{}; const positions=mode==='swing'?(strategy.holdings||[]):strategy.open_position?[strategy.open_position]:[];
  return <details className="group min-w-0 rounded-lg border border-slate-800 bg-slate-950/25" data-testid={'monitor-strategy-'+strategy.strategy_id}>
    <summary className="list-none cursor-pointer flex flex-col sm:flex-row sm:items-center gap-2 px-3 py-3 min-h-[44px] focus-visible:outline focus-visible:outline-indigo-400 rounded-lg">
      <div className="min-w-0 flex-1"><div className="flex flex-wrap items-center gap-1.5"><span className="text-sm text-slate-100 font-semibold break-words">{strategy.name||strategy.strategy_id}</span><ConfigBadge name="Rule" value={strategy.enabled}/></div><div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">{studyName&&<span className="text-[11px] text-slate-500">{studyName}</span>}<span className={`text-xs ${tone(strategy.status).split(' ')[1]}`}>{readinessLabel(strategy.status)}</span><span className="text-[11px] text-slate-400">{formatCount(c.signals)} eligible · {formatCount(c.entries)} entries · {formatCount(c.exits)} exits</span></div>{outcome?.at&&<p className="mt-1 text-[11px] font-semibold text-slate-300" data-testid="strategy-outcome-time">{outcome.kind==='LATEST_STATE'?'Latest saved result':'Recorded result'}: {stamp(outcome.at)}</p>}{strategy.reason&&<p className="mt-1 text-xs leading-snug text-slate-300 break-words">{friendlyReason(strategy.reason)}</p>}{strategy.latest_candidate?.status==='REJECTED'&&finite(strategy.latest_candidate.total_risk)&&<p className="mt-1 text-xs text-slate-200">Estimated lot exposure {money(strategy.latest_candidate.total_risk)}{finite(strategy.latest_candidate.quantity)&&strategy.latest_candidate.quantity>0?` · ${strategy.latest_candidate.quantity} units`:''}</p>}</div>
      <div className="flex items-center justify-between gap-3 shrink-0"><span className="text-xs text-slate-400">{strategy.pnl_scope==='PAPER_ACCOUNT_LIFETIME'?'Lifetime realized':'Recorded realized'} <strong className={`ml-1 tabular-nums ${pnlTone(strategy.realized_pnl)}`}>{money(strategy.realized_pnl)}</strong></span><ChevronDown className="w-4 h-4 text-slate-500 transition-transform group-open:rotate-180 shrink-0"/></div>
    </summary>
    <div className="border-t border-slate-800 px-3 pb-3 pt-2 space-y-2 text-xs text-slate-400">
      {strategy.reason&&friendlyReason(strategy.reason)!==strategy.reason&&<p className="text-[11px] text-slate-400 break-words">Reason code: {strategy.reason}</p>}{strategy.latest_candidate?.signal_timestamp&&<p>Technical candle closed {stamp(strategy.latest_candidate.signal_timestamp)} (not an entry time)</p>}{strategy.latest_candidate?.technical_reason&&<p>{strategy.latest_candidate.technical_reason}</p>}
      {strategy.latest_candidate?.reason && strategy.latest_candidate.reason!==strategy.reason && <p>Latest candidate: {clean(strategy.latest_candidate.status)} · {friendlyReason(strategy.latest_candidate.reason)}</p>}
      {strategy.revision!=null&&<p>Revision {strategy.revision}</p>}{strategy.balance_as_of_at?<p>Recorded balance as of {stamp(strategy.balance_as_of_at)}</p>:strategy.balance_as_of_date&&<p>Recorded balance as of {dateLabel(strategy.balance_as_of_date)}</p>}{strategy.pnl_scope==='PAPER_ACCOUNT_LIFETIME'&&<p>Lifetime account P&amp;L, not a selected-date profit figure.</p>}
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2"><span>Recorded cash <b className="block text-slate-200">{money(strategy.cash)}</b></span><span>Recorded equity <b className="block text-slate-200">{money(strategy.equity)}</b></span><span>Realized paper P&amp;L <b className={`block ${pnlTone(strategy.realized_pnl)}`}>{money(strategy.realized_pnl)}</b></span></div>
      <div className="flex flex-wrap gap-x-3 gap-y-1">{lifecycle.filter(item=>!['signals','entries','exits'].includes(item.key)).map(item=><span key={item.key}>{item.label} <b className="text-slate-200">{formatCount(item.key==='expired_or_cutoff'&&c[item.key]===undefined?c.expired:c[item.key])}</b></span>)}</div>
      {positions.map((position,i)=>{const chart=positionChart(mode,strategy,position);const name=position.symbol||contractLabel(position.contract)||'Recorded position';return <div key={position.id??position.signal_key??i} className="flex flex-wrap justify-between items-center gap-2 rounded-lg border border-slate-800 px-2 py-1.5"><span className="inline-flex min-w-0 items-center gap-2">{mode==='swing'&&position.symbol&&<StockLogo symbol={position.symbol} market="IN" exchange="NSE" size={20}/>}<span className="min-w-0 break-words">Open paper position · {name}</span></span>{chart&&<ChartButton label={`View recorded position chart for ${name}`} onClick={()=>onChart(chart)}/>}</div>;})}
      {(mode==='swing'?(strategy.pending_orders||(strategy.pending_signal?[strategy.pending_signal]:[])):strategy.pending_signal?[strategy.pending_signal]:[]).map((pending,i)=><p key={`${pending.symbol||contractLabel(pending.contract)}:${i}`} className="flex items-center gap-2 rounded-md border border-indigo-800/50 bg-indigo-950/15 p-2 text-indigo-200">{mode==='swing'&&pending.symbol&&<StockLogo symbol={pending.symbol} market="IN" exchange="NSE" size={20}/>}<span className="min-w-0 break-words">Pending signal · {pending.symbol||contractLabel(pending.contract)||'Recorded setup'} (not filled){pending.expires_at ? ` · expires ${stamp(pending.expires_at)}`:''}</span></p>)}
    </div>
  </details>;
}

export function PaperActivityMonitor({mode,refreshKey=0,onAvailable,requestedDay}:{mode:Mode;refreshKey?:number;onAvailable?:(available:boolean)=>void;requestedDay?:{day:string;key:number}|null}) {
  const [day,setDay]=useState('');
  const [read,setRead]=useState<{key:string;data:Monitor;at:string}|null>(null);
  const [failure,setFailure]=useState<{key:string;reason:string}|null>(null);
  const [loading,setLoading]=useState(true);
  const [refresh,setRefresh]=useState(0);
  const [expandedTimeline,setExpandedTimeline]=useState(false);
  const [chart,setChart]=useState<ChartSelection|null>(null);
  const inFlight=useRef(false);
  const availabilityCallback=useRef(onAvailable);
  availabilityCallback.current=onAvailable;
  const key=mode+':'+day;
  const data=read?.key===key?read.data:null;
  useEffect(()=>setExpandedTimeline(false),[key]);
  const error=failure?.key===key?failure.reason:null;
  const stale=!!data&&!!error;
  const today=todayInIst(data?.server_time?new Date(data.server_time):new Date())||todayInIst();
  const selectedDay=day||data?.session_date||today;
  const historical=selectedDay!==today;
  useEffect(()=>{if(requestedDay&&/^\d{4}-\d{2}-\d{2}$/.test(requestedDay.day)&&requestedDay.day<=today)setDay(requestedDay.day===today?'':requestedDay.day);},[requestedDay,today]);
  useEffect(()=>{
    const abort=new AbortController();
    const url=API_BASE+(mode==='fno'?'/fno/monitor':'/lab/monitor')+(day?'?day='+encodeURIComponent(day):'');
    setLoading(true);setFailure(null);inFlight.current=true;
    fetchJson<unknown>(url,{signal:abort.signal}).then(result=>{
      if(abort.signal.aborted)return;
      if(!isMonitor(result))throw new Error('Paper activity is unavailable on this backend version. Existing account records below are separate.');
      if(day&&result.session_date!==day)throw new Error('The backend returned records for a different date. No counts displayed.');
      setRead({key,data:result,at:new Date().toISOString()});availabilityCallback.current?.(true);
    }).catch(e=>{
      if(!abort.signal.aborted){setFailure({key,reason:e instanceof Error?e.message:'Paper activity could not be read.'});availabilityCallback.current?.(false);}
    }).finally(()=>{if(!abort.signal.aborted){inFlight.current=false;setLoading(false);}});
    return()=>{abort.abort();inFlight.current=false;};
  },[mode,day,key,refresh,refreshKey]);
  useEffect(()=>{
    if(historical)return;
    // Read-only, visible-tab refresh. Never triggers a market evaluation or broker operation.
    const tick=()=>{if(document.visibilityState==='visible'&&!inFlight.current)setRefresh(n=>n+1);};
    const timer=window.setInterval(tick,mode==='fno'?90_000:180_000);
    return()=>window.clearInterval(timer);
  },[mode,historical]);
  const strategyName=(row:ActivityRecord)=>data?.strategies.find(s=>s.strategy_id===row.strategy_id&&(!row.study_id||s.study_id===row.study_id))?.name||row.strategy_id;
  // Match a strategy's own recorded outcome; never borrow a global observation or attempt time.
  const strategyOutcome=(s:Strategy)=>data?.activity.find(row=>row.strategy_id===s.strategy_id&&(!s.study_id||row.study_id===s.study_id)&&row.status===s.status&&!!row.at&&['LATEST_STATE','STRATEGY_RESULT','EVENT','EVALUATION'].includes(row.kind));
  const primaryTimeline=data?.activity.filter(row=>row.kind!=='LATEST_STATE')||[];
  const preview=(primaryTimeline.length?primaryTimeline:data?.activity||[]).slice(0,6);
  const timelineRows=expandedTimeline?data?.activity||[]:preview;
  const readinessText=data?.storage_available===false?'Storage unavailable':mode==='swing'&&data?.readiness.daily_session_finalized===false&&data.readiness.status==='READY'?'Waiting for daily finalization':readinessLabel(data?.readiness.status);
  const telegramBlocked=data?.config.telegram_enabled===true && (data.config.alerts_enabled===false || data.config.telegram_configured===false);
  return <section aria-label={`${mode==='fno'?'F&O':'Swing'} paper activity`} className="min-w-0 rounded-xl border border-slate-700/80 bg-slate-900/65 p-3 sm:p-4 space-y-3" data-testid={`${mode}-activity-monitor`}>
    <div className="flex flex-wrap items-start justify-between gap-2"><div className="min-w-0"><h2 className="flex items-center gap-2 text-base font-semibold text-slate-100"><Activity className="w-4 h-4 text-indigo-400 shrink-0"/> Paper run status</h2><p className="text-xs text-slate-400 mt-1">Today · {dateLabel(today)} IST · {mode==='fno'?'Intraday checks':'Daily evaluation'}</p></div>{data?<Badge className={stale?'border-amber-800 bg-amber-950/30 text-amber-300':tone(data.storage_available===false?'DATA_UNAVAILABLE':mode==='swing'&&data.readiness.daily_session_finalized===false&&data.readiness.status==='READY'?'WAITING':data.readiness.status)}>{stale?'Last saved read only':readinessText}</Badge>:<Badge className="border-slate-700 text-slate-400">{loading?'Checking records':'Status unavailable'}</Badge>}</div>
    {mode==='swing'&&<p className="text-xs text-slate-400">Run audit across active non-test studies returned by the server; not the selected paper study performance or research ranking.</p>}
    {data&&<div className="flex flex-wrap gap-1.5 items-center"><ConfigBadge name="Paper engine" value={stale?null:data.config.paper_enabled}/><ConfigBadge name="Telegram" value={stale?null:data.config.telegram_enabled}/>{!stale&&telegramBlocked&&<span className="text-[11px] text-amber-300">Telegram delivery blocked: {data.config.alerts_enabled===false?'global alerts off':'bot not configured'}</span>}{mode==='fno'&&<ConfigBadge name="Provider configured" value={stale?null:data.config.provider_configured}/>}<span className="text-[11px] text-slate-500">Configuration only; not proof of a successful run.</span></div>}
    {import.meta.env.DEV && data?.config.paper_enabled===false && !stale && <p className="text-xs leading-relaxed rounded-lg border border-indigo-800/50 bg-indigo-950/20 px-2.5 py-2 text-indigo-200" data-testid="development-runtime-note"><b>Development runtime: paper execution is OFF.</b> Saved study observations may come from the shared database. The intended schedule is not a local run.</p>}
    <div className="flex flex-wrap items-end gap-2">
      <label className="text-[11px] min-w-0 text-slate-400">Activity date<input aria-label={`${mode==='fno'?'F&O':'Swing'} activity date`} type="date" value={selectedDay} max={today} onChange={e=>{if(e.target.value&&e.target.value<=today)setDay(e.target.value===today?'':e.target.value);}} className="block max-w-full min-h-[44px] mt-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 text-sm text-slate-100"/></label>
      {historical&&<button type="button" onClick={()=>setDay('')} className="min-h-[44px] inline-flex items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-xs font-semibold text-slate-200"><CalendarDays className="w-3.5 h-3.5"/> Today</button>}
      <button type="button" disabled={loading} onClick={()=>setRefresh(n=>n+1)} aria-label={`Refresh ${mode==='fno'?'F&O':'Swing'} activity`} className="min-h-[44px] inline-flex items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-xs font-semibold text-slate-200 disabled:opacity-50"><RefreshCw className={`w-3.5 h-3.5 ${loading?'animate-spin':''}`}/> Refresh</button>
    </div>
    {historical&&<p className="text-xs text-amber-200/90">Viewing {dateLabel(selectedDay)}. Configuration, readiness and next schedule are current; counts and recorded activity refer to the selected date. {mode==='swing'?'Study account cards show latest saved state independently of this date filter.':'Detailed account cards below show latest saved state.'}</p>}
    {error&&<div role="status" className="text-xs border border-amber-800/60 bg-amber-950/25 rounded-lg p-2.5 text-amber-200 flex items-start gap-2"><AlertCircle className="w-4 h-4 shrink-0"/><div><b>{data?'Activity refresh unavailable':'Activity record unavailable'}</b><p className="mt-1 break-words">{error}</p>{data&&<p className="mt-1">Last successful read {stamp(read?.at)}. Counts below are saved records, not current status.</p>}</div></div>}
    {loading&&!data&&<p className="flex gap-2 items-center text-xs text-slate-400 py-3"><Loader2 className="w-4 h-4 animate-spin"/> Reading recorded activity…</p>}
    {data&&<>
      {data.readiness.reason&&<p className="text-xs text-slate-300 break-words">{friendlyReason(data.readiness.reason)}</p>}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-2">
        {([{label:'Last recorded attempt',value:data.timing.last_attempt_at},{label:'Last evaluation result',value:data.timing.last_evaluation_at},{label:mode==='fno'?'Last verified observation':'Last recorded valuation',value:data.timing.last_observation_at},{label:'Next intended run',value:data.timing.next_intended_run_at}] as const).map(item=><div key={item.label} className="min-w-0 flex items-center justify-between gap-3 sm:block rounded-lg border border-slate-800 bg-slate-950/35 p-2.5"><p className="text-[11px] text-slate-400 leading-tight flex items-center gap-1.5"><Clock3 className="w-3.5 h-3.5 shrink-0"/>{item.label}</p><p className="text-xs sm:mt-1 font-semibold text-slate-100 tabular-nums text-right sm:text-left break-words">{item.value?stamp(item.value):item.label==='Next intended run'?'Not scheduled / unknown':'Not recorded'}</p></div>)}
      </div>
      <p className="text-[11px] text-slate-500">{mode==='fno'?'15-minute research checks, subject to scheduler delay or missed runs.':'Daily completed-session evaluation, subject to scheduler and data availability.'} Intended times are not confirmed workflow launches.</p>
      <div className="grid grid-cols-3 gap-2"><CountCell label="Recorded attempts" value={data.counts.recorded_attempts} hint={finite(data.counts.recorded_attempts)?"Audited calls":"Not yet recorded"}/><CountCell label="Completed evaluations" value={data.counts.completed_evaluations} hint={mode==='swing'&&finite(data.counts.recorded_evaluations)?`${formatCount(data.counts.recorded_evaluations)} recorded evaluations`:'Recorded completions'}/>{mode==='fno'?<CountCell label="Verified observations" value={data.counts.verified_observations} hint="Archived quotes, not runs"/>:<div className="min-w-0 rounded-lg border border-slate-800 bg-slate-950/35 px-2.5 py-2.5"><p className="text-[11px] text-slate-400">Daily data through</p><p className="mt-1 font-semibold text-sm text-slate-100 break-words">{data.source_data_through_date?dateLabel(data.source_data_through_date):'—'}</p><p className="mt-1 text-[10px] text-slate-500">Verified date, not an intraday count</p></div>}</div>
      {mode==='fno'&&<FnoSlotCoverage value={data.slot_coverage} stale={stale}/>}
      {mode==='fno'&&!historical&&<section aria-label="Continuous underlying observation" className="rounded-lg border border-slate-800 bg-slate-950/35 px-3 py-2.5 space-y-1.5">
        <div className="flex items-center justify-between gap-2"><h3 className="text-xs font-semibold text-slate-100">NIFTY session watch</h3><span className="text-[10px] font-semibold text-amber-300">{!data.continuous_observation||stale?'Not verified':data.continuous_observation.enabled?`At last read: ${clean(data.continuous_observation.status)}`:'Not enabled'}</span></div>
        {!stale&&data.continuous_observation?.status==='FRESH'&&data.continuous_observation.quote&&<p className="text-xs text-slate-100 tabular-nums">{finite(data.continuous_observation.quote.price)?data.continuous_observation.quote.price.toLocaleString('en-IN',{maximumFractionDigits:2}):'-'} · {stamp(data.continuous_observation.quote.exchange_ts)}</p>}
        {data.continuous_observation?.enabled&&!stale&&<p className="text-[11px] text-slate-400">This process: {formatCount(data.continuous_observation.distinct_trade_timestamps)} distinct trade timestamps · {formatCount(data.continuous_observation.observed_gap_transitions)} observed gaps</p>}
        {!stale&&data.continuous_observation?.status==='FRESH'&&data.continuous_observation.provisional_reference?.levels?.map(level=><div key={level.strategy_id} className="text-[11px] text-slate-400 flex flex-wrap justify-between gap-1"><span>{data.strategies.find(s=>s.strategy_id===level.strategy_id)?.name||level.strategy_id} (rev {level.strategy_revision})</span><b>{clean(level.relation)} {clean(level.kind)}</b></div>)}
        <p className="text-[11px] text-slate-400">Last dashboard read, not a streaming chart. Underlying display watch only; range touches are not confirmed signals or executable option quotes. 15-minute candle-close rules remain unchanged. Process evidence resets on restart.</p>
      </section>}
      {mode==='fno'&&!historical&&<section aria-label="Open position risk checks" className="rounded-lg border border-slate-800 bg-slate-950/35 px-3 py-2.5 space-y-1.5">
        <div className="flex items-center justify-between gap-2"><h3 className="text-xs font-semibold text-slate-100">Open-position risk checks</h3><span className="text-[10px] font-semibold text-amber-300">{!data.risk_monitor||stale?'Not verified':data.risk_monitor.enabled?'Experimental polling':'Not enabled'}</span></div>
        <p className="text-[11px] text-slate-400">{data.risk_monitor?.enabled?`Nominal ${data.risk_monitor.interval_seconds ?? 10}s while backend awake · not continuous stream`:'15-minute scan records do not prove continuous stop or exit monitoring.'}</p>
        {data.risk_monitor?.last_check&&<p className="text-[11px] text-slate-400">Last process check: {stamp(data.risk_monitor.last_check.checked_at)} · {clean(data.risk_monitor.last_check.status)}{finite(data.risk_monitor.last_check.observed_positions)?` · ${data.risk_monitor.last_check.observed_positions} observed positions`:''}</p>}
      </section>}

      {data.coverage.attempt_audit_complete!==true&&<div className="text-xs text-slate-400 leading-relaxed"><b className="text-slate-200">{finite(data.counts.recorded_attempts)?'Run audit is partial.':'Run attempts not yet recorded.'}</b> {mode==='fno'?'Verified observations below have actual timestamps; an earlier scheduler trigger time is not stored.':'Daily evaluation records and scheduler attempts are separate.'} {data.coverage.latest_state_without_attempt_audit===true?'Latest saved strategy results are shown separately.':''}<details className="mt-1"><summary className="cursor-pointer text-[11px] font-medium text-slate-300">About activity evidence</summary><p className="mt-1 break-words">{data.coverage.reason||'Missing audit history is not a recorded zero.'}</p></details></div>}
      <OpportunityPipeline mode={mode} data={data} stale={stale}/>
      <div aria-label="Recorded signal lifecycle" className="space-y-2">
        <div className="grid grid-cols-4 gap-1.5">{lifecycle.filter(item=>['signals','rejected','entries','exits'].includes(item.key)).map(item=><CountCell key={item.key} label={item.label} value={data.counts[item.key]}/>)}</div>
        <div className="flex flex-wrap gap-x-3 gap-y-1 px-1 text-[11px] text-slate-400">{lifecycle.filter(item=>['pending','cancelled','expired_or_cutoff','unresolved'].includes(item.key)).map(item=><span key={item.key}>{item.label} <b className={item.key==='unresolved'&&finite(data.counts.unresolved)&&data.counts.unresolved>0?'text-amber-300':'text-slate-200'}>{formatCount(item.key==='expired_or_cutoff'&&data.counts[item.key]===undefined?data.counts.expired:data.counts[item.key])}</b></span>)}</div>
        <p className="text-[11px] text-slate-400">Eligible signals passed entry checks; blocked setups did not. Neither is a paper fill.</p>
      </div>
      {mode==='swing'&&finite(data.counts.open_entries_on_selected_day)&&<p className="text-xs text-slate-400">{formatCount(data.counts.open_entries_on_selected_day)} currently open holding(s) entered on selected date. Complete historical entry ledger is unavailable.</p>}
      <section aria-label="Activity timeline" data-testid="activity-timeline" className="rounded-lg border border-slate-800 bg-slate-950/25"><div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2"><div><h3 className="text-sm font-semibold text-slate-100">Activity timeline</h3><p className="text-[11px] text-slate-400">{dateLabel(selectedDay)} · actual recorded activity</p></div>{data.activity.length>preview.length&&<button type="button" aria-expanded={expandedTimeline} onClick={()=>setExpandedTimeline(v=>!v)} className="min-h-[44px] rounded-md border border-slate-700 px-3 text-xs font-semibold text-slate-200">{expandedTimeline?'Show recent':('See all '+data.activity.length+' records')}</button>}</div>
        <div className="px-3 pb-3 space-y-2 border-t border-slate-800 pt-2">
          {data.activity.length===0?<p className="text-xs text-slate-400">No saved timeline records for the selected date.</p>:timelineRows.map((row,index)=>{const target=eventChart(mode,row);const isFill=isStoredFill(mode,row); const unverifiedFill=row.kind==='EVENT'&&(row.event_type==='ENTRY'||row.event_type==='EXIT')&&!isFill;return <article key={`${row.event_id||row.kind+':'+row.at}:${index}`} className="min-w-0 rounded-lg border border-slate-800 p-2.5 space-y-1.5"><div className="flex flex-wrap gap-1.5 items-center justify-between"><Badge className={tone(row.status||row.event_type)}>{recordName(row,mode)}</Badge><span className="text-xs font-semibold text-slate-100 tabular-nums">{mode==='swing'&&row.kind==='EVENT'?(row.persisted_at?`Recorded ${stamp(row.persisted_at)}`:'Execution date only'):stamp(row.at)}</span></div>{mode==='swing'&&row.session_date&&<p className="text-[11px] text-slate-500">{row.event_type==='OPEN_HOLDING'?'Entry date':'Session'} {dateLabel(row.session_date)}{row.kind==='EVENT'?' · date-only execution':''}</p>}{row.kind==='ATTEMPT'&&row.started_at&&<p className="text-[11px] text-slate-500">Request started {stamp(row.started_at)}{row.completed_evaluation===true?' · recorded completion':''}</p>}{row.kind==='OBSERVATION'&&row.slot_start&&row.slot_end&&<p className="text-[11px] text-slate-500">Verified slot {stamp(row.slot_start)} – {stamp(row.slot_end)}</p>}{strategyName(row)&&<p className="text-xs font-semibold text-slate-200 break-words">{strategyName(row)}</p>}{(row.symbol||row.contract)&&<p className="flex items-center gap-2 text-xs text-slate-300 break-words">{mode==='swing'&&row.symbol&&<StockLogo symbol={row.symbol} market="IN" exchange="NSE" size={20}/>}<span className="min-w-0 break-words">{row.symbol||contractLabel(row.contract)}{finite(row.quantity)?` · ${row.quantity} units`:''}{finite(row.price)&&!unverifiedFill?` · ${isFill?'Simulated fill':row.event_type==='OPEN_HOLDING'?'Recorded entry':'Reference estimate'} ${money(row.price)}`:''}</span></p>}{row.event_type==='REJECTED'&&finite(row.total_risk)&&<p className="text-xs font-semibold text-slate-200">Estimated lot exposure {money(row.total_risk)} · not traded</p>}{isFill&&row.event_type==='EXIT'&&finite(row.net_pnl)&&<p className={`text-xs font-semibold ${pnlTone(row.net_pnl)}`}>Net paper P&amp;L {money(row.net_pnl)}</p>}{row.reason&&<p className="text-xs text-slate-400 break-words">{friendlyReason(row.reason)}</p>}{row.telegram_status&&<p className="text-[11px] text-slate-500">Telegram {clean(row.telegram_status)}</p>}{target&&<ChartButton label={`View ${recordName(row,mode)} chart for ${row.symbol||contractLabel(row.contract)||strategyName(row)||'recorded event'}`} onClick={()=>setChart(target)}/>}</article>;})}
          {data.coverage.activity_truncated===true&&<p className="text-xs text-amber-300">Bounded audit: only the returned recorded activity is displayed; additional records may exist.</p>}
          {data.job_telemetry&&<div className="text-xs text-slate-400 p-2 rounded-lg border border-slate-800">Scheduler telemetry: {data.job_telemetry.available===true?`${formatCount(data.job_telemetry.recorded_jobs)} recorded jobs`:'Unavailable'}{data.job_telemetry.latest_job_at&&` · ${stamp(data.job_telemetry.latest_job_at)}`}{data.job_telemetry.reason&&<p className="mt-1">{data.job_telemetry.reason}</p>}</div>}
        </div>
      </section>
      {finite(data.counts.no_signal_latest)&&<p className="text-xs text-slate-400">Latest observed evaluation: <b className="text-slate-200">{formatCount(data.counts.no_signal_latest)} no-signal result(s)</b>. Not a count of all daily no-signal checks.</p>}
      {!data.activity.length&&<p className="rounded-lg border border-dashed border-slate-700 p-3 text-xs text-slate-400">No recorded activity for {dateLabel(data.session_date)}. This does not establish a no-signal outcome or that the scheduler ran.</p>}
      {data.strategies.length>0&&(mode==='swing'?<details className="rounded-lg border border-slate-800 bg-slate-950/25 p-2.5"><summary className="cursor-pointer min-h-[44px] flex items-center text-xs font-semibold text-slate-300">Selected-date strategy audit ({data.strategies.length})</summary><p className="text-[11px] text-slate-400 mb-2">Recorded daily statuses for all returned active studies. Expand a rule for evidence; this list is not a rank.</p><div className="space-y-1.5">{data.strategies.map(s=><StrategyRow outcome={strategyOutcome(s)} key={`${s.study_id||''}:${s.strategy_id}`} strategy={s} mode={mode} onChart={setChart} studyName={(data.studies?.length||0)>1?data.studies?.find(study=>study.study_id===s.study_id)?.name:undefined}/>)}</div></details>:<div className="space-y-1.5"><h3 className="text-xs font-semibold text-slate-300">Strategy status <span className="text-slate-500 font-normal">· tap for details</span></h3>{data.strategies.map(s=><StrategyRow outcome={strategyOutcome(s)} key={`${s.study_id||''}:${s.strategy_id}`} strategy={s} mode={mode} onChart={setChart} studyName={(data.studies?.length||0)>1?data.studies?.find(study=>study.study_id===s.study_id)?.name:undefined}/>)}</div>)}
      <p className="text-[10px] leading-relaxed text-slate-500">— means unavailable or not recorded; zero is shown only when the server reports it. Paper fills and archived observations are distinct; expiry/cutoff can overlap cancelled signals. No broker orders.</p>
    </>}
    {chart&&<ChartModal isOpen={true} onClose={()=>setChart(null)} symbol={chart.symbol} market="IN" tradeContext={chart.context}/>}
  </section>;
}
