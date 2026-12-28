import { VisibleStockQuote } from './VisibleStockQuote';
import { useState } from 'react';
import { Layers, ChevronDown, LineChart } from 'lucide-react';
import type { Signal } from '../types';
import { validPlannedSetup } from './chartTradeOverlay';

export type RadarFilter = 'ALL' | 'SETUPS' | 'NO_SETUP' | 'APPROACHING' | 'BLOCKED' | 'HELD' | 'TREND' | 'FUNDAMENTALS' | 'NEWS' | 'RISK' | 'PASS' | 'PRE_BREAKOUT' | 'PATTERNS';
type Decision = 'READY' | 'WATCH' | 'BLOCKED' | 'HELD' | 'MONITOR';
const labels: Record<Decision,string> = {READY:'Ready for review',WATCH:'Watch / wait',BLOCKED:'No entry - blocked',HELD:'Already held',MONITOR:'No setup'};
const tones: Record<Decision,string> = {READY:'border-emerald-800 bg-emerald-950/50 text-emerald-300',WATCH:'border-amber-800 bg-amber-950/40 text-amber-300',BLOCKED:'border-rose-800 bg-rose-950/50 text-rose-300',HELD:'border-blue-800 bg-blue-950/50 text-blue-300',MONITOR:'border-slate-700 text-slate-400'};
const watched = new Set(['APPROACHING','PRE_BREAKOUT_WATCHLIST','WATCHLIST','TRIGGERED_PROVISIONAL','BROKE_OUT_TODAY']);
const notEntry = new Set(['INVALIDATED','EXTENDED','EXPIRED','SKIPPED']);
function decision(c: Signal, historical=false): Decision {
  if(c.state==='ALREADY_HELD')return 'HELD';
  if(c.state==='BLOCKED'||notEntry.has(c.state))return 'BLOCKED';
  if(c.state==='VALID_SETUP'||c.state==='TRIGGERED_CONFIRMED') {
    if(c.blocked_reason||c.decision_stages?.some(s=>s.status==='BLOCK'||s.status==='BLOCKED'))return 'BLOCKED';
    if(historical)return 'WATCH';
    return validPlannedSetup(c) && Number.isInteger(c.qty) && c.qty>0 ? 'READY':'WATCH';
  }
  return watched.has(c.state)?'WATCH':'MONITOR';
}
function pattern(c:Signal): string {
  return c.setup==='PULLBACK'?'Pullback pattern':c.setup==='VCP'?'Volatility contraction (VCP)':c.setup==='BREAKOUT'?'Breakout pattern':c.setup==='MONITORING'||!c.setup?'No pattern':c.setup.replace(/_/g,' ');
}
function reason(c:Signal,d:Decision):string {
  const b=c.blocked_reason;
  if(d==='BLOCKED') {
    if(c.state==='EXPIRED')return 'The setup expired; wait for a new one.';
    if(c.state==='INVALIDATED')return 'The setup is no longer valid.';
    if(c.state==='EXTENDED')return 'Price moved beyond the permitted entry zone.';
    if(c.state==='SKIPPED')return 'The setup was skipped; no entry planned.';
    if(b?.check?.toLowerCase().includes('whole share')||b?.stage==='Position Sizer')return 'Position sizing failed: no affordable whole-share quantity within the current capital and risk limits.';
    if(b?.check?.toLowerCase().includes('market regime'))return 'Market trend filter does not allow new entries.';
    if(b?.stage==='Risk Validator')return 'A portfolio or trade risk limit failed.';
    if(b?.stage==='Setup Validator')return 'Technical validation failed; the pattern alone is not sufficient.';
    return b?.check ? `${b.check} did not pass.` : c.first_failing_check || c.reasons?.[0] || 'A recorded guardrail blocks this entry.';
  }
  if(d==='HELD')return 'Already in the portfolio; not a new entry.';
  if(d==='READY')return 'The recorded setup and sizing allow review. Not an automatic buy or a proven profitable strategy.';
  if(c.state==='BROKE_OUT_TODAY')return 'Breakout already happened; do not chase.';
  if(d==='WATCH')return 'Wait for a confirmed setup and valid entry plan.';
  return 'No actionable setup in the recorded scan.';
}
function matches(c:Signal,f:RadarFilter,historical=false):boolean {
  const d=decision(c,historical);
  switch(f){
    case 'SETUPS':return d==='READY';
    case 'NO_SETUP':return d==='MONITOR';
    case 'PATTERNS':return !!c.setup&&c.setup!=='MONITORING';
    case 'APPROACHING':return d==='WATCH';
    case 'BLOCKED':return d==='BLOCKED';
    case 'HELD':return d==='HELD';
    case 'PRE_BREAKOUT':return c.state==='PRE_BREAKOUT_WATCHLIST';
    case 'TREND':{const checks=c.decision_stages?.find(s=>s.stage_name==='Setup Validator')?.checks?.filter(x=>x.name.includes('Trend Template'))??[];return checks.length>0&&checks.every(x=>x.passed);}
    case 'FUNDAMENTALS':return c.fundamentals?.red_count===0&&c.fundamentals?.unknown_count===0;
    case 'NEWS':return c.news_coverage?.status==='CLEAR';
    case 'RISK':return c.decision_stages?.find(s=>s.stage_name==='Risk Validator')?.status==='PASS';
    case 'PASS':return d==='READY';
    default:return true;
  }
}
export function OpportunityRadar({items,filter,onFilterChange,session,historical=false,market,onChart}:{items:Signal[];filter:RadarFilter;onFilterChange:(f:RadarFilter)=>void;session?:string;historical?:boolean;market:'IN'|'US';onChart:(s:Signal)=>void}){
  const [limit,setLimit]=useState(20);
  const tabs:[RadarFilter,string][]=[...(historical?[]:[['SETUPS','Ready'] as [RadarFilter,string]]),['APPROACHING','Watching'],['BLOCKED','Blocked'],['NO_SETUP','No setup'],['HELD','Held'],['ALL','All']];
  const counts=Object.fromEntries(tabs.map(([key])=>[key,items.filter(c=>matches(c,key,historical)).length]));
  const order:Record<Decision,number>={READY:0,WATCH:1,BLOCKED:2,HELD:3,MONITOR:4};
  const actualFilter=historical&&filter==='SETUPS'?'ALL':filter;
  const visible=items.filter(c=>matches(c,actualFilter,historical)).sort((a,b)=>order[decision(a,historical)]-order[decision(b,historical)]);
  const currency=market==='IN'?'₹':'$';
  return <section aria-label="Candidate Opportunity Radar" className="min-w-0 rounded-xl border border-slate-800 bg-slate-900 overflow-hidden">
    <header className="p-4 border-b border-slate-800 space-y-3">
      <div><h3 className="text-sm font-semibold text-white flex gap-2 items-center"><Layers className="h-4 w-4 text-cyan-400"/>Candidate Opportunity Radar</h3><p className="text-xs text-slate-400 mt-1">{items.length} stocks in this recorded scan{session?` · ${session}`:''}. A chart pattern does not mean an approved entry.</p></div>
      {historical?<p className="text-xs rounded-lg border border-amber-800/60 bg-amber-950/30 text-amber-200 p-2.5"><strong>Historical records only.</strong> Current ready count not evaluated. {counts.NO_SETUP} recorded no-setup, {counts.BLOCKED} blocked. A historical pattern is not a current entry.</p>:counts.SETUPS===0&&<p className="text-xs rounded-lg border border-amber-800/60 bg-amber-950/30 text-amber-200 p-2.5">No setups ready for review in this scan. Blocked patterns are not entry signals.</p>}
      <div aria-label="Radar filters" className="flex flex-wrap gap-1.5 text-xs">{tabs.map(([key,label])=><button key={key} type="button" aria-pressed={actualFilter===key} onClick={()=>{setLimit(20);onFilterChange(key)}} className={`min-h-[40px] rounded-lg px-3 font-semibold ${actualFilter===key?'bg-indigo-600 text-white':'bg-slate-950 text-slate-300 border border-slate-800'}`}>{label} ({counts[key]})</button>)}</div>
      {!tabs.some(([key])=>actualFilter===key)&&<div className="text-xs text-slate-400">Diagnostic filter: {filter.toLowerCase().replace(/_/g,' ')}. A passed stage does not override a blocked decision. <button className="text-indigo-300" onClick={()=>onFilterChange('ALL')}>Clear filter</button></div>}
    </header>
    <div className="divide-y divide-slate-800">{visible.slice(0,limit).map(c=>{const d=decision(c,historical),b=c.blocked_reason;
      const risk=c.decision_stages?.find(s=>s.stage_name==='Risk Validator')?.status;
      return <article key={c.id||c.symbol} data-testid={`radar-${c.symbol}`} className="p-4 space-y-3">
        <div className="grid grid-cols-1 md:grid-cols-[minmax(100px,1fr)_minmax(145px,1fr)_minmax(230px,2fr)_auto] gap-3 md:items-start">
          <div className="min-w-0"><h4 className="font-semibold text-white text-sm break-words">{c.symbol}</h4><VisibleStockQuote symbol={c.symbol} market={market}/><div className="text-xs text-slate-400 mt-1">{pattern(c)}</div>{typeof c.rs_rank==='number'&&Number.isFinite(c.rs_rank)&&<div className="text-xs text-slate-400 mt-1">Relative strength: {(c.rs_rank*100).toFixed(0)}%</div>}</div>
          <div><span className={`inline-block rounded-md border px-2 py-1 text-xs font-semibold ${tones[d]}`}>{labels[d]}</span>{d==='BLOCKED'&&risk==='PASS'&&<p className="text-xs text-slate-400 mt-1">Risk check passed; another required check failed.</p>}</div>
          <div className="min-w-0 text-xs leading-relaxed text-slate-300"><p>{historical&&d==='WATCH'?'Historical observation - wait for a fresh scan.':reason(c,d)}</p>{d==='BLOCKED'&&b&&<p className="mt-1 text-slate-400 break-words">{b.check}: {b.value} · Required: {b.threshold}{b.note?` · ${b.note}`:''}</p>}{d==='READY'&&<p className="mt-1 text-slate-300">Planned trigger {currency}{c.trigger.toFixed(2)} · stop {currency}{c.stop.toFixed(2)} · {c.qty} shares</p>}</div>
          <button onClick={()=>onChart(c)} aria-label={`Open ${c.symbol} setup chart`} className="min-h-[44px] self-start inline-flex items-center justify-center gap-2 rounded-lg bg-slate-800 px-3 text-sm text-slate-200 hover:bg-slate-700"><LineChart className="h-4 w-4"/>Chart</button>
        </div>
        {(c.decision_stages?.length||c.reasons?.length)&&<details className="text-xs text-slate-400"><summary className="cursor-pointer flex w-fit items-center gap-1 text-indigo-300"><ChevronDown className="h-3.5 w-3.5"/>View checks and evidence</summary><div className="space-y-2 mt-2 rounded-lg bg-slate-950/70 p-3">{c.decision_stages?.map(stage=><div key={stage.stage_name} className="break-words"><strong>{stage.stage_name}: {stage.status}</strong>{stage.rejection_reasons?.map((message,i)=><p className="text-slate-400" key={i}>{message}</p>)}</div>)}{c.reasons?.map((message,i)=><p key={i}>{message}</p>)}{c.setup==='PULLBACK'||c.setup==='VCP'?<p className="text-amber-300">Research pattern; no validated profitable edge established.</p>:null}{c.sources?.length?<p>Source: {c.sources.join(', ')}</p>:null}</div></details>}
      </article>;
    })}{visible.length===0&&<p role="status" className="p-5 text-center text-sm text-slate-400">No stocks match this filter.</p>}</div>
    <footer className="p-3 border-t border-slate-800 flex flex-wrap justify-between items-center gap-2 text-xs text-slate-400"><span>Showing {Math.min(limit,visible.length)} of {visible.length} matching stocks</span>{visible.length>limit&&<button className="min-h-[40px] px-3 rounded bg-slate-800 text-white" onClick={()=>setLimit(x=>x+20)}>Show 20 more</button>}</footer>
  </section>;
}
