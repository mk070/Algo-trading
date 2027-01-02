import { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import type { FnoResearchDraft } from '../components/FnoResearchDraftEditor';
import { Activity, AlertCircle, Play } from 'lucide-react';
import { API_BASE, fetchJson } from '../api/client';
import { ownerSessionIdentity } from '../api/ownerBrowserSession';

type Sample = { status: string; instrument_key?: string; expiry?: string; strike?: number; lot_size?: number; entry_at?: string; exit_at?: string; entry_price?: number; exit_price?: number; fees?: number; net_pnl?: number };
type Event = { session: string; trigger_at: string; direction: string; underlying_close: number; points_after_30m: number; sampled_option: Sample };
type Strategy = { strategy_id: string; name: string; kind: string; revision?: number; enabled?: boolean; baseline_id?: string; baseline_revision?: number; baseline_parameters?: Record<string,number>; draft_fingerprint?: string; parameters?: Record<string,number>; trigger_count: number; directional_hits: number; directional_hit_rate: number|null; closed_sample_count: number; unresolved_sample_count: number; closed_sample_net_pnl: number|null; closed_sample_expectancy?: number|null; closed_sample_two_tick_stress_net?: number|null; mean_signed_points?: number|null; directional_halves?: {count:number; mean_points:number|null}[]; execution_diagnostic?: string; trial_counts?: Record<string,number>; premium_risk_cap?: number; min_rejected_capital?: number|null; closed_sample_fees: number|null; closed_sample_win_rate: number|null; events: Event[] };
type Result = { saved_summary_only?: boolean; summary_persisted?: boolean; report_days?: number; completed_at?: string; status: string; reason: string; start_date: string; end_date: string; source: string; archive_samples: number|null; history_requests?:number; history_unavailable_from?:string|null; virtual_capital: number; fee_model_date: string; evaluated_sessions: string[]; missing_sessions: string[]; warmup_sessions: string[]; strategies: Strategy[] };
const money = (n?: number|null) => n == null ? '—' : new Intl.NumberFormat('en-IN', {style:'currency',currency:'INR',maximumFractionDigits:2}).format(n);
const percent = (n: number|null) => n == null ? '—' : n.toFixed(1)+'%';
const ist = (s?: string) => s ? new Date(s).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit'}) : '—';
const label = (s:string) => s.replace(/_/g,' ').toLowerCase();
// Within the mounted browser workspace only; never write credentials or quote data to disk.
let lastVerified: {auth:string|null; days:number; result:Result; completedAt:string}|null = null;
window.addEventListener('algo_auth_required',()=>{lastVerified=null});
function currentComparison(){const auth=ownerSessionIdentity(); if(lastVerified?.auth!==auth) lastVerified=null;return lastVerified;}
export function FnoBacktestPanel() {
  const location=useLocation();
  const navigate=useNavigate();
  const draft=(location.state as {fnoDraft?:FnoResearchDraft}|null)?.fnoDraft;
  const [days,setDays] = useState(()=>currentComparison()?.days??14);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [result,setResult] = useState<Result|null>(()=>currentComparison()?.result??null);
  const [completedAt,setCompletedAt]=useState(()=>currentComparison()?.completedAt??'');
  const [resultDays,setResultDays]=useState(()=>currentComparison()?.days??14);
  const [selected,setSelected] = useState<string|null>(null);
  const initiated=useRef(false);
  useEffect(()=>{
    if(currentComparison())return;
    const controller=new AbortController();const auth=ownerSessionIdentity();
    // A discarded StrictMode mount must not issue a duplicate private report read.
    const timer=setTimeout(()=>{
      if(initiated.current||controller.signal.aborted||auth!==ownerSessionIdentity())return;
      fetchJson<Result>(API_BASE+'/fno/backtest/report',{signal:controller.signal}).then(data=>{
        if(controller.signal.aborted||initiated.current||auth!==ownerSessionIdentity()||data.status!=='READY'||!data.saved_summary_only||!Array.isArray(data.strategies)||!Array.isArray(data.evaluated_sessions))return;
        const window=data.report_days??14;const at=data.completed_at??'';lastVerified={auth,days:window,result:data,completedAt:at};setResult(data);setDays(window);setResultDays(window);setCompletedAt(at);
      }).catch(()=>{/* Current comparison can still be run; no stale demo data. */});
    },0);
    return()=>{clearTimeout(timer);controller.abort();};
  },[]);
  const strategy = result?.strategies.find(s=>s.strategy_id===selected);
  const matchesDraft=!!draft&&!!result?.strategies.some(s=>s.kind==='RESEARCH_DRAFT'&&s.baseline_id===draft.strategy_id&&s.baseline_revision===draft.baseline_revision&&Object.entries(draft.parameters).every(([key,value])=>s.parameters?.[key]===value));
  const run=async()=>{
    initiated.current=true;setBusy(true); setSelected(null); setError('');
    try {
      const auth=ownerSessionIdentity();
      const data=await fetchJson<Result>(API_BASE+'/fno/backtest/report',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(draft?{strategy_id:draft.strategy_id,baseline_revision:draft.baseline_revision,parameters:draft.parameters,days}:{days})});
      if(auth!==ownerSessionIdentity())return;
      if(!Array.isArray(data.strategies)||!Array.isArray(data.evaluated_sessions)) throw new Error('Invalid comparison response.');
      if(data.status!=='READY'||!data.strategies.length){setError(data.reason||'Comparison data unavailable.');return;}
      const at=data.completed_at??new Date().toISOString();
      lastVerified={auth,days,result:data,completedAt:at};
      setResult(data);setResultDays(days);setCompletedAt(at);
    } catch(e){setError(e instanceof Error?e.message:'Comparison unavailable.');}
    finally{setBusy(false);}
  };
  return <section className="min-w-0 space-y-4">
    <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 max-w-3xl">
          <h1 className="text-lg font-semibold text-white flex items-center gap-2"><Activity className="h-5 w-5 text-emerald-400"/> F&amp;O strategy comparison</h1>
          <p className="mt-2 text-sm text-slate-400">Compare current rules and research candidates with real, completed NIFTY 15-minute candles. Same sessions, first qualifying signal per strategy each day, 30-minute forward outcome.</p>
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-xs text-slate-400">Calendar window<select value={days} disabled={busy} onChange={e=>{setDays(Number(e.target.value));setSelected(null);setError('');}} className="block mt-1 rounded-lg border border-slate-700 bg-slate-950 p-2 text-white"><option value={5}>5 days</option><option value={10}>10 days</option><option value={14}>14 days</option><option value={20}>20 days</option><option value={30}>30 days</option><option value={60}>60 days</option><option value={90}>90 days</option></select></label>
          <button onClick={()=>void run()} disabled={busy} className="flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50"><Play className="h-4 w-4"/>{busy?'Comparing…':draft?'Run draft comparison':'Run comparison'}</button>
        </div>
      </div>
      {draft&&<aside className="mt-4 rounded-lg border border-indigo-700/60 bg-indigo-950/30 p-3 space-y-2"><h2 className="text-sm font-semibold text-white">Compare {draft.name} draft</h2><p className="text-xs text-slate-300">Baseline revision {draft.baseline_revision}. Exact draft settings: {Object.entries(draft.parameters).map(([k,v])=>`${label(k)}: ${v}`).join(' · ')}. The baseline and draft share the same evaluated sessions.</p><div className="flex flex-wrap items-center gap-3"><Link className="text-sm text-indigo-300" to="/strategy-lab?market=fno">Back to strategy lab</Link><button type="button" className="min-h-[44px] text-sm text-slate-300" disabled={busy} onClick={()=>navigate(location.pathname+location.search,{replace:true,state:null})}>Clear draft</button></div></aside>}
      <p className="mt-3 text-xs text-slate-400">Research comparison saves only aggregate results in your private workspace. Does not start, stop, fund or modify paper accounts.</p>
    </div>
    <div className="flex gap-2 rounded-lg border border-amber-800/70 bg-amber-950/30 p-3 text-xs leading-relaxed text-amber-200"><AlertCircle className="h-4 w-4 shrink-0"/> Historical index movement is not option profit. Exact contemporaneous option quotes are needed for sampled execution estimates. No expired prices are invented. Fixed 30-minute sampled trials do not reproduce intraperiod stops, live fills or portfolio drawdown.</div>
    {error&&<p role="alert" className="rounded-lg border border-red-800 p-3 text-sm text-red-300">{error}</p>}
    {!result&&!busy&&!error&&<p className="rounded-xl border border-slate-800 p-6 text-center text-sm text-slate-400">Run a comparison to load historical evidence. No demo results.</p>}
    {busy&&<p role="status" className="text-sm text-slate-400">Checking verified sessions and quote evidence…</p>}
    {result&&<>
      {result.saved_summary_only&&<p className="rounded-lg border border-indigo-800 bg-indigo-950/30 p-3 text-xs text-indigo-200">Saved private comparison summary. Run again for individual trigger evidence; no raw quote events are retained in this report.</p>}
      {result.summary_persisted===false&&<p className="text-xs text-amber-300">Research results are available here, but the private aggregate report could not be saved.</p>}
      <p className="text-xs text-slate-400">Last verified comparison: {resultDays} calendar days · {completedAt?new Date(completedAt).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'}):'Unknown'} IST. {busy?'Refreshing; prior results retained.':error?'Refresh unavailable; prior results retained.':draft&&!matchesDraft?'Prior results do not include this draft. Run draft comparison.':days!==resultDays?'Select Run comparison to update the requested window.':'Historical research, not live trading results.'}</p>
      <div role="status" className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-2">
        <p className="text-sm font-medium text-white">{result.start_date} – {result.end_date} · {result.source}</p>
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 text-xs text-slate-400">{[['Evaluated sessions',result.evaluated_sessions.length],['Partial / missing',result.missing_sessions.length],['Warm-up only',result.warmup_sessions.length],['Archived quote samples',result.archive_samples??'Unavailable']].map(([name,value])=><div key={name} className="rounded-lg bg-slate-950/80 p-3">{name}<strong className="block mt-1 text-lg text-white">{value}</strong></div>)}</div>
        <p className="text-xs text-slate-400">Reference virtual capital: {money(result.virtual_capital)} per strategy. Fee assumptions verified {result.fee_model_date}. {result.reason}</p>
        {result.history_requests!=null&&<p className="text-xs text-slate-400">Historical requests: {result.history_requests} (bounded monthly chunks). {result.history_unavailable_from?`Provider unavailable from ${result.history_unavailable_from}; remaining history excluded.`:""}</p>}
        {result.missing_sessions.length>0&&<p className="text-xs text-amber-300 break-words">Excluded: {result.missing_sessions.join(', ')}</p>}
      </div>
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
        {result.strategies.map(s=><article key={s.strategy_id} className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
          <div><div className="text-xs font-medium text-emerald-400">{s.kind==='RESEARCH_DRAFT'?'Research draft · not activated':s.kind==='RESEARCH_ONLY'?'Research candidate':s.enabled?'Current rule':'Paused rule'}{s.revision? ' · rev '+s.revision:''}</div><h2 className="mt-1 text-sm font-semibold text-white break-words">{s.name}</h2>{s.parameters&&<p className="mt-1 text-xs text-slate-400 break-words">{Object.entries(s.parameters).map(([k,v])=>label(k)+': '+v).join(' · ')}</p>}</div>
          {s.kind==='RESEARCH_DRAFT'&&<div className="rounded-lg border border-indigo-700/60 bg-indigo-950/20 p-3 text-xs text-slate-300 space-y-1"><p className="font-medium text-indigo-200">Compared with {result.strategies.find(b=>b.strategy_id===s.baseline_id)?.name??s.baseline_id}</p><p>Baseline revision {s.baseline_revision}: {Object.entries(s.baseline_parameters??{}).map(([k,v])=>`${label(k)}: ${v}`).join(' · ')}</p><p>Draft version: {s.draft_fingerprint?.slice(0,12)}</p><p>Baseline directional hits: {result.strategies.find(b=>b.strategy_id===s.baseline_id)?.directional_hits??'—'} / {result.strategies.find(b=>b.strategy_id===s.baseline_id)?.trigger_count??'—'}. Draft: {s.directional_hits} / {s.trigger_count}.</p></div>}
          <div className="grid grid-cols-2 gap-2 text-xs text-slate-400">
            <div className="rounded-lg bg-slate-950 p-3">Directional triggers<strong className="block mt-1 text-base text-white">{s.trigger_count}</strong></div>
            <div className="rounded-lg bg-slate-950 p-3">Index direction hit rate<strong className="block mt-1 text-base text-white">{percent(s.directional_hit_rate)}</strong></div>
            <div className="rounded-lg bg-slate-950 p-3">Closed option samples<strong className="block mt-1 text-base text-white">{s.closed_sample_count}</strong></div>
            <div className="rounded-lg bg-slate-950 p-3">Closed sample net P&amp;L<strong className="block mt-1 text-base text-white">{money(s.closed_sample_net_pnl)}</strong></div>
            <div className="rounded-lg bg-slate-950 p-3">Mean net per closed sample<strong className="block mt-1 text-base text-white">{money(s.closed_sample_expectancy ?? null)}</strong></div>
            <div className="rounded-lg bg-slate-950 p-3">Net with 2 extra ticks per side<strong className="block mt-1 text-base text-white">{money(s.closed_sample_two_tick_stress_net ?? null)}</strong></div>
            <div className="rounded-lg bg-slate-950 p-3">Sampled option win rate<strong className="block mt-1 text-base text-white">{percent(s.closed_sample_win_rate)}</strong></div>
            <div className="rounded-lg bg-slate-950 p-3">Sampled charges<strong className="block mt-1 text-base text-white">{money(s.closed_sample_fees)}</strong></div>
          </div>
          {s.directional_halves && <div className="text-xs text-slate-300">
            <p>Mean signed index points per signal <strong>{s.mean_signed_points ?? 'N/A'}</strong></p>
            <div className="flex flex-wrap gap-x-4 text-slate-400">
              {s.directional_halves.map((half, i) => <span key={i}>{i ? 'Second' : 'First'} half {half.mean_points ?? 'N/A'} ({half.count} signals)</span>)}
            </div>
          </div>}
          {s.execution_diagnostic && <div className="space-y-1 text-xs text-slate-300">
            <p className="font-medium text-amber-200 capitalize">{label(s.execution_diagnostic)}</p>
            {s.min_rejected_capital != null && <p>Lowest rejected lot including costs {money(s.min_rejected_capital)} against a {money(s.premium_risk_cap)} cap.</p>}
            {Object.entries(s.trial_counts ?? {}).map(([reason,count]) =>
              <div key={reason} className="flex justify-between gap-2"><span className="capitalize">{label(reason)}</span><strong>{count}</strong></div>)}
          </div>}
          <p className="text-xs text-amber-300">{s.unresolved_sample_count} unresolved sampled exits. Option profitability not established; drawdown unavailable from this fixed-horizon sample.</p>
          {!result.saved_summary_only&&<button className="text-sm font-medium text-indigo-300 hover:text-white" aria-expanded={selected===s.strategy_id} onClick={()=>setSelected(selected===s.strategy_id?null:s.strategy_id)}>{selected===s.strategy_id?'Hide evidence':'View trigger and sampled trade evidence'}</button>}
        </article>)}
      </div>
      {strategy&&<article className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3"><h2 className="text-white text-sm font-semibold">{strategy.name} · historical evidence</h2>
        {strategy.events.length===0?<p className="text-xs text-slate-400">No qualifying first triggers in evaluated sessions.</p>:strategy.events.map(e=><div key={e.trigger_at} className="rounded-lg border border-slate-800 p-3 text-xs space-y-1"><div className="flex flex-wrap justify-between gap-2 text-white"><strong>{e.session} · {ist(e.trigger_at)} IST · {e.direction}</strong><span>{e.points_after_30m.toFixed(2)} signed index points after 30m</span></div><p className="text-slate-400">Index close {e.underlying_close.toFixed(2)} · Option evidence: {label(e.sampled_option.status)}</p>{e.sampled_option.status==='CLOSED_SAMPLE'&&<p className="text-slate-300 break-words">{e.sampled_option.instrument_key} · {e.sampled_option.expiry} · strike {e.sampled_option.strike} · {e.sampled_option.lot_size} units · entry {ist(e.sampled_option.entry_at)} at {money(e.sampled_option.entry_price)} · exit {ist(e.sampled_option.exit_at)} at {money(e.sampled_option.exit_price)} · fees {money(e.sampled_option.fees)} · net {money(e.sampled_option.net_pnl)}</p>}</div>)}
      </article>}
    </>}
  </section>;
}
