import {useEffect,useRef,useState} from 'react';
import {Link,useSearchParams} from 'react-router-dom';
import {Activity,AlertCircle,BarChart3,CalendarDays,Check,ChevronDown,Database,FlaskConical,Layers3,Loader2,Play,RefreshCw,ShieldCheck,Target,Trophy} from 'lucide-react';
import {API_BASE,fetchJson} from '../api/client';

type Strategy={id:string;name:string;enabled:boolean;min_history_bars?:number};
type Coverage={universe_symbols?:number;qualified_symbols?:number;source_scope?:string;source_data_through_date?:string;evaluation_start?:string;evaluation_end?:string;evaluation_sessions?:number;warmup_sessions?:number;coverage_validation?:string;data_fingerprint?:string|null;warmup_start?:string;incomplete_or_excluded_histories?:number;unknown_current_qualification?:number;source_coverage_state?:string;history_role?:string};
type Settings={capital?:number;risk_pct?:number;max_positions?:number;holding_days?:number;years?:number;base_slippage_pct?:number;stress_slippage_pct?:number;stress_fee_multiple?:number};
type Metrics={closed_trades:number|null;win_pct:number|null;net_pnl:number|null;profit_factor:number|null;max_drawdown_pct:number|null;total_costs:number|null;natural_net_pnl?:number|null;natural_profit_factor?:number|null;terminal_marks?:number|null;mean_natural_r?:number|null};
type Row=Metrics&{strategy_id:string;name:string;status:string;stress:Metrics|null;qualification:string;reasons:string[];rank:number|null};
type Availability={available:boolean;status:string;reason?:string;coverage?:Coverage;settings?:Settings;strategy_ids:string[];paper_only:boolean};
type Report={comparison_id:string;status:string;progress_pct:number;coverage?:Coverage;settings?:Settings;rows:Row[];top_three_eligible_ids:string[];paper_only:boolean;independent_validation:boolean;warning?:string;error?:string};
const moneyFormat=new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR',maximumFractionDigits:2});
const isNum=(v:unknown):v is number=>typeof v==='number'&&Number.isFinite(v);
const money=(v:unknown)=>isNum(v)?moneyFormat.format(v):'—';
const count=(v:unknown)=>isNum(v)?v.toLocaleString('en-IN'):'—';
const decimal=(v:unknown)=>isNum(v)?v.toFixed(2):'—';
const pct=(v:unknown)=>isNum(v)?v.toFixed(1)+'%':'—';
const signedTone=(v:unknown)=>!isNum(v)||v===0?'text-slate-200':v>0?'text-emerald-300':'text-rose-300';
const errorMessage=(e:unknown)=>e instanceof Error?e.message:'Unable to load comparison.';
const active=(s:string|undefined)=>s==='PENDING'||s==='RUNNING';
const rankedRow=(row:Row)=>row.status==='COMPLETE'&&isNum(row.rank)&&Number.isInteger(row.rank)&&row.rank>0;
const eligibleRow=(row:Row)=>rankedRow(row)&&row.qualification==='ELIGIBLE_HISTORICAL_SCREEN';
const statuses=['PENDING','RUNNING','COMPLETE','FAILED'];
const btn='inline-flex min-h-[40px] items-center justify-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs font-medium text-slate-200 hover:border-slate-500 focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-400 disabled:opacity-40 disabled:cursor-not-allowed';
const SHORTLIST_KEY='algo_swing_compare_shortlist_v1';

