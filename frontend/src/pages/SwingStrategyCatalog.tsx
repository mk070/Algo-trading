import {useEffect,useState} from 'react';
import {Link} from 'react-router-dom';
import {Activity,BarChart3,CheckCircle2,ChevronDown,Database,FlaskConical,LayoutList,RefreshCw,Search,ShieldCheck} from 'lucide-react';
import {API_BASE,fetchJson} from '../api/client';
import {SwingFineTune,type SwingParameterSpec} from '../components/SwingFineTune';
interface LabStrategy {id:string;name:string;description:string;enabled:boolean;parameters:Record<string,unknown>;parameter_specs?:SwingParameterSpec[];min_history_bars:number;}
export function SwingStrategyCatalog(){
  const [strategies,setStrategies]=useState<LabStrategy[]>([]),[error,setError]=useState(''),[loading,setLoading]=useState(true);
  const [query,setQuery]=useState(''),[onlyAvailable,setOnlyAvailable]=useState(false),[refresh,setRefresh]=useState(0);
  useEffect(()=>{
    const controller=new AbortController();setLoading(true);setError('');
    fetchJson<LabStrategy[]>(API_BASE+'/lab/strategies',{signal:controller.signal}).then(data=>{if(!controller.signal.aborted){if(!Array.isArray(data))throw Error('Strategy registry unavailable.');setStrategies(data);}}).catch(e=>{if(!controller.signal.aborted)setError(e.message||'Unable to load strategies');}).finally(()=>{if(!controller.signal.aborted)setLoading(false);});
    return()=>controller.abort();
  },[refresh]);
  const visible=strategies.filter(s=>(!onlyAvailable||s.enabled)&&[s.id,s.name].join(' ').toLowerCase().includes(query.trim().toLowerCase()));
  const available=strategies.filter(s=>s.enabled).length;
  return <section className="space-y-3 min-w-0" aria-label="Swing strategy catalog">
    <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3 sm:p-4 flex flex-wrap justify-between items-center gap-3">
      <div className="min-w-0"><h2 className="text-lg font-semibold text-white flex items-center gap-2"><FlaskConical size={19} className="text-teal-300"/>Swing strategy catalog</h2><p className="mt-1 text-xs text-slate-400">Registered rules and research parameters. Compare the same 3-year dataset in Backtests.</p></div>
      <Link to="/backtests" className="inline-flex items-center gap-2 rounded-lg bg-emerald-700 px-3 py-2 min-h-[44px] text-sm font-semibold text-white"><BarChart3 size={17}/>Open Swing backtests</Link>
    </div>
    <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
      <div className="p-3 rounded-lg border border-slate-800 bg-slate-900/60"><span className="text-xs text-slate-400"><LayoutList size={14} className="inline mr-1"/>Registered rules</span><p className="mt-1 text-xl font-mono text-white">{loading||error?'—':strategies.length}</p></div>
      <div className="p-3 rounded-lg border border-slate-800 bg-slate-900/60"><span className="text-xs text-slate-400"><CheckCircle2 size={14} className="inline mr-1 text-teal-300"/>Research available</span><p className="mt-1 text-xl font-mono text-white">{loading||error?'—':available}</p></div>
      <div className="col-span-2 sm:col-span-1 p-3 rounded-lg border border-slate-800 bg-slate-900/60"><span className="text-xs text-slate-400"><ShieldCheck size={14} className="inline mr-1 text-teal-300"/>Mode</span><p className="mt-1 text-sm text-slate-200 font-semibold">Paper research only</p></div>
    </div>
    <div className="flex flex-wrap items-center gap-2"><label className="inline-flex min-w-0 flex-1 items-center gap-2 rounded-lg bg-slate-950 border border-slate-800 px-3 min-h-[44px] max-w-md"><Search size={16} className="text-slate-400 shrink-0"/><input aria-label="Search strategies" value={query} onChange={e=>setQuery(e.target.value)} placeholder="Find a rule…" className="min-w-0 w-full bg-transparent text-sm text-white outline-none"/></label><button type="button" onClick={()=>setOnlyAvailable(v=>!v)} aria-pressed={onlyAvailable} className="min-h-[44px] rounded-lg px-3 border border-slate-700 text-xs text-slate-200">{onlyAvailable?'Research available':'All rules'}</button><button type="button" aria-label="Refresh strategy catalog" disabled={loading} onClick={()=>setRefresh(n=>n+1)} className="min-h-[44px] min-w-[44px] grid place-items-center border border-slate-700 rounded-lg text-slate-300"><RefreshCw size={16}/></button></div>
    {loading&&<p role="status" className="text-sm text-slate-400">Loading strategy catalog.</p>}
    {error&&<p role="alert" className="text-sm text-red-300 break-words">{error}</p>}
    {!loading&&!error&&!visible.length&&<p className="text-sm text-slate-400">{strategies.length?'No matching strategies.':'No strategy definitions found.'}</p>}
    {!error&&<div className="grid grid-cols-1 lg:grid-cols-2 xl:grid-cols-3 gap-3">{visible.map(s=><article key={s.id} className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/60 p-3 space-y-2">
      <div className="flex items-start justify-between gap-2"><div className="min-w-0 flex items-start gap-2"><span className="rounded-lg bg-teal-950/60 p-2 shrink-0 text-teal-300"><Activity size={18}/></span><div className="min-w-0"><span className="text-xs font-mono text-teal-300">{s.id}</span><h3 className="text-sm font-semibold text-white break-words">{s.name}</h3></div></div><span className={'shrink-0 rounded-full px-2 py-1 text-[10px] '+(s.enabled?'bg-teal-950/60 text-teal-300':'bg-slate-800 text-slate-400')}>{s.enabled?'Research available':'Disabled'}</span></div>
      <p className="text-xs text-slate-400 flex gap-1 items-center"><Database size={13}/>Minimum history: <strong className="text-slate-200">{s.min_history_bars??'—'} candles</strong></p>
      <details className="text-sm text-slate-300"><summary className="cursor-pointer text-xs flex items-center gap-1"><ChevronDown size={13}/>Rule details and parameters</summary><p className="mt-2 text-xs text-slate-400 break-words">{s.description}</p><dl className="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-2">{Object.entries(s.parameters || {}).map(([key,value])=><div key={key} className="min-w-0 rounded bg-slate-950 p-2 break-words"><dt className="text-xs text-slate-400">{key.replace(/_/g,' ')}{!s.parameter_specs?.some(p=>p.key===key)&&<span className="ml-1 text-slate-500"> · fixed/reference</span>}</dt><dd>{typeof value==='object'?JSON.stringify(value):String(value)}</dd></div>)}</dl></details><SwingFineTune strategy={s}/></article>)}</div>}
    <details className="rounded-lg border border-slate-800 p-3 text-xs text-slate-400"><summary className="cursor-pointer font-medium text-slate-300">Research scope and execution assumptions</summary><p className="mt-2">Historical execution uses next-session open and ATR stops (S04: time exit only); S08 uses positive 63-day return as a relative-strength proxy. Research availability does not mean paper activation. Current-universe history has survivorship bias.</p></details>
  </section>;
}
