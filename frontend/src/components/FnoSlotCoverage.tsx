type SlotStatus = 'VERIFIED'|'UNOBSERVED'|'AWAITING'|'UPCOMING';
type Slot = {
  slot_index:number; window_start:string; window_end:string; intended_run_at:string;
  status:SlotStatus; observation_at:string|null;
};
type Coverage = {
  status:'AVAILABLE'; expected:number; intended_due:number; verified:number; unobserved:number;
  awaiting:number; upcoming:number; slots:Slot[];
};
const statuses:Record<SlotStatus,{label:string;className:string;symbol:string}> = {
  VERIFIED:{label:'Verified quote',className:'border-emerald-800/80 bg-emerald-950/25 text-emerald-300',symbol:'✓'},
  UNOBSERVED:{label:'No archived quote',className:'border-amber-700/70 bg-amber-950/20 text-amber-300',symbol:'—'},
  AWAITING:{label:'Observation window open',className:'border-sky-800/80 bg-sky-950/25 text-sky-300',symbol:'…'},
  UPCOMING:{label:'Upcoming window',className:'border-slate-800 bg-slate-950/35 text-slate-500',symbol:'·'},
};
function count(v:unknown):v is number{return typeof v==='number'&&Number.isInteger(v)&&v>=0;}
function time(v:unknown):v is string{return typeof v==='string'&&/(Z|[+-]\d{2}:?\d{2})$/i.test(v)&&Number.isFinite(new Date(v).valueOf());}
function clock(value:string){return new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(value));}
function isCoverage(input:unknown):input is Coverage{
  const c=input as Coverage|null;
  if(!c||typeof c!=='object'||c.status!=='AVAILABLE'||c.expected!==24||
    ![c.intended_due,c.verified,c.unobserved,c.awaiting,c.upcoming].every(v=>count(v)&&v<=24)||
    c.verified+c.unobserved+c.awaiting+c.upcoming!==24||!Array.isArray(c.slots)||c.slots.length!==24)return false;
  const tally:Record<SlotStatus,number>={VERIFIED:0,UNOBSERVED:0,AWAITING:0,UPCOMING:0};
  for(let n=0;n<c.slots.length;n++){const s=c.slots[n];
    if(!s||s.slot_index!==n||!Object.prototype.hasOwnProperty.call(statuses,s.status)||!time(s.intended_run_at)||!time(s.window_start)||!time(s.window_end)||
      (s.status==='VERIFIED'?!time(s.observation_at):s.observation_at!==null))return false;
    tally[s.status]++;
  }
  return tally.VERIFIED===c.verified&&tally.UNOBSERVED===c.unobserved&&tally.AWAITING===c.awaiting&&tally.UPCOMING===c.upcoming;
}
export function FnoSlotCoverage({value,stale}:{value:unknown;stale:boolean}){
  const available=isCoverage(value);
  const state=typeof value==='object'&&value!==null?(value as {status?:unknown}).status:null;
  return <section aria-label="Archived quote coverage" data-testid="fno-slot-coverage" className="rounded-lg border border-slate-800 bg-slate-950/35 px-3 py-3 space-y-2.5">
    <div className="flex flex-wrap items-start justify-between gap-2"><div><h3 className="text-xs font-semibold text-slate-100">15-minute quote coverage</h3><p className="text-[11px] text-slate-400">Scheduled entry-scan evidence · not continuous risk checks</p></div>
      {available&&<span className="text-sm font-semibold tabular-nums text-slate-100">{value.verified} / {value.expected} verified</span>}
    </div>
    {available?<>
      {stale&&<p className="text-[11px] text-amber-300">Last saved read; window statuses may be stale.</p>}
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-slate-400">
        <span>Intended checks due <b className="text-slate-200">{value.intended_due}</b></span>
        <span>No archive <b className={value.unobserved?'text-amber-300':'text-slate-200'}>{value.unobserved}</b></span>
        <span>Open window <b className="text-slate-200">{value.awaiting}</b></span>
        <span>Upcoming <b className="text-slate-200">{value.upcoming}</b></span>
      </div>
      <ol className="grid grid-cols-4 min-[380px]:grid-cols-6 sm:grid-cols-8 xl:grid-cols-12 gap-1.5" aria-label="24 prospective observation windows">
        {value.slots.map(slot=>{const state=statuses[slot.status],when=clock(slot.intended_run_at),observed=slot.observation_at?clock(slot.observation_at):null,description=when+' IST intended · '+state.label+(observed?' at '+observed+' IST':'');return <li key={slot.slot_index} aria-label={description} title={description} data-testid={'fno-slot-'+slot.slot_index} className={'min-w-0 rounded-md border px-1 py-1.5 flex items-center justify-center gap-1 text-[10px] tabular-nums font-medium '+state.className}><span aria-hidden="true">{state.symbol}</span><span>{when}</span></li>;})}
      </ol>
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-[10px]">{Object.entries(statuses).map(([key,s])=><span key={key} className="text-slate-400"><span className={'inline-flex justify-center min-w-[14px] rounded border mr-1 '+s.className} aria-hidden="true">{s.symbol}</span>{s.label}</span>)}</div>
    </>:<p className="text-xs text-slate-400">{state==='NONREGULAR_SESSION'?'No regular sampling windows on the selected date.':state==='CALENDAR_UNVERIFIED'?'Exchange calendar not verified for the selected date.':'Per-window archive coverage unavailable; no missing observations inferred.'}</p>}
    <p className="text-[10px] leading-relaxed text-slate-400">The 24 windows are the regular-session timetable, not the 25 underlying candles or confirmed job starts. Missing archive data does not prove a failed job, no signal, or fill. Evaluations depend on the server scheduler, not whether this chart or browser is open; this display reads recorded evidence only.</p>
  </section>;
}