function validateAvailability(value:unknown):Availability{
  if(!value||typeof value!=='object'||Array.isArray(value))throw new Error('Comparison availability is not verified.');
  const a=value as Availability;
  if(typeof a.available!=='boolean'||!Array.isArray(a.strategy_ids)||a.paper_only!==true)throw new Error('Comparison availability is not verified.');
  if(a.available&&(!a.coverage||!a.settings||a.strategy_ids.some(id=>typeof id!=='string')||a.strategy_ids.length>10))throw new Error('Incomplete comparison coverage or settings.');
  return a;
}
function validateReport(value:unknown,id:string):Report{
  if(!value||typeof value!=='object'||Array.isArray(value))throw new Error('Invalid comparison response.');
  const r=value as Report;
  if(r.comparison_id!==id||!statuses.includes(r.status)||r.paper_only!==true||r.independent_validation!==false||!Array.isArray(r.rows)||!Array.isArray(r.top_three_eligible_ids))throw new Error('Comparison response could not be verified.');
  if(r.rows.some(row=>!row||typeof row.strategy_id!=='string'||!statuses.includes(row.status)||!Array.isArray(row.reasons))||new Set(r.rows.map(row=>row.strategy_id)).size!==r.rows.length)throw new Error('Comparison rows could not be verified.');
  return r;
}
function readShortlist(id:string,eligible:Set<string>){
  try{const raw=JSON.parse(localStorage.getItem(SHORTLIST_KEY)??'null');if(raw?.comparison_id===id&&Array.isArray(raw.ids))return new Set<string>(raw.ids.filter((x:unknown)=>typeof x==='string'&&eligible.has(x)));}catch{}return new Set<string>();
}
function Metric({label,value,tone='text-white'}:{label:string;value:string;tone?:string}){
  return <div className="min-w-0"><div className="text-[11px] uppercase tracking-wide text-slate-400">{label}</div><div className={'mt-1 font-mono text-sm font-semibold tabular-nums break-words '+tone}>{value}</div></div>;
}
function WinRate({value}:{value:unknown}){
  const valid=isNum(value)&&value>=0&&value<=100;
  return <div className="min-w-0"><div className="text-[11px] uppercase tracking-wide text-slate-400">Win rate</div><div className="flex items-center gap-2 mt-1"><strong className="font-mono text-sm text-white tabular-nums">{valid?pct(value):'—'}</strong>{valid&&<div aria-hidden="true" className="h-1.5 rounded-full bg-slate-800 flex-1 min-w-[22px]"><div className="h-1.5 rounded-full bg-teal-400" style={{width:value+'%'}}/></div>}</div></div>;
}
function MetricGrid({metrics}:{metrics:Metrics}){
  return <div className="grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-5 gap-x-4 gap-y-3 min-w-0">
    <WinRate value={metrics.win_pct}/><Metric label="Closed trades" value={count(metrics.closed_trades)}/><Metric label="Net P&L incl. marks" value={money(metrics.net_pnl)} tone={signedTone(metrics.net_pnl)}/><Metric label="PF incl. marks" value={decimal(metrics.profit_factor)}/><Metric label="Max drawdown" value={pct(metrics.max_drawdown_pct)}/></div>;
}
function reasonLabel(reason:string){
  if(reason==='INCOMPLETE_COMPARISON_BATCH')return 'Batch incomplete; no historical eligibility or rank.';
  if(reason==='RESEARCH_BATCH_EVIDENCE_ERROR')return 'Verified evidence validation failed.';
  const [lane,key,outcome]=reason.split(':');
  if(!key||!outcome)return reason;
  const labels:Record<string,string>={after_cost_portfolio_pnl:'Net portfolio result after costs',natural_exit_sample:'Naturally closed trade sample',daily_mtm_drawdown_pct:'Daily mark-to-market drawdown',after_cost_natural_profit_factor:'Closed-trade profit factor after costs',WEAK_sample:'Weak-regime sample'};
  return (lane==='base'?'Base':lane==='stress'?'Higher-cost stress':lane)+' · '+(labels[key]||key.replace(/_/g,' '))+' — '+(outcome==='FAIL'?'failed':outcome==='MISSING'?'missing':outcome);
}
function Evidence({row}:{row:Row}){
  return <details className="group rounded-lg border border-slate-800 bg-slate-950/50 p-3 text-xs text-slate-300">
    <summary className="cursor-pointer list-none flex items-center justify-between gap-2 font-medium text-slate-300"><span>Evidence &amp; cost stress</span><ChevronDown size={15} className="group-open:rotate-180 text-slate-400"/></summary>
    <div className="mt-3 space-y-3">
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3"><Metric label="Closed-only net" value={money(row.natural_net_pnl)} tone={signedTone(row.natural_net_pnl)}/><Metric label="Closed-only PF" value={decimal(row.natural_profit_factor)}/><Metric label="Terminal marks" value={count(row.terminal_marks)}/><Metric label="Closed mean R" value={decimal(row.mean_natural_r)}/></div><p>Base transaction costs: <strong className="font-mono text-white">{money(row.total_costs)}</strong></p>
      {row.stress?<><p className="font-semibold text-slate-200">Higher-cost stress test</p><MetricGrid metrics={row.stress}/><div className="grid grid-cols-2 sm:grid-cols-4 gap-3"><Metric label="Stress closed net" value={money(row.stress.natural_net_pnl)} tone={signedTone(row.stress.natural_net_pnl)}/><Metric label="Stress closed PF" value={decimal(row.stress.natural_profit_factor)}/><Metric label="Terminal marks" value={count(row.stress.terminal_marks)}/><Metric label="Closed mean R" value={decimal(row.stress.mean_natural_r)}/></div><p>Stress transaction costs: <strong className="font-mono text-white">{money(row.stress.total_costs)}</strong></p></>:<p>Stress metrics unavailable.</p>}
      {row.reasons.length>0&&<ul className="space-y-1 pl-4 list-disc break-words">{row.reasons.map((reason,i)=><li key={i} title={reason}>{reasonLabel(reason)}</li>)}</ul>}
      <p className="text-slate-500">Historical screen only; independent forward validation is not established.</p>
    </div>
  </details>;
}

