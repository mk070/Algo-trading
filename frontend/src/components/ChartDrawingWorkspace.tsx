import React, { useEffect, useRef, useState } from 'react';
import type { IChartApi, ISeriesApi, MouseEventParams, Time } from 'lightweight-charts';
import { API_BASE, apiFetch } from '../api/client';
import { anchorCount, createDrawing, DRAWING_LABEL, DRAWING_TYPES, drawingReducer, emptyHistory, MAX_DRAWINGS, MAX_DOCUMENT_BYTES, MAX_TEXT, normalizeTime, parseDrawingExport, sameDrawings, validateScopedDrawings, positionTool, positionAnchorName, validVisualPosition, visualPositionRatio, validAnchor, validateDrawings, type ChartDrawing, type DrawingAction, type DrawingAnchor, type DrawingScope, type DrawingTool } from './chartDrawingModel';
import { drawingPrimitive, hitDrawing } from './chartDrawingPrimitive';
import { loadLocalDrawings, readLegacyDrawings, saveLocalDrawings } from './chartDrawingScope';

const button='rounded border border-slate-700 px-2 py-1.5 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-40 disabled:cursor-not-allowed';
const input='min-w-0 rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-200';
type CloudDocument={schema_version:1;scope:DrawingScope;revision:number;drawings:ChartDrawing[]};
const sameDoc=sameDrawings;
const cloudUrl=(s:DrawingScope)=>API_BASE+'/market/chart-drawings?'+new URLSearchParams({instrument:s.instrument,basis:s.basis,scope:s.scope});
function validCloud(d:unknown,scope:DrawingScope):d is CloudDocument {
  if(!d||typeof d!=='object')return false;
  const v=d as CloudDocument;return v.schema_version===1&&Number.isSafeInteger(v.revision)&&v.revision>=0&&v.scope?.instrument===scope.instrument&&v.scope.basis===scope.basis&&v.scope.scope===scope.scope&&validateScopedDrawings(v.drawings,scope)!==null;
}
export function ChartDrawingWorkspace({scope,cloudScope,symbol,chart,series,legacyAnchor}:{
  scope:DrawingScope;cloudScope:DrawingScope|null;symbol:string;chart:IChartApi|null;series:ISeriesApi<'Candlestick'>|null;legacyAnchor:DrawingAnchor|null;
}){
  // Parent keys this component by scopeKey: a switch cannot save old drawings under new identity.
  const [history,setHistory]=useState(()=>emptyHistory(loadLocalDrawings(scope)));
  const historyRef=useRef(history);const [tool,setTool]=useState<DrawingTool>('cursor');
  const [pending,setPending]=useState<DrawingAnchor[]>([]);
  const [selected,setSelected]=useState<string|null>(null);
  const [moving,setMoving]=useState<number|null>(null);
  const [notice,setNotice]=useState('Saved on this device only.');
  const [showObjects,setShowObjects]=useState(false);
  const [showEditor,setShowEditor]=useState(false);
  const [draft,setDraft]=useState<ChartDrawing|null>(null);
  const [cloudRevision,setCloudRevision]=useState<number|null>(null);
  const [cloudBusy,setCloudBusy]=useState(false);
  const cloudAbort=useRef<AbortController|null>(null);
  const [legacyOffer,setLegacyOffer]=useState(false);
  const importFileRef=useRef<HTMLInputElement>(null);
  const mountedRef=useRef(true);
  const primitiveRef=useRef<ReturnType<typeof drawingPrimitive>|null>(null);
  const selectedDrawing=history.present.find(d=>d.id===selected)??null;
  const apply=(action:DrawingAction)=>{
    const next=drawingReducer(historyRef.current,action);
    if(next===historyRef.current||!validateScopedDrawings(next.present,scope))return false;
    historyRef.current=next;setHistory(next);
    setNotice(saveLocalDrawings(scope,next.present)?'Saved on this device. Cloud unchanged.':'Device storage unavailable. Keep this chart open or use optional Cloud save.');
    return true;
  };
  const resetTool=()=>{setTool('cursor');setPending([]);setMoving(null);};
  const choose=(id:string|null)=>{setSelected(id);setShowEditor(false);setDraft(null);};
  useEffect(()=>{mountedRef.current=true;return()=>{mountedRef.current=false;cloudAbort.current?.abort();};},[]);
  const placingRef=useRef(false);placingRef.current=tool!=='cursor'||moving!==null;
  const clickRef=useRef<(p:{x:number;y:number},time:Time|undefined,hasCandle:boolean)=>void>(()=>{});
  clickRef.current=(point,rawTime,hasCandle)=>{
    if(cloudBusy||!chart||!series)return;
    const size=chart.paneSize(0);if(point.x<0||point.y<0||point.x>size.width||point.y>size.height)return;
    if(tool==='cursor'&&moving===null){choose(hitDrawing(historyRef.current.present,chart,series,point));return;}
    const time=normalizeTime(rawTime),price=series.coordinateToPrice(point.y);
    if(time===null||((typeof time==='string')!==(scope.scope==='1D'||scope.scope==='1W'))||price==null||!hasCandle){setNotice('Choose a real candle within the plot.');return;}
    const anchor={time,price:Math.round(price*10000)/10000};if(!validAnchor(anchor))return;
    if(moving!==null&&selectedDrawing&&!selectedDrawing.locked){const anchors=selectedDrawing.anchors.map((a,i)=>i===moving?anchor:a);
      if(!validVisualPosition(selectedDrawing.type,anchors)){setNotice('Invalid visual position: target time must follow entry and stop/target prices must be on correct sides.');return;}apply({type:'update',drawing:{...selectedDrawing,anchors}});resetTool();return;}
    if(tool==='cursor')return;
    const anchors=[...pending,anchor];
    if(positionTool(tool)&&anchors.length===2&&(tool==='long_position'?anchor.price>=anchors[0].price:anchor.price<=anchors[0].price)){
      setNotice('Stop price must be '+(tool==='long_position'?'below':'above')+' entry. Choose again.');return;
    }
    if(anchors.length<anchorCount(tool)){
      setPending(anchors);setNotice(positionTool(tool)?'Select '+positionAnchorName(anchors.length).toLowerCase()+' candle and price.':'First anchor marked. Select the second candle and price.');return;
    }
    if(!validVisualPosition(tool,anchors)){setNotice('Invalid target: choose a candle after entry and a target on the correct price side.');return;}
    if(historyRef.current.present.length>=MAX_DRAWINGS){setNotice('100 drawing limit reached. Delete a drawing before adding another.');resetTool();return;}
    const drawing=createDrawing(tool,anchors);
    if(apply({type:'add',drawing})){setSelected(drawing.id);if(tool==='text'){setDraft(drawing);setShowEditor(true);}else setShowEditor(false);}
    else setNotice('Drawing cannot be saved: invalid or document size limit.');
    resetTool();
  };
  useEffect(()=>{
    if(!chart||!series)return;
    // A concurrent history/timeframe update can retire this binding before
    // the child passive effect runs. Validate the live pane before attaching;
    // the parent publishes a new binding once the replacement chart is ready.
    let pane:HTMLElement|null;
    try{pane=series.getPane().getHTMLElement();}catch{return;}
    if(!pane||!pane.isConnected)return;
    const p=drawingPrimitive(chart,series);series.attachPrimitive(p.primitive);primitiveRef.current=p;
    // Native chart subscribeClick suppresses the second click in its double-
    // click window, even when anchors are far apart. For placement only, use
    // passive pointer-up on the public pane element; never prevent chart pan,
    // zoom, pinch or crosshair behavior. Cursor selection remains native.
    let pointer:{id:number;x:number;y:number;moved:boolean}|null=null,lastHandled=-Infinity;
    const down=(e:PointerEvent)=>{
      if(!placingRef.current){pointer=null;return;}
      if(pointer||!e.isPrimary||e.button!==0){if(pointer)pointer.moved=true;return;}
      pointer={id:e.pointerId,x:e.clientX,y:e.clientY,moved:false};
    };
    const move=(e:PointerEvent)=>{if(pointer&&e.pointerId===pointer.id&&Math.hypot(e.clientX-pointer.x,e.clientY-pointer.y)>7)pointer.moved=true;};
    const cancel=()=>{pointer=null;};
    const up=(e:PointerEvent)=>{
      if(!pointer||e.pointerId!==pointer.id)return;
      const start=pointer;pointer=null;
      if(!pane?.isConnected||!placingRef.current||start.moved||Math.hypot(e.clientX-start.x,e.clientY-start.y)>7)return;
      const rect=pane.getBoundingClientRect(),x=e.clientX-rect.left-chart.priceScale('left',0).width(),y=e.clientY-rect.top;
      const size=chart.paneSize(0);if(x<0||y<0||x>=size.width||y>=size.height)return;
      const time=chart.timeScale().coordinateToTime(x),logical=chart.timeScale().coordinateToLogical(x);
      const data=logical===null?null:series.dataByIndex(Math.round(logical));
      lastHandled=performance.now();
      clickRef.current({x,y},time??undefined,!!data&&'open' in data&&normalizeTime(data.time)===normalizeTime(time));
    };
    pane?.addEventListener('pointerdown',down,{passive:true});pane?.addEventListener('pointermove',move,{passive:true});
    pane?.addEventListener('pointerup',up,{passive:true});pane?.addEventListener('pointercancel',cancel,{passive:true});
    const handle=(param:MouseEventParams<Time>)=>{
      if(!param.point||(param.paneIndex!==undefined&&param.paneIndex!==0)||performance.now()-lastHandled<250)return;
      if(pane&&placingRef.current)return; // native placement handled by the passive pane tap
      clickRef.current(param.point,param.time,param.seriesData.has(series));
    };chart.subscribeClick(handle);
    p.setState(historyRef.current.present,selected,pending);
    return()=>{primitiveRef.current=null;
      pane?.removeEventListener('pointerdown',down);pane?.removeEventListener('pointermove',move);pane?.removeEventListener('pointerup',up);pane?.removeEventListener('pointercancel',cancel);
      try{chart.unsubscribeClick(handle);series.detachPrimitive(p.primitive);}catch{/* chart already removed */}};
  },[chart,series]);
  useEffect(()=>{primitiveRef.current?.setState(history.present,selected,pending);},[history,selected,pending]);
  const editSelected=()=>{if(selectedDrawing&&!selectedDrawing.locked){setDraft({...selectedDrawing,anchors:selectedDrawing.anchors.map(a=>({...a})),style:{...selectedDrawing.style}});setShowEditor(true);}};
  const loadCloud=async()=>{
    if(!cloudScope||cloudBusy)return;
    setCloudBusy(true);const controller=new AbortController();cloudAbort.current=controller;
    try{
      const res=await apiFetch(cloudUrl(cloudScope),{signal:controller.signal});if(!res.ok)throw Error('Cloud load unavailable ('+res.status+').');
      const doc=await res.json();if(!validCloud(doc,cloudScope))throw Error('Cloud drawing scope or schema mismatch.');
      if(!sameDoc(historyRef.current.present,doc.drawings)&&historyRef.current.present.length&&!window.confirm('Replace this device’s drawings with the saved cloud document? Your current local set will remain available by Undo.'))return;
      setCloudRevision(doc.revision);apply({type:'replace',drawings:doc.drawings});choose(null);resetTool();
      setNotice('Cloud document loaded at revision '+doc.revision+'. Local copy updated.');
    }catch(e){if(!controller.signal.aborted)setNotice((e as Error).message);}finally{if(!controller.signal.aborted)setCloudBusy(false);}
  };
  const saveCloud=async()=>{
    if(!cloudScope||cloudBusy)return;
    setCloudBusy(true);const controller=new AbortController();cloudAbort.current=controller;
    try{
      let revision=cloudRevision;
      if(revision===null){
        const get=await apiFetch(cloudUrl(cloudScope),{signal:controller.signal});if(!get.ok)throw Error('Cloud revision unavailable ('+get.status+').');
        const doc=await get.json();if(!validCloud(doc,cloudScope))throw Error('Cloud drawing scope or schema mismatch.');
        if(doc.revision>0&&!sameDoc(doc.drawings,historyRef.current.present)){setNotice('A cloud document already exists. Load it explicitly before replacing; this device copy is unchanged.');return;}
        if(sameDoc(doc.drawings,historyRef.current.present)&&doc.revision>0){setCloudRevision(doc.revision);setNotice('Already saved in cloud at revision '+doc.revision+'.');return;}
        revision=doc.revision;
      }
      const drawings=historyRef.current.present;
      const res=await apiFetch(cloudUrl(cloudScope),{method:'PUT',signal:controller.signal,headers:{'Content-Type':'application/json'},body:JSON.stringify({schema_version:1,base_revision:revision,drawings})});
      if(res.status===409){setCloudRevision(null);throw Error('Cloud changed in another session. Load to reconcile; this local copy remains intact.');}
      if(!res.ok)throw Error('Cloud save unavailable ('+res.status+'). '+(res.status===422&&drawings.some(d=>positionTool(d.type))?'The backend may not support visual position marks yet. ':'')+'Device drawings remain intact; JSON export works offline.');
      const doc=await res.json();if(!validCloud(doc,cloudScope))throw Error('Cloud response scope or schema mismatch.');
      setCloudRevision(doc.revision);setNotice((doc.revision===0?'No cloud drawing document was needed.':'Cloud saved revision '+doc.revision+'.')+(!sameDoc(drawings,historyRef.current.present)?' Newer edits remain only on this device.':''));
    }catch(e){if(!controller.signal.aborted)setNotice((e as Error).message);}finally{if(!controller.signal.aborted)setCloudBusy(false);}
  };
  const importLegacy=()=>{
    const drawings=readLegacyDrawings(symbol,legacyAnchor);
    if(!drawings.length){setNotice('No valid legacy drawings found for this symbol on this device.');setLegacyOffer(false);return;}
    if(!apply({type:'replace',drawings:[...historyRef.current.present,...drawings]})){setNotice('Legacy import exceeds document limits. Existing data unchanged.');return;}
    setLegacyOffer(false);setNotice('Legacy drawings copied into the selected source and timeframe. Original local legacy data retained.');
  };
  const exportLocal=()=>{
    const doc={schema_version:1,scope,drawings:historyRef.current.present};
    const data=JSON.stringify(doc);
    const url=URL.createObjectURL(new Blob([data],{type:'application/json'}));
    try{const a=document.createElement('a');a.href=url;a.download='chart-drawings.json';a.click();}
    finally{setTimeout(()=>URL.revokeObjectURL(url),1000);}
  };
  const importLocal=async(file:File|undefined)=>{
    if(!file)return;
    try{
      if(file.size>MAX_DOCUMENT_BYTES+1024)throw Error('Drawing JSON file too large.');
      const drawings=parseDrawingExport(JSON.parse(await file.text()),scope);
      if(!mountedRef.current)return;
      if(drawings===null)throw Error('Invalid drawing JSON or wrong chart scope. Nothing changed.');
      if(sameDoc(drawings,historyRef.current.present)){setNotice('This drawing file already matches the device copy.');return;}
      if(historyRef.current.present.length&&!window.confirm('Replace the current device drawings with this exact-scope JSON file? You can Undo.'))return;
      if(!apply({type:'replace',drawings}))throw Error('Drawing file could not be applied.');
      choose(null);resetTool();setNotice('Drawing JSON imported on this device. Cloud unchanged.');
    }catch(e){if(mountedRef.current)setNotice((e as Error).message);}
  };
  const blocked=!chart||!series||cloudBusy;
  return <section aria-label="Chart drawings" data-testid="chart-drawing-workspace" className="min-w-0 max-w-full space-y-2">
    <div className="flex flex-wrap items-center gap-1">
      <label className="text-xs font-semibold text-slate-400">Draw <select aria-label="Drawing tool" className={input+' ml-1'} value={tool} disabled={blocked} onChange={e=>{setTool(e.target.value as DrawingTool);setPending([]);setMoving(null);choose(null);}}>
        <option value="cursor">Cursor / select</option>{DRAWING_TYPES.map(t=><option key={t} value={t}>{DRAWING_LABEL[t]}</option>)}
      </select></label>
      <button className={button} disabled={!history.past.length||cloudBusy} onClick={()=>{apply({type:'undo'});choose(null);resetTool();}}>Undo</button>
      <button className={button} disabled={!history.future.length||cloudBusy} onClick={()=>{apply({type:'redo'});choose(null);resetTool();}}>Redo</button>
      <button className={button} aria-expanded={showObjects} onClick={()=>setShowObjects(v=>!v)}>Objects ({history.present.length})</button>
      {(tool!=='cursor'||moving!==null)&&<button className={button} onClick={resetTool}>Cancel tool</button>}
      <button className={button} onClick={exportLocal} disabled={cloudBusy}>Export JSON</button>
      <button className={button} onClick={()=>importFileRef.current?.click()} disabled={cloudBusy}>Import JSON</button>
      <input ref={importFileRef} aria-label="Import drawing JSON file" type="file" accept="application/json,.json" className="hidden" onChange={e=>{const file=e.currentTarget.files?.[0];e.currentTarget.value='';void importLocal(file);}}/>
      {cloudScope&&<><button className={button} disabled={cloudBusy} onClick={saveCloud}>Save cloud</button><button className={button} disabled={cloudBusy} onClick={loadCloud}>Load cloud</button></>}
      <button className={button} onClick={()=>setLegacyOffer(v=>!v)} aria-expanded={legacyOffer} disabled={!legacyAnchor||cloudBusy}>Import old marks</button>
    </div>
    {tool!=='cursor'&&<p className="text-xs text-cyan-300">{positionTool(tool)?'Select '+positionAnchorName(pending.length).toLowerCase()+' candle and price'+(pending.length===2?' (target candle after entry).':'.'):pending.length?'Select the second candle and price.':'Select a candle and its price level'+(anchorCount(tool)===2?' (first of two anchors).':'.')}</p>}
    {(positionTool(tool)||selectedDrawing&&positionTool(selectedDrawing.type))&&<p className="text-[11px] text-amber-300">Visual planning only · No order, signal, paper position or guaranteed P&amp;L.</p>}
    {moving!==null&&<p className="text-xs text-cyan-300">Select new position for {selectedDrawing&&positionTool(selectedDrawing.type)?positionAnchorName(moving).toLowerCase():'anchor '+(moving+1)}.</p>}
    {showObjects&&<div className="max-h-36 overflow-auto rounded border border-slate-800 p-1.5">
      {!history.present.length&&<p className="text-xs text-slate-500">No drawings in this exact chart scope.</p>}
      {history.present.map((d,i)=><button className={button+' w-full mb-1 text-left '+(selected===d.id?'bg-indigo-950':'')} key={d.id} onClick={()=>choose(d.id)} aria-pressed={selected===d.id}>
        <span style={{color:d.style.color}}>● </span>{DRAWING_LABEL[d.type]} {i+1}{d.hidden?' · Hidden':''}{d.locked?' · Locked':''}{d.text?' · '+d.text.slice(0,32):''}</button>)}
    </div>}
    {selectedDrawing&&<div className="flex flex-wrap items-center gap-1 rounded border border-slate-800 p-1.5">
      <span className="text-xs text-slate-400">{DRAWING_LABEL[selectedDrawing.type]}</span>
      {positionTool(selectedDrawing.type)&&<span className="text-xs text-slate-200" data-testid="drawing-risk-reward">R:R {visualPositionRatio(selectedDrawing)?.toFixed(2)} · Entry {selectedDrawing.anchors[0].price.toFixed(2)} · Stop {selectedDrawing.anchors[1].price.toFixed(2)} · Target {selectedDrawing.anchors[2].price.toFixed(2)}</span>}
      <button className={button} onClick={editSelected} disabled={selectedDrawing.locked||cloudBusy}>Edit drawing</button>
      {selectedDrawing.anchors.map((_,i)=><button key={i} className={button} disabled={selectedDrawing.locked||blocked} onClick={()=>{setTool('cursor');setPending([]);setMoving(i);setShowEditor(false);}}>{positionTool(selectedDrawing.type)?'Move '+positionAnchorName(i).toLowerCase():'Move anchor '+(i+1)}</button>)}
      <button className={button} disabled={cloudBusy} onClick={()=>apply({type:'update',drawing:{...selectedDrawing,hidden:!selectedDrawing.hidden}})}>{selectedDrawing.hidden?'Show drawing':'Hide drawing'}</button>
      <button className={button} disabled={cloudBusy} onClick={()=>apply({type:'update',drawing:{...selectedDrawing,locked:!selectedDrawing.locked}})}>{selectedDrawing.locked?'Unlock drawing':'Lock drawing'}</button>
      <button className={button+' text-rose-300'} disabled={selectedDrawing.locked||cloudBusy} onClick={()=>{apply({type:'delete',id:selectedDrawing.id});choose(null);resetTool();}}>Delete drawing</button>
      <button className={button} onClick={()=>{choose(null);resetTool();}}>Deselect</button>
    </div>}
    {showEditor&&draft&&selectedDrawing&&!selectedDrawing.locked&&<form className="flex flex-wrap items-end gap-2 rounded border border-slate-800 p-2" onSubmit={e=>{
      e.preventDefault();if(!validateDrawings([draft])){setNotice('Enter valid anchor prices, stop/target ordering and style.');return;}apply({type:'update',drawing:draft});setShowEditor(false);
    }}>
      <label className="text-xs">Color <input aria-label="Drawing color" type="color" value={draft.style.color} onChange={e=>setDraft({...draft,style:{...draft.style,color:e.target.value}})}/></label>
      <label className="text-xs">Width <select aria-label="Drawing line width" className={input} value={draft.style.width} onChange={e=>setDraft({...draft,style:{...draft.style,width:Number(e.target.value)}})}>{[1,2,3,4].map(v=><option key={v}>{v}</option>)}</select></label>
      <label className="text-xs">Line <select aria-label="Drawing line style" className={input} value={draft.style.dash} onChange={e=>setDraft({...draft,style:{...draft.style,dash:e.target.value as typeof draft.style.dash}})}>{['solid','dashed','dotted'].map(v=><option key={v}>{v}</option>)}</select></label>
      {draft.anchors.map((a,i)=><label key={i} className="text-xs">{positionTool(draft.type)?positionAnchorName(i):'Price '+(i+1)}<input aria-label={positionTool(draft.type)?positionAnchorName(i)+' price':'Anchor '+(i+1)+' price'} className={input+' w-24'} type="number" step="any" min="0.0001" required value={a.price||''} onChange={e=>setDraft({...draft,anchors:draft.anchors.map((v,j)=>j===i?{...v,price:Number(e.target.value)}:v)})}/></label>)}
      {draft.type==='text'&&<label className="text-xs">Note <input aria-label="Drawing text" className={input+' max-w-full'} value={draft.text??''} maxLength={MAX_TEXT} required onChange={e=>setDraft({...draft,text:e.target.value})}/></label>}
      <button type="submit" className={button} disabled={cloudBusy}>Save edit</button><button type="button" className={button} onClick={()=>setShowEditor(false)}>Cancel edit</button>
    </form>}
    {legacyOffer&&<div className="rounded border border-amber-800 p-2 text-xs text-amber-200">Old marks were saved by symbol only, without exchange, source or timeframe. Import only if you know they belong to this exact chart. Horizontal levels attach to the latest real candle.
      <button className={button+' ml-1'} onClick={importLegacy}>Confirm import here</button><button className={button+' ml-1'} onClick={()=>setLegacyOffer(false)}>Cancel import</button></div>}
    <p className="text-[10px] text-slate-400" role="status">{notice} {!cloudScope&&'Cloud sync unavailable for this unverified instrument/source identity.'}</p>
  </section>;
}
