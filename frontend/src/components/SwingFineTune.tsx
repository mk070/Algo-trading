import { useState, type FormEvent } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { API_BASE, fetchJson } from '../api/client';
import { VIRTUAL_CAPITAL_INR } from '../constants/virtualCapital';

export interface SwingParameterSpec { key:string; label:string; min:number; max:number; step:number; integer:boolean; default:number }
interface Rule { id:string; name:string; enabled:boolean; parameter_specs?:SwingParameterSpec[] }
const btn='min-h-[44px] rounded-lg border border-slate-700 px-3 py-2 text-sm text-white disabled:opacity-50';
const init=(specs:SwingParameterSpec[])=>Object.fromEntries(specs.map(p=>[p.key,p.default]));

export function SwingFineTune({strategy}:{strategy:Rule}) {
  const specs=strategy.parameter_specs??[];
  const navigate=useNavigate();
  const [open,setOpen]=useState(false);
  const [values,setValues]=useState<Record<string,number>>({});
  const [holding,setHolding]=useState(7);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const valid=specs.length>0&&specs.every(p=>Number.isFinite(values[p.key])&&values[p.key]>=p.min&&values[p.key]<=p.max&&(!p.integer||Number.isInteger(values[p.key])))&&(strategy.id!=='S10'||values.ema_fast<values.ema_slow)&&specs.some(p=>values[p.key]!==p.default);
  async function submit(e:FormEvent) {
    e.preventDefault(); if(!valid||busy)return;
    setBusy(true);setError('');
    try { const result=await fetchJson<{run_id:string}>(`${API_BASE}/lab/run`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({strategy_id:strategy.id,holding_days:holding,capital:VIRTUAL_CAPITAL_INR,risk_pct:0.5,max_positions:5,data_window:'latest',parameter_overrides:Object.fromEntries(specs.filter(p=>values[p.key]!==p.default).map(p=>[p.key,values[p.key]]))})}); navigate('/backtests?variant='+encodeURIComponent(result.run_id)); }
    catch(e){setError(e instanceof Error?e.message:'Research run unavailable');} finally{setBusy(false);}
  }
  return <div className="space-y-2">
    <button className={btn} disabled={!strategy.enabled||!specs.length||busy} aria-expanded={open} onClick={()=>{setValues(init(specs));setHolding(7);setError('');setOpen(!open)}}>Fine-tune</button>
    {open&&<form aria-label={`Fine-tune ${strategy.name}`} onSubmit={submit} className="rounded-lg border border-indigo-700/60 p-3 space-y-3">
      <h4 className="font-semibold text-white">Research draft</h4><p className="text-xs text-slate-400">Only effective historical rule inputs are editable. Existing strategy and paper rules stay unchanged. Fixed ₹20,000, 0.5% risk, five positions; latest verified history.</p>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">{specs.map(p=><label key={p.key} className="text-xs text-slate-300">{p.label}<input aria-label={p.label} type="number" min={p.min} max={p.max} step="any" required value={Number.isFinite(values[p.key])?values[p.key]:''} disabled={busy} onChange={e=>setValues({...values,[p.key]:e.target.valueAsNumber})} className="mt-1 block w-full min-h-[44px] rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"/><span className="mt-1 block text-slate-400">Current: {p.default} · {p.min}–{p.max}</span></label>)}<label className="text-xs text-slate-300">Holding days<select value={holding} onChange={e=>setHolding(Number(e.target.value))} disabled={busy} className="mt-1 block w-full min-h-[44px] rounded bg-slate-950 border border-slate-700 p-2 text-white">{(strategy.id==='S04'?[4,7]:[4,7,10,15]).map(h=><option key={h} value={h}>{h} days</option>)}</select></label></div>
      {error&&<p role="alert" className="text-sm text-red-300">{error}</p>}
      <div className="flex flex-wrap gap-2"><button type="button" disabled={busy} onClick={()=>setValues(init(specs))} className={btn}>Reset defaults</button><button type="button" disabled={busy} onClick={()=>setOpen(false)} className={btn}>Cancel</button><button type="submit" disabled={!valid||busy} className="min-h-[44px] rounded-lg bg-indigo-600 px-3 text-sm font-semibold text-white disabled:opacity-50">{busy?'Submitting…':'Run research backtest'}</button></div>
    </form>}
  </div>;
}