export function SwingBatchComparison(){
  const [params,setParams]=useSearchParams();
  const comparisonId=params.get('comparison');
  const [availability,setAvailability]=useState<Availability|null>(null),[strategies,setStrategies]=useState<Strategy[]>([]);
  const [loading,setLoading]=useState(true),[availabilityError,setAvailabilityError]=useState(''),[refresh,setRefresh]=useState(0);
  const [selected,setSelected]=useState<Set<string>>(new Set());
  const [report,setReport]=useState<Report|null>(null),[submitting,setSubmitting]=useState(false);
  const [startError,setStartError]=useState(''),[statusError,setStatusError]=useState(''),[retry,setRetry]=useState(0);
  const [shortlist,setShortlist]=useState<Set<string>>(new Set()),[saved,setSaved]=useState(false),[shortlistError,setShortlistError]=useState('');
  const resultsRef=useRef<HTMLElement>(null);
  const mounted=useRef(true),submitGuard=useRef(false),submitAbort=useRef<AbortController|null>(null),initialSelection=useRef(false);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;submitAbort.current?.abort();};},[]);
  useEffect(()=>{
    const controller=new AbortController();setLoading(true);setAvailabilityError('');
    Promise.all([
      fetchJson<unknown>(API_BASE+'/lab/compare/availability',{signal:controller.signal}).then(validateAvailability),
      fetchJson<unknown>(API_BASE+'/lab/strategies',{signal:controller.signal}).then(value=>Array.isArray(value)?value.filter((s):s is Strategy=>!!s&&typeof s.id==='string'&&typeof s.name==='string'):[]).catch(()=>[])
    ]).then(([a,registry])=>{
      if(controller.signal.aborted)return;setAvailability(a);setStrategies(registry);
      const ids=a.available?[...new Set(a.strategy_ids)]:[];
      if(a.available&&!initialSelection.current){initialSelection.current=true;setSelected(new Set(ids.slice(0,5)));}else setSelected(prev=>new Set([...prev].filter(id=>ids.includes(id))));
    }).catch(e=>{if(!controller.signal.aborted){setAvailability(null);setAvailabilityError(errorMessage(e));}})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false);});
    return()=>controller.abort();
  },[refresh]);
  useEffect(()=>{
    if(!comparisonId||!availability?.available)return;
    const controller=new AbortController();let timer:ReturnType<typeof setTimeout>|undefined;
    setStatusError('');setReport(previous=>previous?.comparison_id===comparisonId?previous:null);
    const poll=async()=>{
      try{
        const r=validateReport(await fetchJson<unknown>(API_BASE+'/lab/compare/'+encodeURIComponent(comparisonId),{signal:controller.signal}),comparisonId);
        if(controller.signal.aborted)return;
        setReport(r);setStatusError('');if(r.rows.length)setSelected(new Set(r.rows.map(row=>row.strategy_id)));
        if(active(r.status))timer=setTimeout(poll,1500);
        else if(r.status==='COMPLETE'){
          const ids=new Set(r.rows.filter(eligibleRow).map(row=>row.strategy_id));
          const stored=readShortlist(r.comparison_id,ids);setShortlist(stored);setSaved(stored.size>0);
        }
      }catch(e){if(!controller.signal.aborted)setStatusError(errorMessage(e));}
    };void poll();
    return()=>{controller.abort();if(timer)clearTimeout(timer);};
  },[comparisonId,availability?.available,retry]);
  const current=report?.comparison_id===comparisonId?report:null;
  const waiting=!!comparisonId&&!current&&!statusError&&availability?.available===true;
  const busy=submitting||waiting||active(current?.status)||!!(comparisonId&&statusError&&!current);
  const eligibleIds=availability?.available?[...new Set(availability.strategy_ids)]:[];
  const byId=new Map(strategies.map(s=>[s.id,s]));
  const coverage=current?.coverage??availability?.coverage,settings=current?.settings??availability?.settings;
  const complete=current?.status==='COMPLETE'&&!statusError;
  const qualified=current?.rows.filter(eligibleRow)??[];
  const top=complete?[...new Set(current!.top_three_eligible_ids||[])].slice(0,3).map(id=>qualified.find(r=>r.strategy_id===id)).filter((r):r is Row=>!!r):[];
  const rows=[...(current?.rows??[])].sort((a,b)=>(complete&&rankedRow(a)?a.rank!:Infinity)-(complete&&rankedRow(b)?b.rank!:Infinity)||a.strategy_id.localeCompare(b.strategy_id));
  const historicalTop=complete?rows.filter(rankedRow).slice(0,3):[];
  const toggle=(id:string)=>setSelected(prev=>{const next=new Set(prev);if(next.has(id))next.delete(id);else if(next.size<10)next.add(id);return next;});
  async function start(){
    if(!availability?.available||submitGuard.current||busy||!selected.size||selected.size>10)return;
    submitGuard.current=true;setSubmitting(true);setStartError('');setStatusError('');
    const controller=new AbortController();submitAbort.current=controller;
    try{
      const ids=eligibleIds.filter(id=>selected.has(id));
      if(!ids.length)throw new Error('Select at least one available strategy.');
      const result=await fetchJson<{comparison_id:string;status:string}>(API_BASE+'/lab/compare',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({strategy_ids:ids}),signal:controller.signal});
      if(!result||typeof result.comparison_id!=='string'||!result.comparison_id||!active(result.status))throw new Error('The server did not confirm a comparison ID.');
      if(!mounted.current||controller.signal.aborted)return;
      setReport(null);setShortlist(new Set());setSaved(false);setShortlistError('');
      setParams(old=>{const next=new URLSearchParams(old);next.set('comparison',result.comparison_id);return next;},{replace:true});
    }catch(e){if(mounted.current&&!controller.signal.aborted)setStartError(errorMessage(e));}
    finally{submitGuard.current=false;if(mounted.current)setSubmitting(false);}
  }
  const changeShortlist=(id:string)=>{setSaved(false);setShortlistError('');setShortlist(prev=>{const next=new Set(prev);if(next.has(id))next.delete(id);else next.add(id);return next;});};
  const saveShortlist=()=>{if(!complete||!current)return;setShortlistError('');try{localStorage.setItem(SHORTLIST_KEY,JSON.stringify({comparison_id:current.comparison_id,ids:qualified.map(r=>r.strategy_id).filter(id=>shortlist.has(id))}));setSaved(true);}catch{setSaved(false);setShortlistError('Device storage unavailable; shortlist has not been saved.');}};
  return <section aria-label="Three-year Swing comparison" className="min-w-0 space-y-4">
    <header className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0"><div className="flex items-center gap-2 mb-1"><span className="rounded-lg p-2 bg-teal-950/70 text-teal-300"><BarChart3 size={21}/></span><h1 className="text-xl sm:text-2xl font-semibold text-white">Swing backtest comparison</h1></div><p className="text-xs sm:text-sm text-slate-400">One 3-year dataset. Identical settings. Rank historical evidence before choosing a paper shortlist.</p></div>
      <Link to="/strategy-lab" className={btn}><FlaskConical size={15}/>Strategy Master</Link>
    </header>
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3 sm:p-4">
      <div className="flex flex-wrap justify-between gap-2 items-center mb-3"><div className="flex items-center gap-2"><Database size={17} className="text-teal-300"/><h2 className="font-semibold text-white text-sm">Verified dataset</h2><span className={'rounded-full px-2 py-0.5 text-[11px] '+(availability?.available?'bg-emerald-950 text-emerald-300':'bg-slate-800 text-slate-300')}>{loading?'Checking':availability?.available?'Available':'Unavailable'}</span></div><button type="button" className={btn} disabled={loading||busy} onClick={()=>setRefresh(n=>n+1)}><RefreshCw size={14}/>Refresh coverage</button></div>
      {loading?<p role="status" className="text-sm text-slate-400">Checking local historical coverage…</p>:availabilityError?<p role="alert" className="text-sm text-amber-300 break-words">{availabilityError} Comparison is unavailable.</p>:!availability?.available?<p role="status" className="text-sm text-amber-300 break-words">{availability?.reason||'The verified local dataset is unavailable. No run can be started.'}</p>:<div className="grid grid-cols-2 sm:grid-cols-4 gap-3"><Metric label="Evaluation period" value={coverage?.evaluation_start&&coverage?.evaluation_end?coverage.evaluation_start+' → '+coverage.evaluation_end:'—'}/><Metric label="Qualified history" value={isNum(coverage?.qualified_symbols)?count(coverage?.qualified_symbols)+' symbols':'—'}/><Metric label="Trading sessions" value={count(coverage?.evaluation_sessions)}/><Metric label="Data through" value={coverage?.source_data_through_date||'—'}/></div>}
      {coverage&&<p className="mt-3 text-[11px] text-slate-400 break-words">{coverage.source_scope||'Source scope unavailable'}{isNum(coverage.universe_symbols)?' · '+count(coverage.universe_symbols)+' universe symbols':''}{isNum(coverage.warmup_sessions)?' · '+count(coverage.warmup_sessions)+' warm-up sessions':''}</p>}
      {coverage?.coverage_validation&&<div className="mt-2 flex flex-wrap gap-2 text-[11px] text-slate-400"><span className="rounded-md bg-slate-950 px-2 py-1 border border-slate-800">{coverage.coverage_validation==="FULL_READ_ONLY_HASH_AND_CALENDAR"?"Full read-only hash + calendar validated":"Metadata preflight; full validation on run"}</span>{isNum(coverage.incomplete_or_excluded_histories)&&<span className="py-1">{count(coverage.incomplete_or_excluded_histories)} excluded/incomplete</span>}{isNum(coverage.unknown_current_qualification)&&<span className="py-1">{count(coverage.unknown_current_qualification)} unknown qualification</span>}{coverage.data_fingerprint&&<span title={coverage.data_fingerprint} className="py-1 font-mono">Data ID {coverage.data_fingerprint.slice(0,12)}</span>}</div>}
      {settings&&<div className="mt-3 flex flex-wrap gap-1.5 text-[11px] text-slate-300">{[money(settings.capital)+' per strategy',pct(settings.risk_pct)+' risk',count(settings.max_positions)+' positions',count(settings.holding_days)+'-day hold',pct(settings.base_slippage_pct)+' base slippage',pct(settings.stress_slippage_pct)+' stress slippage',decimal(settings.stress_fee_multiple)+'× stress fees'].map(s=><span key={s} className="rounded-md bg-slate-950 px-2 py-1 border border-slate-800">{s}</span>)}</div>}
    </div>
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3 sm:p-4 space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-2"><div><h2 className="text-sm font-semibold text-white flex items-center gap-2"><Layers3 size={17} className="text-teal-300"/>Select strategies</h2><p className="text-xs text-slate-400 mt-1">{selected.size} of {eligibleIds.length} selected · independent virtual capital for each</p></div><div className="flex flex-wrap gap-1.5"><button type="button" className={btn} disabled={busy||eligibleIds.length<5} onClick={()=>setSelected(new Set(eligibleIds.slice(0,5)))}>Select 5</button><button type="button" className={btn} disabled={busy||!eligibleIds.length} onClick={()=>setSelected(new Set(eligibleIds.slice(0,10)))}>Select all ({eligibleIds.length})</button><button type="button" className={btn} disabled={busy||!selected.size} onClick={()=>setSelected(new Set())}>Clear</button></div></div>
      <div className="grid grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-2">{eligibleIds.map(id=><label key={id} className={'flex min-w-0 items-center gap-2 rounded-lg p-2.5 border cursor-pointer '+(selected.has(id)?'border-teal-700 bg-teal-950/30':'border-slate-800 bg-slate-950/40')+(busy?' opacity-65 cursor-not-allowed':'')}><input type="checkbox" className="accent-teal-500 h-4 w-4 shrink-0" checked={selected.has(id)} disabled={busy} onChange={()=>toggle(id)}/><span className="min-w-0"><span className="block text-xs text-teal-300 font-mono">{id}</span><span className="block text-sm text-slate-100 break-words">{byId.get(id)?.name||id}</span></span></label>)}</div>
      {startError&&<p role="alert" className="text-sm text-rose-300 break-words">{startError}</p>}
      <div className="flex flex-wrap justify-between items-center gap-2"><span className="text-xs text-slate-400 flex items-center gap-1"><ShieldCheck size={15} className="text-teal-300"/>Research only · no paper activation or broker orders</span><div className="flex flex-wrap gap-2">{comparisonId&&<button type="button" className={btn} onClick={()=>resultsRef.current?.scrollIntoView({block:"start",behavior:"smooth"})}>View results</button>}<button type="button" onClick={()=>void start()} disabled={!availability?.available||loading||busy||!selected.size} className="inline-flex items-center gap-2 rounded-lg bg-teal-600 px-4 py-3 text-sm font-semibold text-white disabled:opacity-40 disabled:cursor-not-allowed focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-300">{busy?<Loader2 size={17} className="animate-spin"/>:<Play size={17}/>}Run comparison ({selected.size})</button></div></div>
    </div>
    {(comparisonId||submitting)&&<section ref={resultsRef} aria-label="Comparison results" className="space-y-3 scroll-mt-4">
      <div className="flex flex-wrap justify-between items-center gap-2"><h2 className="font-semibold text-white flex items-center gap-2"><Activity size={18} className="text-teal-300"/>Batch results</h2>{current&&<span className="text-xs text-slate-400 break-all">Comparison {current.comparison_id}</span>}</div>
      {submitting||waiting?<p role="status" className="text-sm text-slate-300 flex items-center gap-2"><Loader2 size={16} className="animate-spin"/>Waiting for verified batch status…</p>:null}
      {statusError&&<div role="alert" className="p-3 rounded-lg border border-amber-800 bg-amber-950/30 text-sm text-amber-200 break-words">Status unavailable. {current?'Last verified results below may be stale. ':''}{statusError}<button type="button" className={btn+' mt-2 ml-2'} onClick={()=>setRetry(n=>n+1)}>Retry status</button>{!current&&<button type="button" className={btn+' mt-2 ml-2'} onClick={()=>{setStatusError('');setParams(old=>{const next=new URLSearchParams(old);next.delete('comparison');return next;},{replace:true});}}>Return to selection</button>}</div>}
      {current&&<div className="rounded-lg p-3 border border-slate-800 bg-slate-900/60"><div className="flex flex-wrap justify-between items-center gap-2 text-xs text-slate-400"><span role="status" className="font-semibold text-slate-100">{current.status==='COMPLETE'?'Comparison complete':current.status==='FAILED'?'Comparison failed':'Comparison '+current.status.toLowerCase()}</span><span>{current.rows.filter(r=>r.status==='COMPLETE').length} / {current.rows.length} strategies complete{isNum(current.progress_pct)?' · '+count(current.progress_pct)+'%':''}</span></div>{isNum(current.progress_pct)&&<div role="progressbar" aria-label="Batch progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.max(0,Math.min(100,current.progress_pct))} className="mt-2 h-1.5 bg-slate-800 rounded-full overflow-hidden"><div className="h-full bg-teal-400 rounded-full" style={{width:Math.max(0,Math.min(100,current.progress_pct))+'%'}}/></div>}{current.error&&<p role="alert" className="text-sm text-rose-300 mt-2 break-words">{current.error}</p>}</div>}
      {complete&&<section aria-label="Top three historical win ranks" className="rounded-xl border border-slate-800 bg-slate-900/60 p-3 sm:p-4"><div className="flex flex-wrap items-center gap-2 text-white font-semibold mb-3"><Trophy size={19} className="text-amber-300"/>Top 3 historical win ranks <span className="text-xs font-normal text-slate-400">Descriptive only · not eligibility</span></div>{historicalTop.length?<div className="grid grid-cols-1 sm:grid-cols-3 gap-2">{historicalTop.map(row=><article key={row.strategy_id} className="rounded-lg bg-slate-950/70 border border-slate-800 p-3 min-w-0"><div className="flex flex-wrap justify-between gap-1"><span className="text-xs font-bold text-amber-300">#{row.rank} · {row.strategy_id}</span><span className={'text-[11px] rounded px-1.5 py-0.5 '+(eligibleRow(row)?'bg-teal-950 text-teal-300':'bg-rose-950/60 text-rose-300')}>{eligibleRow(row)?'Paper review eligible':'Blocked'}</span></div><h3 className="text-sm text-white font-semibold mt-1 break-words">{row.name}</h3><div className="grid grid-cols-2 gap-2 mt-3"><Metric label="Win rate" value={pct(row.win_pct)}/><Metric label="Closed-only net" value={money(row.natural_net_pnl)} tone={signedTone(row.natural_net_pnl)}/></div></article>)}</div>:<p className="text-sm text-slate-400">No comparable closed-trade win rate available.</p>}</section>}
      {complete&&<section aria-label="Top three eligible strategies" className="rounded-xl border border-teal-900 bg-teal-950/20 p-3 sm:p-4"><div className="flex flex-wrap items-center gap-2 text-white font-semibold mb-2"><ShieldCheck size={19} className="text-teal-300"/>Top 3 eligible for paper review <span className="text-xs font-normal text-slate-400">Base + higher-cost gates</span></div>{top.length?<div className="grid grid-cols-1 sm:grid-cols-3 gap-2">{top.map(row=><article key={row.strategy_id} className="rounded-lg bg-slate-950/70 border border-teal-900/70 px-3 py-2 min-w-0"><span className="text-[11px] font-mono text-teal-300">Win rank #{row.rank} · {row.strategy_id}</span><h3 className="text-sm text-white font-semibold break-words">{row.name}</h3></article>)}</div>:<p className="text-sm text-amber-300">No strategy passed both the base and higher-cost historical gates. No shortlist recommendation.</p>}</section>}
      {rows.length>0&&<div className="space-y-2" aria-label="Per-strategy comparison metrics">{rows.map(row=><article key={row.strategy_id} data-testid={'comparison-row-'+row.strategy_id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-3 space-y-2 min-w-0"><div className="grid gap-3 xl:grid-cols-[minmax(150px,1.15fr)_minmax(0,3fr)] items-center"><div className="flex flex-wrap justify-between xl:justify-start items-center gap-2"><div className="min-w-0 flex items-center gap-2"><span className={'shrink-0 rounded-md p-2 text-xs font-mono '+(complete&&rankedRow(row)?'bg-amber-950/50 text-amber-300':'bg-slate-800 text-slate-300')}>{complete&&rankedRow(row)?'#'+row.rank:row.strategy_id}</span><div className="min-w-0"><h3 className="font-medium text-sm text-white break-words">{row.name||byId.get(row.strategy_id)?.name||row.strategy_id}</h3><p className="text-[11px] text-slate-400">{row.status}</p></div></div><span className={'rounded-full px-2 py-1 text-[11px] '+(complete&&eligibleRow(row)?'bg-teal-950 text-teal-300':row.qualification==='BLOCKED'?'bg-rose-950/60 text-rose-300':'bg-slate-800 text-slate-300')}>{complete&&row.qualification==='ELIGIBLE_HISTORICAL_SCREEN'?'Historical gate passed':row.qualification==='BLOCKED'?'Blocked':'Awaiting verified eligibility'}</span></div>
      {row.status==='COMPLETE'?<MetricGrid metrics={row}/>:<p className="text-xs text-slate-400">{row.status==='FAILED'?'Run failed; no result metrics.':'Result metrics pending.'}{row.reasons.length?' '+row.reasons.map(reasonLabel).join(' '):''}</p>}</div>
      {row.status==='COMPLETE'&&<div className="flex flex-wrap gap-2 items-start"><div className="flex-1 min-w-[180px]"><Evidence row={row}/></div>{complete&&qualified.some(r=>r.strategy_id===row.strategy_id)&&<label className="min-h-[40px] inline-flex items-center gap-2 text-xs text-teal-200"><input type="checkbox" className="accent-teal-500 w-4 h-4" checked={shortlist.has(row.strategy_id)} onChange={()=>changeShortlist(row.strategy_id)}/>Shortlist for paper review</label>}</div>}
      </article>)}</div>}
      {complete&&qualified.length>0&&<div className="flex flex-wrap justify-between gap-3 items-center rounded-xl p-3 border border-slate-800 bg-slate-900/60"><div><p className="text-sm font-semibold text-white"><Target size={16} className="inline mr-1 text-teal-300"/>Paper shortlist · {shortlist.size} selected</p><p className="text-xs text-slate-400 mt-1">Save a private device-only research note. It does not create or alter a paper study.</p>{shortlistError&&<p role="alert" className="text-xs text-rose-300 mt-1">{shortlistError}</p>}{saved&&<p role="status" className="text-xs text-teal-300 mt-1"><Check size={14} className="inline"/> Shortlist saved on this device.</p>}</div><button type="button" className={btn} onClick={saveShortlist}>Save shortlist locally</button></div>}
      {current?.warning&&<p className="text-xs text-amber-200 break-words flex items-start gap-2"><AlertCircle size={15} className="shrink-0"/>{current.warning}</p>}
    </section>}
    <p className="text-[11px] text-slate-400 flex items-start gap-1.5"><ShieldCheck size={14} className="shrink-0"/>Win rate and closed trades exclude terminal marks; total net P&L and PF include terminal marks. Retrospective evidence is not an independent validation or a real-money recommendation. Current-universe history may have survivorship bias.</p>
  </section>;
}
