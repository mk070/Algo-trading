import { HintPopover } from './HintPopover';
import { Activity } from 'lucide-react';

type Count = number|null|undefined;
type Evidence = {storage_available?:boolean|null;counts:Record<string,Count>;source_data_through_date?:string|null;session_date:string;slot_coverage?:unknown;};
const measured=(n:Count):n is number=>typeof n==='number'&&Number.isSafeInteger(n)&&n>=0;
const n=(v:Count)=>measured(v)?String(v):'Not recorded';
const cell=(label:string,value:string,note:string)=>({label,value,note});
export function OpportunityPipeline({mode,data,stale}:{mode:'swing'|'fno';data:Evidence;stale:boolean}) {
  const c=data.counts, swing=mode==='swing', available=data.storage_available===true&&!stale;
  const count=(key:string)=>available?n(c[key]):'Unavailable';
  const known=(key:string)=>available&&measured(c[key]);
  const cards=[
    cell('01 · Data available',swing?(available&&data.source_data_through_date?`Daily through ${data.source_data_through_date}`:'Not verified'):(known('verified_observations')?count('verified_observations')+' archived windows':'Not verified'),swing?'Completed candle date, not universe-wide coverage.':'Archived observation count, not continuous feed.'),
    cell('02 · Rule candidate',swing?'Not recorded':'Not separately counted',swing?'Historical EOD candidate/rejection audit incomplete.':'Technical states exist in selected-date strategy audit; no full candidate census.'),
    cell('03 · Recorded setup',count('pending'),swing?'Saved pending EOD study setups, not entries.':'Pending account signals; only available for current selected session.'),
    cell('04 · Prospective observed',swing?'Use shadow scope':known('verified_observations')?count('verified_observations')+' verified windows':'Not verified',swing?'Local bounded prices only; not daily replay or continuous monitoring.':'Observation alone does not prove a signal or fill.'),
    cell('05 · Verified signal',swing?'Not evaluated prospectively':count('signals'),swing?'Existing EOD evaluation does not validate an intraday signal.':'Recorded eligible SIGNAL events, not a new live recommendation.'),
    cell('06 · Risk decision',swing?'Not evaluated prospectively':'Not separately counted',swing?'No intraday risk approval was recorded by the shadow observer.':`${count('rejected')} recorded rejected events; not all are risk-only.`),
    cell('07 · Simulated entry',swing?(known('open_entries_on_selected_day')?count('open_entries_on_selected_day')+' open holdings':'Not recorded'):count('entries'),swing?'Currently open holdings entered on selected date; full BUY history unavailable.':'Recorded paper ENTRY events, not broker fills.'),
    cell('08 · Simulated exit',count('exits'),swing?'Recorded daily SELL rows; not prospective shadow exits.':'Recorded paper EXIT events.'),
  ];
  return <section aria-label={`${swing?'Swing':'F&O'} opportunity pipeline`} className="rounded-lg border border-slate-800 bg-slate-950/25 p-3 space-y-2">
    <div className="flex items-center gap-2"><Activity className="w-4 h-4 text-indigo-400"/><h3 className="text-sm font-semibold text-slate-100">{swing?'Swing':'F&O'} opportunity evidence</h3></div>
    <p className="text-xs text-slate-400">{data.session_date} · Separate evidence stages; counts have different scopes and may overlap. Not a conversion funnel or trade recommendation.</p>
    <p className="text-xs text-slate-300">{swing?'Swing scope: recorded EOD setups and open study holdings only. The local shadow observer does not scan the entire research universe.':'F&O scope: existing configured NIFTY paper rules and archived observation windows, not an all-contract opportunity scanner.'}</p>
    {stale&&<p className="text-xs text-amber-300">STALE — refresh failed; current evidence unavailable.</p>}
    {!stale&&data.storage_available!==true&&<p className="text-xs text-amber-300">UNAVAILABLE — storage not verified.</p>}
    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-2">{cards.map(item=><article key={item.label} className="rounded-md border border-slate-800 p-2 min-w-0"><div className="flex items-center justify-between gap-1"><p className="text-[11px] text-slate-400">{item.label}</p><HintPopover label={item.label+' explanation'}>{item.note}</HintPopover></div><p className="text-sm font-semibold text-slate-200 break-words">{item.value}</p></article>)}</div>
    <p className="text-[11px] text-slate-400">NOT EVALUATED is not a no-signal result. A missed window or missing archive is not evidence of no entry. Check {swing?'local shadow session gaps and daily activity':'slot coverage and recorded strategy activity'}; do not infer fills from price observations.</p>
  </section>;
}
