import { useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';

export interface FnoParameterSpec { key:string; label:string; min:number; max:number; step?:number; default:number; description?:string }
export interface FnoResearchDraft { strategy_id:string; name:string; baseline_revision:number; parameters:Record<string,number> }
interface Props { strategyId:string; name:string; revision:number|string|undefined; parameters:Record<string,number>; specs:FnoParameterSpec[] }
const button='min-h-[44px] rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm font-medium text-white disabled:opacity-50';

/** Local draft only. Never calls the paper registry or consumes a strategy slot. */
export function FnoResearchDraftEditor({strategyId,name,revision,parameters,specs}:Props) {
  const navigate=useNavigate();
  const [open,setOpen]=useState(false);
  const [values,setValues]=useState<Record<string,number>>({});
  const baselineRevision=Number(revision??1);
  const baseline=Object.fromEntries(specs.map(p=>[p.key,parameters[p.key]]));
  const supported=specs.length>0&&Number.isInteger(baselineRevision)&&baselineRevision>0&&specs.every(p=>Number.isFinite(baseline[p.key]));
  const valid=supported&&specs.every(p=>Number.isFinite(values[p.key])&&values[p.key]>=p.min&&values[p.key]<=p.max&&((p.step??1)!==1||Number.isInteger(values[p.key])))&&specs.some(p=>values[p.key]!==baseline[p.key]);
  function compare(e:FormEvent) {
    e.preventDefault(); if(!valid)return;
    const draft:FnoResearchDraft={strategy_id:strategyId,name,baseline_revision:baselineRevision,parameters:{...values}};
    navigate('/backtests?market=fno',{state:{fnoDraft:draft}});
  }
  return <div className="w-full space-y-2">
    <button type="button" className={button} aria-expanded={open} disabled={!supported} onClick={()=>{setValues(baseline);setOpen(!open)}}>Fine-tune</button>
    {open&&<form aria-label={`Fine-tune ${name}`} onSubmit={compare} className="space-y-3 rounded-lg border border-indigo-700/60 bg-indigo-950/20 p-3">
      <h4 className="text-sm font-semibold text-white">Research draft</h4>
      <p className="text-xs text-slate-400">Compare with the current rule on the same historical sessions. This draft is not a paper strategy and does not change any account.</p>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">{specs.map(p=><label key={p.key} className="text-xs text-slate-300">{p.label}<input type="number" min={p.min} max={p.max} step={(p.step??1)===1?1:'any'} required className="mt-1 block min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-950 p-2 text-white" value={Number.isFinite(values[p.key])?values[p.key]:''} onChange={e=>setValues({...values,[p.key]:e.target.valueAsNumber})}/><span className="mt-1 block text-slate-400">Baseline: {baseline[p.key]} · Range: {p.min}–{p.max}</span></label>)}</div>
      <div className="flex flex-wrap gap-2"><button type="button" className={button} onClick={()=>setValues(baseline)}>Reset baseline</button><button type="button" className={button} onClick={()=>setOpen(false)}>Cancel</button><button type="submit" disabled={!valid} className="min-h-[44px] rounded-lg bg-indigo-600 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50">Compare draft</button></div>
    </form>}
  </div>;
}
