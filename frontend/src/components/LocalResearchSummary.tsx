import { useEffect, useState } from 'react';
import { Database } from 'lucide-react';
import { API_BASE, fetchJson, isLoopbackHost } from '../api/client';

interface PrivateSummary {
  status: 'AVAILABLE' | 'UNAVAILABLE';
  reason?: string;
  as_of?: string;
  coverage_state?: string;
  eligible?: number;
  attempted?: number;
  qualified?: number;
  excluded?: number;
  unavailable?: number;
  unattempted?: number;
  deep?: {status:string; verified_long_histories?:number; research_members?:number;
          coverage_state?:string; incomplete_history?:number; corporate_action_review?:number; terminal_exclusions?:number};
}
const count = (value?:number) => typeof value === 'number' && Number.isFinite(value) ? value.toLocaleString('en-IN') : 'Unavailable';

export function LocalResearchSummary(){
  const [data,setData]=useState<PrivateSummary|null>(null);
  const local=isLoopbackHost(window.location.hostname);
  useEffect(()=>{
    if(!local)return;
    if(!sessionStorage.getItem('algo_trading_api_token')){
      setData({status:'UNAVAILABLE',reason:'Unlock the private local workspace to view saved research.'});return;
    }
    const controller=new AbortController();
    void fetchJson<PrivateSummary>(API_BASE+'/universe/local-research-summary',{signal:controller.signal})
      .then(result=>{if(!controller.signal.aborted)setData(result);})
      .catch(()=>{if(!controller.signal.aborted)setData({status:'UNAVAILABLE',reason:'Private local research source is unavailable.'});});
    return ()=>controller.abort();
  },[local]);
  if(!local)return <section aria-label="Private NSE research coverage" className="rounded-xl border border-slate-800 bg-slate-900 p-4 text-sm text-slate-400">
    Private NSE research is not synced to this hosted workspace. The operational scan below has a separate scope.
  </section>;
  return <section aria-label="Private NSE research coverage" className="min-w-0 rounded-xl border border-indigo-900 bg-slate-900 p-4 space-y-3">
    <header><h2 className="flex items-center gap-2 text-sm font-semibold text-white"><Database className="w-4 h-4 text-indigo-300"/>Private NSE research coverage</h2>
      <p className="text-xs text-slate-400 mt-1">Saved local census and verified historical research. This is not an operational trade scan or a ready-to-buy list.</p>
    </header>
    {!data?<p role="status" className="text-xs text-slate-400">Checking saved local research…</p>:data.status!=='AVAILABLE'?
      <p role="status" className="text-xs text-amber-300">{data.reason || 'Private local research source unavailable.'}</p>:<>
      <p className="text-xs text-slate-400"><strong className="text-amber-300">{data.coverage_state}</strong> · As of {data.as_of} · Private local research only</p>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
        {[['Eligible NSE equities',data.eligible],['Attempted',data.attempted],['Preliminary qualified',data.qualified],['Excluded by research filters',data.excluded],['Attempted but unavailable',data.unavailable],['Not yet attempted',data.unattempted]].map(([label,value])=>
          <div key={String(label)} className="min-w-0 rounded-lg border border-slate-800 bg-slate-950/50 p-2.5"><div className="text-xs text-slate-400">{label}</div><div className="mt-1 text-lg font-semibold tabular-nums text-white">{count(value as number)}</div></div>)}
      </div>
      {data.deep?.status==='AVAILABLE'?<div className="rounded-lg border border-slate-800 p-3 text-xs text-slate-300 space-y-1">
        <p><strong className="text-white text-base">{count(data.deep.verified_long_histories)}</strong> verified five-year histories from {count(data.deep.research_members)} frozen research members.</p>
        <p>{count(data.deep.incomplete_history)} incomplete histories · {count(data.deep.corporate_action_review)} corporate-action reviews · {count(data.deep.terminal_exclusions)} explicit terminal exclusions.</p>
        <p className="text-amber-300">Derived research-only subset; source and ancestor remain PARTIAL. Not live-ready or a trade recommendation.</p>
      </div>:<p className="text-xs text-slate-400">Verified long-history research summary unavailable.</p>}
    </>}
  </section>;
}
