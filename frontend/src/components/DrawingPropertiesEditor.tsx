import { useEffect, useId, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { ChartActionButton } from './ChartActionButton';
import { DRAWING_LABEL, visualPositionRatio, positionTool, type ChartDrawing, type DrawingScope, type DrawingTime } from './chartDrawingModel';
import { DRAWING_COLORS, drawingTimeZone, editedDrawingProperties, propertiesDraft, propertyFields } from './chartDrawingProperties';

export function DrawingPropertiesEditor({drawing,scope,isChartTime,onApply,onCancel}:{drawing:ChartDrawing;scope:DrawingScope;isChartTime:(time:DrawingTime)=>boolean;onApply:(drawing:ChartDrawing)=>string|null;onCancel:()=>void}) {
  const [draft,setDraft]=useState(()=>propertiesDraft(drawing,scope));
  const [submitError,setSubmitError]=useState<string|null>(null);
  const form=useRef<HTMLFormElement>(null),titleId=useId(),hintId=useId(),errorId=useId();
  const cancelRef=useRef(onCancel);cancelRef.current=onCancel;
  const result=editedDrawingProperties(drawing,scope,draft,isChartTime),ratio=result.drawing&&visualPositionRatio(result.drawing),error=submitError??result.error,position=positionTool(drawing.type);
  const title=drawing.type==='long_position'?'long position':drawing.type==='short_position'?'short position':DRAWING_LABEL[drawing.type].toLowerCase();
  const daily=scope.scope==='1D'||scope.scope==='1W';
  useEffect(()=>{
    const input=form.current?.querySelector<HTMLInputElement>('input');input?.focus({preventScroll:true});if(input?.type==='text')input.select();
    const key=(event:KeyboardEvent)=>{
      if(event.key==='Escape'){event.preventDefault();event.stopImmediatePropagation();cancelRef.current();return;}
      if(event.key!=='Tab'||!form.current)return;
      const controls=[...form.current.querySelectorAll<HTMLElement>('button:not([disabled]),input:not([disabled])')];
      const first=controls[0],last=controls[controls.length-1],active=document.activeElement;
      if(first&&last&&(!form.current.contains(active)||(event.shiftKey&&active===first)||(!event.shiftKey&&active===last))){event.preventDefault();(event.shiftKey?last:first).focus({preventScroll:true});}
    };
    window.addEventListener('keydown',key,true);return()=>window.removeEventListener('keydown',key,true);
  },[]);
  const submit=()=>{if(!result.drawing)return;const failure=onApply(result.drawing);if(failure)setSubmitError(failure);};
  return <div className="fixed inset-0 z-[80] flex items-center justify-center bg-slate-950/60 p-4" onClick={e=>{if(e.target===e.currentTarget)onCancel();}}>
    <form ref={form} role="dialog" aria-modal="true" aria-labelledby={titleId} aria-describedby={hintId} className="w-full max-w-sm max-h-[calc(100dvh-2rem)] overflow-auto rounded-xl border border-slate-700 bg-slate-900 shadow-2xl" onSubmit={event=>{event.preventDefault();submit();}}>
      <header className="flex items-center justify-between px-4 py-3 border-b border-slate-800">
        <h3 id={titleId} className="font-semibold text-sm text-white">Edit {title}</h3>
        <ChartActionButton type="button" aria-label="Close drawing properties" onActivate={onCancel} className="w-9 h-9 rounded-md text-slate-400 hover:bg-slate-800 inline-flex items-center justify-center focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400"><X size={18}/></ChartActionButton>
      </header>
      <div className="px-4 py-3 space-y-3">
        <p id={hintId} className="text-xs text-slate-400">Edit exact chart coordinates and color. Time zone: {daily?'exchange session date':drawingTimeZone(scope)}. Visual planning only; no order is placed.</p>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          {propertyFields(drawing.type,drawing.anchors.length).map(f=><label key={f.kind+f.index} className="block min-w-0 space-y-1">
            <span className={'text-xs font-medium '+(f.label==='Stop-loss price'?'text-rose-300':f.label==='Target price'?'text-emerald-300':'text-slate-200')}>{f.label}</span>
            <input aria-label={f.label} aria-describedby={error?errorId:undefined} type={f.kind==='time'?(daily?'date':'datetime-local'):'text'} inputMode={f.kind==='price'?'decimal':undefined} step={f.kind==='time'&&!daily?1:undefined} autoComplete="off" spellCheck={false} value={(f.kind==='price'?draft.prices:draft.times)[f.index]??''} onChange={e=>{const value=e.target.value;setDraft(old=>{const key=f.kind==='price'?'prices':'times';return {...old,[key]:old[key].map((p,i)=>i===f.index?value:p)};});setSubmitError(null);}} className="w-full min-w-0 min-h-[44px] rounded-lg border border-slate-700 bg-slate-950 px-2 py-2 text-sm font-mono tabular-nums text-white focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500 [color-scheme:dark]" />
          </label>)}
        </div>
        <fieldset className="space-y-1"><legend className="text-xs font-medium text-slate-300">Drawing color{position?' (entry line)':''}</legend><div className="flex flex-wrap gap-2">
          {DRAWING_COLORS.map(c=><ChartActionButton key={c.value} type="button" aria-label={c.name+' color'} title={c.name} aria-pressed={draft.color.toLowerCase()===c.value.toLowerCase()} onActivate={()=>{setDraft(old=>({...old,color:c.value}));setSubmitError(null);}} className={'w-11 h-11 rounded-md border-2 flex items-center justify-center focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400 '+(draft.color.toLowerCase()===c.value.toLowerCase()?'border-white bg-white/10':'border-slate-700 hover:border-slate-400')}><span className="w-6 h-6 rounded-full" style={{backgroundColor:c.value}}/></ChartActionButton>)}
          {!DRAWING_COLORS.some(c=>c.value.toLowerCase()===draft.color.toLowerCase())&&<span className="self-center text-xs text-slate-400">Saved color <span className="inline-block w-3.5 h-3.5 rounded-full align-middle" style={{backgroundColor:draft.color}}/></span>}
        </div></fieldset>
        {error?<p id={errorId} role="alert" className="rounded-md bg-rose-950/50 px-3 py-2 text-xs text-rose-200">{error}</p>:position&&<div className="flex justify-between text-xs text-slate-400 rounded-md border border-slate-800 px-3 py-2"><span>Reward / risk</span><strong className="text-slate-200">{ratio?.toFixed(2)} R</strong></div>}
      </div>
      <footer className="flex justify-end gap-2 px-4 py-3 border-t border-slate-800">
        <ChartActionButton type="button" onActivate={onCancel} className="min-h-[44px] rounded-lg border border-slate-700 px-4 text-sm text-slate-200 hover:bg-slate-800">Cancel</ChartActionButton>
        <ChartActionButton type="submit" onActivate={submit} disabled={!result.drawing} className="min-h-[44px] rounded-lg bg-indigo-600 hover:bg-indigo-500 px-4 text-sm font-semibold text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400 disabled:opacity-40 disabled:cursor-not-allowed">Apply changes</ChartActionButton>
      </footer>
    </form>
  </div>;
}