type Run = {id:string;strategy_id:string;holding_days:number;status:string;progress_pct:number;submitted_at:string|null;error_message:string|null;data_window?:string};
type Result = {run_id:string;strategy_id:string;holding_days:number;data_window?:string;total_trades:number;sample_ok:boolean;sample_min_trades?:number;total_pnl:number|null;data_start_date?:string|null;data_end_date?:string|null;universe_symbols?:number|null;risk_pct?:number|null;max_positions?:number|null;parameter_snapshot?:Record<string,unknown>|null;data_fingerprint?:string|null};
const money=(value:number|null)=>value==null?'—':new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR',maximumFractionDigits:2}).format(value);
export function SwingVariantResults({runs,results,strategies,issue,loading}:{runs:Run[];results:Result[];strategies:Rule[];issue?:string|null;loading?:boolean}) {
  const [query]=useSearchParams();const active=query.get('variant');
  const variants=runs.filter(r=>r.data_window==='variant').sort((a,b)=>(a.id===active?-1:b.id===active?1:String(b.submitted_at).localeCompare(String(a.submitted_at)))).slice(0,20);
  if (active && !variants.some(r=>r.id===active) && (issue || !loading)) return <p role="alert" className="text-sm text-amber-300">{issue || 'Selected research draft was not found.'}</p>;
  if(!variants.length)return active?<p className="text-sm text-slate-400">Loading research run status…</p>:null;
  return <section aria-label="Fine-tuned research runs" className="rounded-xl border border-indigo-800/60 bg-slate-900/60 p-4 space-y-3"><h2 className="font-semibold text-white">Fine-tuned research runs</h2><p className="text-xs text-slate-400">Draft results are separate from registered rules and paper studies.</p>{issue&&<p role="alert" className="text-sm text-amber-300">{issue}</p>}{variants.map(run=>{const result=results.find(r=>r.run_id===run.id&&r.data_window==='variant');const baseline=result&&results.find(r=>r.data_window==='latest'&&!!result.data_fingerprint&&r.data_fingerprint===result.data_fingerprint&&r.strategy_id===result.strategy_id&&r.holding_days===result.holding_days&&r.data_start_date===result.data_start_date&&r.data_end_date===result.data_end_date&&r.universe_symbols===result.universe_symbols&&r.risk_pct===result.risk_pct&&r.max_positions===result.max_positions);return <article key={run.id} className={'rounded-lg border p-3 space-y-2 '+(run.id===active?'border-indigo-500':'border-slate-800')}><div className="flex flex-wrap justify-between gap-2"><h3 className="text-sm font-semibold text-white">{strategies.find(s=>s.id===run.strategy_id)?.name||run.strategy_id} · {run.holding_days}d draft</h3><span className="text-sm text-slate-300">{run.status} {run.status==='RUNNING'?`${run.progress_pct}%`:''}</span></div>{run.error_message&&<p className="text-xs text-red-300 break-words">{run.error_message}</p>}{result&&<><div className="grid grid-cols-2 gap-2 text-sm text-slate-300"><div>Draft net P&amp;L<strong className="block text-white">{result.total_trades?money(result.total_pnl):'—'}</strong></div><div>Baseline net P&amp;L<strong className="block text-white">{baseline?.total_trades?money(baseline.total_pnl):'Not comparable'}</strong></div></div><p className="text-sm text-slate-300">{result.total_trades}/{result.sample_min_trades??100} trades · {result.sample_ok?'Sample sufficient':'Insufficient sample'}</p><p className="text-xs text-slate-400">{result.data_start_date} – {result.data_end_date} · {result.universe_symbols} symbols · {result.risk_pct}% risk · {result.max_positions} max positions</p><details className="text-sm text-slate-300"><summary>Tested rule settings</summary><dl className="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-2">{Object.entries(result.parameter_snapshot??{}).map(([k,v])=><div key={k} className="break-words text-xs"><dt className="text-slate-400">{k.replace(/_/g,' ')}</dt><dd>{typeof v==='object'?JSON.stringify(v):String(v)}</dd></div>)}</dl></details></>}</article>})}</section>;
}
