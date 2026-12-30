import React, { useEffect, useRef, useState } from 'react';
import { CrosshairMode, type IChartApi, type ISeriesApi, type Time } from 'lightweight-charts';
import { Check, Cloud, Lock, Unlock, MousePointer2, PanelLeftClose, PanelLeftOpen, PencilLine, Redo2, Trash2, Undo2 } from 'lucide-react';
import { DrawingPropertiesEditor } from './DrawingPropertiesEditor';
import { ChartActionButton } from './ChartActionButton';
import { canEditDrawing, DRAWING_COLORS } from './chartDrawingProperties';
import { FavoriteDrawingToolbar } from './FavoriteDrawingToolbar';
import { API_BASE, apiFetch } from '../api/client';
import { anchorCount, createDrawing, DRAWING_LABEL, drawingReducer, emptyHistory, MAX_DRAWINGS, MAX_PATH_POINTS, normalizeTime, sameDrawings, validateScopedDrawings, positionTool, visualPositionRatio, visualPriceText, validAnchor, validDrawingAnchors, sameAnchor, type ChartDrawing, type DrawingAction, type DrawingAnchor, type DrawingScope, type DrawingTool, type DrawingType, type DrawingTime } from './chartDrawingModel';
import { drawingPrimitive, hitDrawingPart } from './chartDrawingPrimitive';
import { loadLocalDrawings, saveLocalDrawings } from './chartDrawingScope';

const TOOLS=['hline','vline','trendline','rect','long_position','short_position','fib','path'] as const;
const toolName:Record<typeof TOOLS[number],string>={
  hline:'Horizontal line',vline:'Vertical line',trendline:'Trend line',rect:'Rectangle',
  long_position:'Long position',short_position:'Short position',fib:'Fibonacci',path:'Path',
};
const iconButton='inline-flex shrink-0 items-center justify-center rounded-md w-9 h-10 sm:w-8 sm:h-8 text-slate-300 hover:bg-slate-800 transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400 disabled:opacity-35 disabled:cursor-not-allowed';
type Point={x:number;y:number};
type Gesture={id:number;start:Point;anchor:DrawingAnchor|null;tool:DrawingTool;original:ChartDrawing|null;handle:number|null;moved:boolean;candidate:ChartDrawing|null};
type CloudDocument={schema_version:1;scope:DrawingScope;revision:number;drawings:ChartDrawing[]};
const cloudUrl=(s:DrawingScope)=>API_BASE+'/market/chart-drawings?'+new URLSearchParams({instrument:s.instrument,basis:s.basis,scope:s.scope});
function validCloud(d:unknown,scope:DrawingScope):d is CloudDocument {
  if(!d||typeof d!=='object')return false;
  const v=d as CloudDocument;return v.schema_version===1&&Number.isSafeInteger(v.revision)&&v.revision>=0&&v.scope?.instrument===scope.instrument&&v.scope.basis===scope.basis&&v.scope.scope===scope.scope&&validateScopedDrawings(v.drawings,scope)!==null;
}
function ToolIcon({tool}:{tool:typeof TOOLS[number]}){
  return <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {tool==='hline'&&<><path d="M3 12h18"/><circle cx="12" cy="12" r="2" fill="#0f172a"/></>}
    {tool==='vline'&&<><path d="M12 3v18"/><circle cx="12" cy="12" r="2" fill="#0f172a"/></>}
    {tool==='trendline'&&<><path d="m4 20 16-16" strokeWidth="2"/><circle cx="4" cy="20" r="2.1" fill="#0f172a"/><circle cx="20" cy="4" r="2.1" fill="#0f172a"/></>}
    {tool==='rect'&&<><rect x="4" y="5" width="16" height="14" rx="1"/><circle cx="4" cy="5" r="1.8" fill="#0f172a"/><circle cx="20" cy="19" r="1.8" fill="#0f172a"/></>}
    {tool==='path'&&<><path d="M3 18 9 6l6 9 6-10"/><circle cx="3" cy="18" r="1.7" fill="#0f172a"/><circle cx="9" cy="6" r="1.7" fill="#0f172a"/><circle cx="15" cy="15" r="1.7" fill="#0f172a"/><circle cx="21" cy="5" r="1.7" fill="#0f172a"/></>}
    {tool==='fib'&&<><path d="M4 4h16M4 9h16M4 13h16M4 20h16"/><path d="m4 20 16-16" strokeDasharray="2 3" opacity=".7"/></>}
    {positionTool(tool)&&<><path d="M4 12h16"/><rect x="4" y="4" width="16" height="8" fill={tool==='long_position'?'#10b981':'#f43f5e'} fillOpacity=".25" stroke={tool==='long_position'?'#34d399':'#fb7185'}/><rect x="4" y="12" width="16" height="8" fill={tool==='long_position'?'#f43f5e':'#10b981'} fillOpacity=".25" stroke={tool==='long_position'?'#fb7185':'#34d399'}/><path d={tool==='long_position'?'m10 10 2-3 2 3':'m10 14 2 3 2-3'}/></>}
  </svg>;
}
const roundPrice=(p:number)=>Math.round(p*10000)/10000;
const distance=(a:Point,b:Point)=>Math.hypot(a.x-b.x,a.y-b.y);
function anchorAt(chart:IChartApi,series:ISeriesApi<'Candlestick'>,point:Point,scope:DrawingScope):DrawingAnchor|null {
  // Native time scale contains both observed candles and explicitly generated
  // calendar-only whitespace. Neither price values nor logical indices are
  // saved for a future time; the anchor stores the chosen exact timestamp.
  const scale=chart.timeScale(),logical=scale.coordinateToLogical(point.x);
  if(logical===null)return null;
  const coord=scale.logicalToCoordinate(Math.round(logical) as Parameters<typeof scale.logicalToCoordinate>[0]);
  const time=normalizeTime(coord===null?null:scale.coordinateToTime(coord)),price=series.coordinateToPrice(point.y);
  if(time===null||((typeof time==='string')!==(scope.scope==='1D'||scope.scope==='1W'))||price===null)return null;
  const anchor={time,price:roundPrice(price)};
  return validAnchor(anchor)?anchor:null;
}
function previewDrawing(type:DrawingType,anchors:DrawingAnchor[]):ChartDrawing|null {
  if(!validDrawingAnchors(type,anchors))return null;
  if(anchors.length===2){
    const [a,b]=anchors;
    if(a.time===b.time&&a.price===b.price)return null;
    if((type==='rect'||type==='fib')&&(a.time===b.time||a.price===b.price))return null;
  }
  // A transient preview never acquires a persistent id or touches local storage.
  return {id:'preview-drawing',type,anchors,style:{color:'#38bdf8',width:2,dash:'solid'},text:null,locked:false,hidden:false};
}
/** Pending vertices remain rendered until Finish/Escape; a hover adds only a
 * temporary trailing segment (never an extra persisted endpoint). */
function pathPreview(points:DrawingAnchor[],hover:DrawingAnchor|null=null):ChartDrawing|null {
  const last=points[points.length-1];
  const anchors=hover&&points.length<MAX_PATH_POINTS&&(!last||!sameAnchor(last,hover))?[...points,hover]:points;
  return previewDrawing('path',anchors);
}
/** Actual entry point is chosen by the user; the initial visual risk/reward uses
 * the visible price scale, and may be resized freely by its three handles. */
function initialPosition(type:DrawingType,entry:DrawingAnchor,start:Point,end:Point,chart:IChartApi,series:ISeriesApi<'Candlestick'>,scope:DrawingScope):ChartDrawing|null {
  const {width,height}=chart.paneSize(0), sign=type==='long_position'?1:-1;
  const endIsDrag=distance(start,end)>5;
  // Select a later observed or calendar-only chart time. No future price is fabricated.
  const originalX=chart.timeScale().timeToCoordinate(entry.time as Time)??start.x;
  const targetX=endIsDrag&&end.x>originalX+4?end.x:Math.min(width-2,originalX+Math.max(36,width*.15));
  const targetAnchor=anchorAt(chart,series,{x:targetX,y:start.y},scope);
  const startIndex=chart.timeScale().coordinateToLogical(originalX);
  const scale=chart.timeScale();
  const nextX=startIndex===null?null:scale.logicalToCoordinate((Math.round(startIndex)+1) as Parameters<typeof scale.logicalToCoordinate>[0]);
  const nextTime=normalizeTime(nextX===null?null:scale.coordinateToTime(nextX));
  const targetTime=targetAnchor&&targetAnchor.time>entry.time?targetAnchor.time:nextTime;
  if(targetTime===null||typeof targetTime!==typeof entry.time||targetTime<=entry.time)return null;
  const rangePrice=series.coordinateToPrice(Math.max(0,start.y-height*.18));
  const draggedPrice=series.coordinateToPrice(end.y);
  const defaultRisk=Math.max(entry.price*.0005,(rangePrice===null?entry.price*.01:Math.abs(rangePrice-entry.price))*.5);
  const targetDelta=endIsDrag&&draggedPrice!==null&&(draggedPrice-entry.price)*sign>0?Math.abs(draggedPrice-entry.price):defaultRisk*2;
  const riskDelta=endIsDrag&&draggedPrice!==null&&(draggedPrice-entry.price)*sign<0?Math.abs(draggedPrice-entry.price):targetDelta*.5;
  const stop={time:entry.time,price:roundPrice(entry.price-sign*riskDelta)},target={time:targetTime,price:roundPrice(entry.price+sign*targetDelta)};
  // When dragging toward the risk side, the target is two risk units on the reward side.
  if(endIsDrag&&draggedPrice!==null&&(draggedPrice-entry.price)*sign<0)target.price=roundPrice(entry.price+sign*riskDelta*2);
  return previewDrawing(type,[entry,stop,target]);
}
function moveDrawing(d:ChartDrawing,idx:number|null,start:Point,end:Point,chart:IChartApi,series:ISeriesApi<'Candlestick'>,scope:DrawingScope):ChartDrawing|null {
  if(d.locked)return null;
  const current=anchorAt(chart,series,end,scope),price=series.coordinateToPrice(end.y);
  let anchors=d.anchors.map(a=>({...a}));
  if(idx!==null){
    // A rectangle has four visual corners; opposite axes belong to opposite anchors.
    if(d.type==='rect'&&idx>=2){if(!current)return null;const ti=idx===2?0:1,pi=1-ti;anchors[ti].time=current.time;anchors[pi].price=current.price;}
    else if(!anchors[idx])return null;
    else if(d.type==='hline'){if(price===null)return null;anchors[idx].price=roundPrice(price);}
    else if(d.type==='vline'){if(!current)return null;anchors[idx].time=current.time;}
    else if(positionTool(d.type)&&idx===1){if(price===null)return null;anchors[idx].price=roundPrice(price);}
    else {if(!current)return null;anchors[idx]=current;}
  }else{
    const dx=end.x-start.x,dy=end.y-start.y;
    // Map every original anchor through the same current chart transform;
    // no pixel geometry is persisted. Pan, zoom and resize cannot change time/price.
    for(let i=0;i<anchors.length;i++){
      const original=d.anchors[i],x=chart.timeScale().timeToCoordinate(original.time as Time),y=series.priceToCoordinate(original.price);
      if(d.type==='hline'){
        if(y===null)return null;const v=series.coordinateToPrice(y+dy);if(v===null)return null;anchors[i].price=roundPrice(v);continue;
      }
      if(d.type==='vline'){
        if(x===null)return null;const a=anchorAt(chart,series,{x:x+dx,y:y??end.y},scope);if(!a)return null;anchors[i].time=a.time;continue;
      }
      if(x===null||y===null)return null;
      const a=anchorAt(chart,series,{x:x+dx,y:y+dy},scope);if(!a)return null;
      anchors[i]=a;
    }
  }
  if(!validDrawingAnchors(d.type,anchors))return null;
  return {...d,anchors};
}

export function ChartDrawingWorkspace({scope,cloudScope,chart,series,showTools=true,onToggleTools}:{
  scope:DrawingScope;cloudScope:DrawingScope|null;chart:IChartApi|null;series:ISeriesApi<'Candlestick'>|null;showTools?:boolean;onToggleTools?:()=>void;
}){
  // Parent keys this component by scopeKey; a change never saves old marks under
  // a different instrument/timeframe/source. Legacy types still validate/load.
  const [history,setHistory]=useState(()=>emptyHistory(loadLocalDrawings(scope)));
  const historyRef=useRef(history);
  const [tool,setToolState]=useState<DrawingTool>('cursor'),toolRef=useRef<DrawingTool>('cursor');
  const [selected,setSelectedState]=useState<string|null>(null),selectedRef=useRef<string|null>(null);
  const pending=useRef<DrawingAnchor[]>([]);
  const [pathPointCount,setPathPointCount]=useState(0),pathClick=useRef<{at:number;point:Point}|null>(null);
  const guide=useRef<DrawingAnchor|null>(null),guideMode=useRef<((active:boolean)=>void)|null>(null);
  const ghost=useRef<ChartDrawing|null>(null),gesture=useRef<Gesture|null>(null);
  const [notice,setNotice]=useState('Drawings saved on this device.');
  const [quickColor,setQuickColor]=useState(false);
  const [floatingBounds,setFloatingBounds]=useState<{right:number;top:number;width:number}|null>(null);
  // Measure the native plot, not selection-dependent controls. The edit
  // toolbar floats over the plot and never resizes it during a gesture.
  useEffect(()=>{
    if(!chart||!series){setFloatingBounds(null);return;}
    let pane:HTMLElement|null=null;
    try{pane=series.getPane().getHTMLElement();}catch{return;}
    if(!pane)return;
    const measure=()=>{
      try{
        const r=pane!.getBoundingClientRect(),size=chart.paneSize(0),left=chart.priceScale('left',0).width();
        const next={right:r.left+left+size.width-8,top:r.top+8,width:Math.max(0,size.width-16)};
        setFloatingBounds(old=>old&&old.right===next.right&&old.top===next.top&&old.width===next.width?old:next);
      }catch{setFloatingBounds(null);}
    };
    const observer=new ResizeObserver(measure);observer.observe(chart.chartElement());observer.observe(pane);
    window.addEventListener('resize',measure);window.addEventListener('scroll',measure,true);
    measure();
    return()=>{observer.disconnect();window.removeEventListener('resize',measure);window.removeEventListener('scroll',measure,true);};
  },[chart,series]);
  const [cloudOpen,setCloudOpen]=useState(false),[cloudBusy,setCloudBusy]=useState(false),cloudBusyRef=useRef(false);
  const [cloudRevision,setCloudRevision]=useState<number|null>(null);
  const [editingDrawing,setEditingDrawing]=useState<ChartDrawing|null>(null),editingRef=useRef<ChartDrawing|null>(null);
  const editButtonRef=useRef<HTMLButtonElement|null>(null);
  const collapseToolsRef=useRef<HTMLButtonElement|null>(null),restoreToolsRef=useRef<HTMLButtonElement|null>(null),focusRailToggle=useRef(false);
  const toggleTools=()=>{if(onToggleTools){focusRailToggle.current=true;onToggleTools();}};
  useEffect(()=>{
    if(focusRailToggle.current){
      focusRailToggle.current=false;
      (showTools?collapseToolsRef.current:restoreToolsRef.current)?.focus({preventScroll:true});
    }
  },[showTools]);
  const cloudAbort=useRef<AbortController|null>(null),toolbar=useRef<HTMLElement|null>(null);
  const primitiveRef=useRef<ReturnType<typeof drawingPrimitive>|null>(null);
  const configureInteraction=useRef<((lock:boolean)=>void)|null>(null);
  const releaseGesture=useRef<(()=>void)|null>(null);
  const selectedDrawing=history.present.find(d=>d.id===selected)??null;
  useEffect(()=>setQuickColor(false),[selected]);
  const redraw=()=>primitiveRef.current?.setState(historyRef.current.present,selectedRef.current,pending.current,ghost.current,guide.current);
  const choose=(id:string|null)=>{if(!id){guide.current=null;guideMode.current?.(false);}selectedRef.current=id;setSelectedState(id);redraw();};
  const apply=(action:DrawingAction)=>{
    const next=drawingReducer(historyRef.current,action);
    if(next===historyRef.current||!validateScopedDrawings(next.present,scope))return false;
    historyRef.current=next;setHistory(next);redraw();
    setNotice(saveLocalDrawings(scope,next.present)?'Saved on this device.':'Device storage unavailable. Cloud sync is optional.');
    return true;
  };
  const clearGesture=()=>{releaseGesture.current?.();gesture.current=null;ghost.current=null;guide.current=null;guideMode.current?.(false);pending.current=[];pathClick.current=null;setPathPointCount(0);redraw();};
  const setTool=(next:DrawingTool)=>{clearGesture();toolRef.current=next;setToolState(next);configureInteraction.current?.(false);};
  const arm=(next:DrawingTool)=>{choose(null);setTool(next);setNotice(next==='cursor'?'Cursor: pan chart freely, select a drawing to drag or resize.':next==='path'?'Click or tap successive points. Double-click the last point, press Enter or Finish path. Escape cancels.':(anchorCount(next)===1?'Click or drag on the chart to place.':positionTool(next)?'Click entry or drag right to set initial risk/reward.':'Drag from start to end, or click two anchors.'));};
  const resetTool=()=>setTool('cursor');
  useEffect(()=>{if(!showTools)resetTool();},[showTools]);
  const openProperties=(id:string)=>{
    if(editingRef.current||cloudBusyRef.current)return;
    const drawing=historyRef.current.present.find(d=>d.id===id);
    if(!drawing||!canEditDrawing(drawing.type)||drawing.hidden)return;
    if(drawing.locked){setNotice('This saved drawing is locked.');return;}
    resetTool();choose(id);setCloudOpen(false);editingRef.current=drawing;setEditingDrawing(drawing);
  };
  const closeProperties=()=>{
    editingRef.current=null;setEditingDrawing(null);
    requestAnimationFrame(()=>{if(editButtonRef.current?.isConnected)editButtonRef.current.focus({preventScroll:true});});
  };
  const applyProperties=(drawing:ChartDrawing):string|null=>{
    const original=editingRef.current,current=historyRef.current.present.find(d=>d.id===drawing.id);
    if(!original||!current||current.locked||current.hidden||!sameDrawings([original],[current]))return 'Drawing changed while editing. Cancel and reopen it.';
    if(sameDrawings([current],[drawing])){closeProperties();setNotice('Drawing unchanged.');return null;}
    if(!apply({type:'update',drawing}))return 'Properties could not be saved. Check the values and drawing limits.';
    closeProperties();return null;
  };
  const undo=()=>{resetTool();choose(null);apply({type:'undo'});};
  const redo=()=>{resetTool();choose(null);apply({type:'redo'});};
  const deleteSelected=()=>{const id=selectedRef.current;if(!id)return;const drawing=historyRef.current.present.find(d=>d.id===id);if(drawing?.locked){setNotice('This saved drawing is locked.');return;}resetTool();if(apply({type:'delete',id}))choose(null);};
  const commitNew=(d:ChartDrawing):boolean=>{
    if(historyRef.current.present.length>=MAX_DRAWINGS){setNotice('100 drawing limit reached. Delete a drawing first.');return false;}
    const drawing=createDrawing(d.type,d.anchors,d.text??undefined);
    if(apply({type:'add',drawing})){resetTool();choose(drawing.id);return true;}
    setNotice('Drawing could not be saved. Check the chart and document size.');return false;
  };
  const finishPath=():boolean=>{
    if(toolRef.current!=='path')return false;
    const completed=previewDrawing('path',pending.current);
    if(!completed){setNotice('Place at least two different path points first.');return false;}
    return commitNew(completed);
  };
  const actionRef=useRef({apply,choose,resetTool,commitNew,finishPath,undo,redo,deleteSelected,openProperties});
  actionRef.current={apply,choose,resetTool,commitNew,finishPath,undo,redo,deleteSelected,openProperties};
  useEffect(()=>()=>cloudAbort.current?.abort(),[]);
  useEffect(()=>{
    if(!chart||!series)return;
    let pane:HTMLElement|null;
    try{pane=series.getPane().getHTMLElement();}catch{return;}
    if(!pane||!pane.isConnected)return;
    const bounds=()=>{const rect=pane!.getBoundingClientRect(),left=chart.priceScale('left',0).width(),size=chart.paneSize(0);return{rect,left,size};};
    const toPoint=(e:MouseEvent,clamp=false):Point|null=>{
      const {rect,left,size}=bounds();let x=e.clientX-rect.left-left,y=e.clientY-rect.top;
      if(clamp){x=Math.max(0,Math.min(size.width-1,x));y=Math.max(0,Math.min(size.height-1,y));}
      return x>=0&&y>=0&&x<size.width&&y<size.height?{x,y}:null;
    };
    const originalScroll=structuredClone(chart.options().handleScroll),oldScroll=typeof originalScroll==='boolean'?{mouseWheel:originalScroll,pressedMouseMove:originalScroll,horzTouchDrag:originalScroll,vertTouchDrag:originalScroll}:originalScroll,oldTouch=pane.style.touchAction,oldCursor=pane.style.cursor,oldOutline=pane.style.outline,oldIndex=pane.getAttribute('tabindex');let interactionLocked=false;
    const chartRoot=chart.chartElement(),touchIds=new Set<number>();let touchNavigation=false;
    let lastDrawingClick:{id:string;at:number;point:Point}|null=null,pathFinishedClick:{at:number;point:Point}|null=null;
    // Chart scale/scroll stay available while a tool is armed. Only a captured
    // drawing drag suppresses plot pan; axes and wheel/pinch remain native.
    // Guard only this chart's modified wheel gesture (browser zoom shortcut).
    const guardWheel=(e:WheelEvent)=>{if((e.ctrlKey||e.metaKey)&&e.cancelable)e.preventDefault();};
    chartRoot.addEventListener('wheel',guardWheel,{capture:true,passive:false});
    // Lightweight Charts pane element may be a table row: touch-action does
    // not apply to table rows. Set it on the actual plot canvas/host as well.
    const plotCanvases=[...pane.querySelectorAll('canvas')].sort((a,b)=>b.clientWidth*b.clientHeight-a.clientWidth*a.clientHeight);
    const largest=plotCanvases[0], touchNodes=largest?Array.from(new Set([largest,largest.parentElement,...plotCanvases.filter(c=>c.clientWidth===largest.clientWidth&&c.clientHeight===largest.clientHeight)])).filter((el):el is HTMLElement=>el instanceof HTMLElement):[];
    const touchStyles=touchNodes.map(el=>({el,previous:el.style.touchAction}));
    for(const {el} of touchStyles)el.style.touchAction='none';
    pane.tabIndex=0;
    pane.style.outline='none';
    const lock=(on:boolean)=>{
      if(interactionLocked!==on){interactionLocked=on;try{chart.applyOptions({handleScroll:on?{...structuredClone(oldScroll),pressedMouseMove:false,horzTouchDrag:false,vertTouchDrag:false}:structuredClone(oldScroll)});}catch{}}
      pane!.style.cursor=on||toolRef.current!=='cursor'?'crosshair':oldCursor;
      // Native chart consumes touch pan in cursor mode; disabling browser
      // page-level touch gestures over the plot allows direct handle drags.
      pane!.style.touchAction='none';
    };
    configureInteraction.current=lock;
    lock(false);
    const p=drawingPrimitive(chart,series,scope.instrument.startsWith('US:')||scope.instrument.startsWith('LOCAL:US:')?'US':'IN');series.attachPrimitive(p.primitive);primitiveRef.current=p;
    const update=()=>p.setState(historyRef.current.present,selectedRef.current,pending.current,ghost.current,guide.current);
    const previousCrosshair=chart.options().crosshair.mode;let guideActive=false;
    const showGuideMode=(on:boolean)=>{if(guideActive===on)return;guideActive=on;
      // One crosshair only: native cursor stays unchanged outside drawing precision mode.
      try{chart.clearCrosshairPosition();chart.applyOptions({crosshair:{mode:on?CrosshairMode.Hidden:previousCrosshair}});}catch{/* chart already disposed */}
    };
    guideMode.current=showGuideMode;
    const setGuide=(point:Point|null,render=true)=>{const next=point?anchorAt(chart,series,point,scope):null;const previous=guide.current;if(!next&&!previous||next&&previous&&sameAnchor(next,previous))return;guide.current=next;showGuideMode(!!next);if(render)update();};
    const consume=(e:PointerEvent)=>{if(e.cancelable)e.preventDefault();e.stopImmediatePropagation();};
    const finishCapture=()=>{
      const g=gesture.current;
      gesture.current=null;
      if(g){try{if(pane!.hasPointerCapture(g.id))pane!.releasePointerCapture(g.id);}catch{}}
      lock(false);
    };
    releaseGesture.current=finishCapture;
    const candidate=(g:Gesture,point:Point)=>{
      if(g.original)return moveDrawing(g.original,g.handle,g.start,point,chart,series,scope);
      if(g.tool==='cursor')return null;
      const a=anchorAt(chart,series,point,scope);
      if(g.tool==='path')return pathPreview(pending.current,a);
      if(anchorCount(g.tool)===1)return a?previewDrawing(g.tool,[a]):null;
      if(positionTool(g.tool))return g.anchor?initialPosition(g.tool,g.anchor,g.start,point,chart,series,scope):null;
      const first=pending.current[0]??g.anchor;
      return first&&a?previewDrawing(g.tool,[first,a]):null;
    };
    const down=(e:PointerEvent)=>{
      if(cloudBusyRef.current||editingRef.current||!pane!.isConnected)return;
      const point=toPoint(e);
      if(!point)return;
      if(e.pointerType==='touch'){
        touchIds.add(e.pointerId);
        // A second finger means navigation (native pinch), not two drawing
        // anchors. Discard only the unfinished preview, retain committed work.
        if(touchIds.size>1){touchNavigation=true;finishCapture();setGuide(null);ghost.current=toolRef.current==='path'?pathPreview(pending.current):null;update();return;}
        if(touchNavigation)return;
      }
      if(gesture.current){consume(e);return;}
      if(!e.isPrimary||e.button!==0)return;
      const active=toolRef.current;
      let original:ChartDrawing|null=null,handle:number|null=null;
      if(active==='cursor'){
        const hit=hitDrawingPart(historyRef.current.present,chart,series,point,selectedRef.current,e.pointerType==='touch');
        // Blank plot: native chart pan/zoom has priority. A previous selection
        // clears, but we never eat the native gesture.
        if(!hit){actionRef.current.choose(null);pane!.focus({preventScroll:true});return;}
        original=historyRef.current.present.find(d=>d.id===hit.id)??null;
        handle=hit.handle;actionRef.current.choose(hit.id);
        if(original?.locked){setGuide(point);setNotice('Saved drawing is locked.');return;}
      }
      const anchor=anchorAt(chart,series,point,scope);
      if(active!=='cursor'&&!anchor){consume(e);setNotice('Choose an observed or scheduled planning time within the chart calendar.');return;}
      setGuide(point);consume(e);lock(true);pane!.focus({preventScroll:true});
      const g:Gesture={id:e.pointerId,start:point,anchor,tool:active,original,handle,moved:false,candidate:null};
      gesture.current=g;try{pane!.setPointerCapture(e.pointerId);}catch{}
      if(!original){g.candidate=candidate(g,point);ghost.current=g.candidate;update();}
    };
    const move=(e:PointerEvent)=>{
      if(!pane!.isConnected||touchNavigation||editingRef.current)return;
      const g=gesture.current;
      if(g){
        consume(e);if(g.id!==e.pointerId)return;
        const point=toPoint(e,true);if(!point)return;
        setGuide(point,false);if(distance(g.start,point)>=4)g.moved=true;
        if(g.original&&!g.moved){update();return;}
        const next=candidate(g,point);
        if(next){g.candidate=next;ghost.current=next;}
        update();return;
      }
      const point=toPoint(e);
      if(toolRef.current==='cursor'){
        if(point){
          const hit=hitDrawingPart(historyRef.current.present,chart,series,point,selectedRef.current,e.pointerType==='touch');
          pane!.style.cursor=hit?'grab':oldCursor;
        }
        setGuide(selectedRef.current&&e.pointerType!=='touch'?point:null);return;
      }
      setGuide(point,false);const a=guide.current,t=toolRef.current;
      ghost.current=t==='path'?pathPreview(pending.current,a):a&&point?(anchorCount(t)===1?previewDrawing(t,[a]):pending.current.length?previewDrawing(t,[pending.current[0],a]):null):null;
      update();
    };
    const up=(e:PointerEvent)=>{
      if(touchNavigation)return;
      const g=gesture.current;if(!g||g.id!==e.pointerId)return;
      consume(e);const point=toPoint(e,true);
      if(point&&distance(g.start,point)>=4)g.moved=true;
      const last=g.moved&&point?candidate(g,point):g.candidate;
      finishCapture();ghost.current=null;
      if(g.original){setGuide(null);}
      if(g.original){
        if(g.moved&&(last??g.candidate)){lastDrawingClick=null;actionRef.current.apply({type:'update',drawing:(last??g.candidate)!});}
        else if(!g.moved&&point&&e.pointerType!=='touch'&&canEditDrawing(g.original.type)&&!g.original.locked){
          // Some browsers suppress native click/dblclick when a pointer is
          // captured. Two deliberate same-object taps still open the editor.
          const now=e.timeStamp,previous=lastDrawingClick;
          if(previous?.id===g.original.id&&now-previous.at<=500&&distance(previous.point,point)<=12){lastDrawingClick=null;actionRef.current.openProperties(g.original.id);}
          else lastDrawingClick={id:g.original.id,at:now,point};
        }else lastDrawingClick=null;
        update();return;
      }
      if(g.tool==='cursor'){update();return;}
      if(g.tool==='path'){
        if(g.moved){
          ghost.current=pathPreview(pending.current);update();return;
        }
        const anchor=g.anchor;
        if(!anchor){ghost.current=pathPreview(pending.current);update();return;}
        const prior=pathClick.current,now=e.timeStamp;
        // Some captured pointer sequences do not emit native dblclick. A
        // deliberate second mouse click at the same point finishes before it
        // can create a duplicate vertex (including small pointer jitter).
        const double=e.pointerType!=='touch'&&point&&prior&&now>=prior.at&&now-prior.at<=500&&distance(prior.point,point)<=6;
        if(double&&pending.current.length>=2){
          pathClick.current=null;
          if(actionRef.current.finishPath())pathFinishedClick={at:now,point:point!};
          else ghost.current=pathPreview(pending.current);
          update();return;
        }
        const previous=pending.current[pending.current.length-1];
        if(pending.current.length<MAX_PATH_POINTS&&(!previous||!sameAnchor(previous,anchor)))pending.current=[...pending.current,anchor];
        pathClick.current=point?{at:now,point}:null;
        // Touch browsers may move programmatic focus back to the document
        // after release. Give the plot keyboard ownership after that sequence.
        if(e.pointerType==='touch')requestAnimationFrame(()=>{if(pane!.isConnected&&toolRef.current==='path')pane!.focus({preventScroll:true});});
        setPathPointCount(pending.current.length);
        ghost.current=pathPreview(pending.current);
        setNotice(pending.current.length===MAX_PATH_POINTS?'64 point limit reached. Finish path or Escape to cancel.':pending.current.length+' path point'+(pending.current.length===1?'':'s')+'. Click to add, double-click or Finish path to save.');
        update();return;
      }
      if(anchorCount(g.tool)===2&&!positionTool(g.tool)&&!pending.current.length&&!g.moved){
        if(g.anchor){pending.current=[g.anchor];setNotice('First anchor placed. Click the second anchor, or Escape to cancel.');}
        update();return;
      }
      const next=last??g.candidate;
      if(next){actionRef.current.commitNew(next);}
      else setNotice(positionTool(g.tool)?'Choose a later chart time and valid risk/reward.':'Choose a valid second anchor on the chart timeline.');
      update();
    };
    const doubleClick=(e:MouseEvent)=>{
      if(editingRef.current||cloudBusyRef.current)return;
      const point=toPoint(e);if(!point)return;
      if(pathFinishedClick&&e.timeStamp>=pathFinishedClick.at&&e.timeStamp-pathFinishedClick.at<=500&&distance(pathFinishedClick.point,point)<=12){
        pathFinishedClick=null;e.preventDefault();e.stopImmediatePropagation();return;
      }
      if(toolRef.current==='path'){
        e.preventDefault();e.stopImmediatePropagation();actionRef.current.finishPath();return;
      }
      if(toolRef.current!=='cursor')return;
      const hit=hitDrawingPart(historyRef.current.present,chart,series,point,selectedRef.current);
      const drawing=hit&&historyRef.current.present.find(d=>d.id===hit.id);
      if(!drawing||!canEditDrawing(drawing.type)||drawing.locked||drawing.hidden)return;
      e.preventDefault();e.stopImmediatePropagation();lastDrawingClick=null;actionRef.current.openProperties(drawing.id);
    };
    const cancel=(e:PointerEvent)=>{if(gesture.current?.id!==e.pointerId)return;consume(e);finishCapture();setGuide(null);ghost.current=toolRef.current==='path'?pathPreview(pending.current):null;update();};
    const lost=(e:PointerEvent)=>{if(gesture.current?.id===e.pointerId){finishCapture();setGuide(null);ghost.current=toolRef.current==='path'?pathPreview(pending.current):null;update();}};
    const leave=()=>{if(!gesture.current){setGuide(null);ghost.current=toolRef.current==='path'?pathPreview(pending.current):null;update();}};
    // Capture event at window before pane listeners; defer clearing navigation
    // until the pointerup/cancel has traversed the chart so it cannot commit.
    const endTouch=(e:PointerEvent)=>{if(e.pointerType!=='touch')return;touchIds.delete(e.pointerId);if(touchIds.size===0&&touchNavigation)queueMicrotask(()=>{touchNavigation=false;});};
    window.addEventListener('pointerup',endTouch,true);window.addEventListener('pointercancel',endTouch,true);
    const key=(e:KeyboardEvent)=>{
      if(editingRef.current)return;
      const active=document.activeElement;
      const pathActive=toolRef.current==='path';
      // Pending Path mode belongs to the top chart even on mobile when a
      // consumed touch release leaves focus on body. Do not steal keys from
      // any different/nested modal, editable input, or inactive chart.
      const dialog=pathActive?pane!.closest('[role="dialog"][aria-modal="true"]'):null;
      const dialogs=dialog?[...document.querySelectorAll('[role="dialog"][aria-modal="true"]')].filter(el=>el.getClientRects().length>0&&!el.closest('[inert],[aria-hidden="true"]')):[];const top=dialogs[dialogs.length-1];
      const pathOwnsKey=!!dialog&&top===dialog&&(!active||active===document.body||dialog.contains(active));
      const localFocus=!!active&&(pane!.contains(active)||!!toolbar.current?.contains(active));
      if(!localFocus&&!(pathOwnsKey&&(e.key==='Escape'||e.key==='Enter')))return;
      if(active instanceof HTMLInputElement||active instanceof HTMLTextAreaElement||active instanceof HTMLSelectElement||active instanceof HTMLElement&&active.isContentEditable)return;
      if(e.key==='Enter'&&pathActive&&(!!active&&pane!.contains(active)||pathOwnsKey&&(!active||active===document.body||active===dialog))){e.preventDefault();e.stopImmediatePropagation();actionRef.current.finishPath();return;}
      if(e.key==='Escape'&&(toolRef.current!=='cursor'||gesture.current||selectedRef.current)){e.preventDefault();e.stopImmediatePropagation();actionRef.current.resetTool();actionRef.current.choose(null);setNotice('Drawing interaction cancelled.');return;}
      if((e.ctrlKey||e.metaKey)&&!e.altKey&&(e.key.toLowerCase()==='z'||e.key.toLowerCase()==='y')){e.preventDefault();e.stopImmediatePropagation();if(e.shiftKey||e.key.toLowerCase()==='y')actionRef.current.redo();else actionRef.current.undo();return;}
      if(!e.ctrlKey&&!e.metaKey&&(e.key==='Delete'||e.key==='Backspace')&&selectedRef.current){e.preventDefault();e.stopImmediatePropagation();actionRef.current.deleteSelected();}
    };
    // Capture before the native chart listener can start its mouse/touch pan.
    // Only drawing gestures are consumed; clicks/pans/zooms on blank cursor
    // plot stay native. Pointer capture lets a drag finish beyond the canvas.
    pane.addEventListener('pointerdown',down,true);pane.addEventListener('pointermove',move,true);
    pane.addEventListener('pointerup',up,true);pane.addEventListener('pointercancel',cancel,true);pane.addEventListener('dblclick',doubleClick,true);
    pane.addEventListener('lostpointercapture',lost,true);pane.addEventListener('pointerleave',leave,true);window.addEventListener('keydown',key,true);
    update();
    return()=>{finishCapture();showGuideMode(false);guide.current=null;guideMode.current=null;configureInteraction.current=null;releaseGesture.current=null;primitiveRef.current=null;
      if(oldIndex===null)pane!.removeAttribute('tabindex');else pane!.setAttribute('tabindex',oldIndex);
      pane!.style.touchAction=oldTouch;pane!.style.cursor=oldCursor;pane!.style.outline=oldOutline;for(const {el,previous} of touchStyles)el.style.touchAction=previous;
      if(interactionLocked){try{chart.applyOptions({handleScroll:oldScroll});}catch{}}
      chartRoot.removeEventListener('wheel',guardWheel,true);window.removeEventListener('pointerup',endTouch,true);window.removeEventListener('pointercancel',endTouch,true);
      pane!.removeEventListener('pointerdown',down,true);pane!.removeEventListener('pointermove',move,true);pane!.removeEventListener('pointerup',up,true);pane!.removeEventListener('pointercancel',cancel,true);pane!.removeEventListener('dblclick',doubleClick,true);pane!.removeEventListener('lostpointercapture',lost,true);pane!.removeEventListener('pointerleave',leave,true);window.removeEventListener('keydown',key,true);
      try{series.detachPrimitive(p.primitive);}catch{/* chart already removed */}
    };
  },[chart,series]);
  const sync=async(direction:'upload'|'download')=>{
    if(!cloudScope||cloudBusyRef.current||editingRef.current)return;
    // Sync is explicitly requested. No cloud reads or writes on chart opening,
    // pointer movement, or local save. CAS and a conflict prompt preserve both copies.
    resetTool();cloudBusyRef.current=true;setCloudBusy(true);
    const controller=new AbortController();cloudAbort.current=controller;
    try{
      const res=await apiFetch(cloudUrl(cloudScope),{signal:controller.signal});
      if(!res.ok)throw Error('Cloud sync unavailable ('+res.status+'). Local drawings unchanged.');
      const doc=await res.json();if(!validCloud(doc,cloudScope))throw Error('Cloud drawing scope or schema mismatch.');
      const local=historyRef.current.present;
      if(direction==='download'){
        if(!sameDrawings(local,doc.drawings)&&local.length&&!window.confirm('Replace the drawings on this device with the saved cloud copy? Undo can restore this device copy.'))return;
        apply({type:'replace',drawings:doc.drawings});choose(null);setCloudRevision(doc.revision);setNotice('Cloud copy downloaded (revision '+doc.revision+').');return;
      }
      if(sameDrawings(local,doc.drawings)){setCloudRevision(doc.revision);setNotice('Already in sync (revision '+doc.revision+').');return;}
      if(doc.revision!==cloudRevision&&doc.revision>0&&!window.confirm('The cloud has a different drawing copy. Uploading will replace that copy with the drawings on this device. Continue?')){setNotice('Cloud copy preserved. Your device copy is unchanged.');return;}
      const put=await apiFetch(cloudUrl(cloudScope),{method:'PUT',signal:controller.signal,headers:{'Content-Type':'application/json'},body:JSON.stringify({schema_version:1,base_revision:doc.revision,drawings:local})});
      if(put.status===409){setCloudRevision(null);throw Error('Cloud changed during sync. Both copies preserved. Retry deliberately.');}
      if(!put.ok)throw Error('Cloud upload unavailable ('+put.status+'). Local drawings unchanged.');
      const saved=await put.json();if(!validCloud(saved,cloudScope))throw Error('Cloud drawing response mismatch.');
      setCloudRevision(saved.revision);setNotice('Cloud copy uploaded (revision '+saved.revision+').');
    }catch(e){if(!controller.signal.aborted)setNotice((e as Error).message);}
    finally{cloudBusyRef.current=false;if(!controller.signal.aborted){setCloudBusy(false);setCloudOpen(false);}}
  };
  const isChartTime=(time:DrawingTime):boolean=>{
    if(!chart)return false;
    try{const scale=chart.timeScale();return scale.timeToIndex(time as Time,false)!==null;}catch{return false;}
  };
  const blocked=!chart||!series||cloudBusy||!!editingDrawing;
  return <section ref={toolbar} aria-label="Chart drawings" data-testid="chart-drawing-workspace" className="chart-drawing-workspace min-w-0 max-w-full flex flex-wrap items-center gap-x-3 gap-y-1">
    <div hidden={!showTools} className="chart-direct-tools flex items-center gap-0.5 flex-wrap" role="toolbar" aria-label="Drawing tools">
      {onToggleTools&&<ChartActionButton ref={collapseToolsRef} type="button" aria-label="Hide drawing toolbar" title="Collapse drawing toolbar (reclaim chart space)" aria-expanded={true} onActivate={toggleTools} className={iconButton+' chart-drawing-collapse border border-slate-700 bg-slate-900/80'}><PanelLeftClose size={17}/></ChartActionButton>}
      <button type="button" title="Cursor / select and pan" aria-label="Cursor / select and pan" aria-pressed={tool==='cursor'} disabled={blocked} className={iconButton+(tool==='cursor'?' bg-indigo-950 text-indigo-300 ring-1 ring-indigo-600':'')} onClick={()=>arm('cursor')}><MousePointer2 size={18}/></button>
      {TOOLS.map(t=><button type="button" key={t} title={toolName[t]} aria-label={toolName[t]} aria-pressed={tool===t} disabled={blocked} className={iconButton+(tool===t?' bg-indigo-950 text-indigo-300 ring-1 ring-indigo-600':'')} onClick={()=>arm(tool===t?'cursor':t)}><ToolIcon tool={t}/></button>)}
    </div>
    <div className="chart-drawing-controls flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1">
    <div className="chart-drawing-actions flex items-center gap-0.5 shrink-0">
      {tool==='path'&&<ChartActionButton type="button" aria-label="Finish path" title="Finish path (Enter or double-click the last point)" onActivate={()=>void finishPath()} disabled={blocked||pathPointCount<2} className="inline-flex shrink-0 items-center gap-1 rounded-md bg-indigo-600 hover:bg-indigo-500 text-white px-2 min-h-[40px] sm:min-h-[32px] text-xs font-semibold disabled:opacity-40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400"><Check size={15}/>Finish path</ChartActionButton>}
      {!showTools&&onToggleTools&&<ChartActionButton ref={restoreToolsRef} type="button" aria-label="Show drawing toolbar" title="Reopen drawing toolbar" aria-expanded={false} onActivate={toggleTools} className="chart-drawing-restore inline-flex shrink-0 items-center gap-1 rounded-md border border-slate-700 bg-slate-900/80 px-2 min-h-[32px] text-xs text-indigo-300 hover:bg-slate-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400"><PanelLeftOpen size={17}/><span>Draw tools</span></ChartActionButton>}
      <span aria-hidden="true" className="chart-drawing-divider h-5 border-l border-slate-700 mx-1"/>
      <button type="button" title="Undo (Ctrl+Z)" aria-label="Undo" className={iconButton} disabled={!history.past.length||blocked} onClick={undo}><Undo2 size={18}/></button>
      <button type="button" title="Redo (Ctrl+Shift+Z or Ctrl+Y)" aria-label="Redo" className={iconButton} disabled={!history.future.length||blocked} onClick={redo}><Redo2 size={18}/></button>
      <button type="button" title="Delete selected drawing (Delete)" aria-label="Delete drawing" className={iconButton+' text-rose-300'} disabled={!selectedDrawing||selectedDrawing.locked||blocked} onClick={deleteSelected}><Trash2 size={17}/></button>
      {cloudScope&&<button type="button" title="Cloud Sync: manually upload or download drawings" aria-label="Cloud Sync" aria-expanded={cloudOpen} disabled={blocked} className={iconButton+' gap-1 !w-auto px-1.5'} onClick={()=>setCloudOpen(v=>!v)}><Cloud size={17}/><span className="text-[10px]">Sync</span></button>}
      <FavoriteDrawingToolbar chart={chart} series={series} tools={TOOLS.map(id=>({id,name:toolName[id]}))} active={tool} disabled={blocked} onActivate={arm} renderIcon={id=><ToolIcon tool={id as typeof TOOLS[number]}/>}/>
    </div>
    {cloudOpen&&<div className="chart-cloud-menu basis-full mt-1 flex flex-wrap gap-1 items-center text-xs text-slate-400">
      <button type="button" className="px-2 py-1.5 rounded border border-slate-700 text-slate-200 hover:bg-slate-800" onClick={()=>void sync('upload')} disabled={cloudBusy}>Upload this device</button>
      <button type="button" className="px-2 py-1.5 rounded border border-slate-700 text-slate-200 hover:bg-slate-800" onClick={()=>void sync('download')} disabled={cloudBusy}>Download to this device</button>
      <span>Explicit sync only. Local edits save automatically.</span>
    </div>}
    <div className="chart-drawing-status basis-full sm:basis-auto min-w-0 flex-1 flex items-center gap-2">
    <p className="min-w-0 flex-1 whitespace-nowrap overflow-x-auto text-[10px] text-slate-400" role="status" title={notice}>
      {selectedDrawing&&positionTool(selectedDrawing.type)?<span className="text-slate-300 mr-2" data-testid="drawing-risk-reward">R:R {visualPositionRatio(selectedDrawing)?.toFixed(2)} | Entry {visualPriceText(selectedDrawing.anchors[0].price)} | Stop {visualPriceText(selectedDrawing.anchors[1].price)} | Target {visualPriceText(selectedDrawing.anchors[2].price)} | Visual planning only</span>:
        selectedDrawing?DRAWING_LABEL[selectedDrawing.type]+(selectedDrawing.locked?' (locked)':' selected - drag body or handles. '):positionTool(tool)?<span className="text-amber-300 mr-2">Visual planning only. No order or trade is placed.</span>:null}
      {notice}
    </p>
    </div>
    </div>
    {selectedDrawing&&floatingBounds&&floatingBounds.width>=96&&<div
      role="toolbar" aria-label="Selected drawing controls" data-testid="selected-drawing-overlay"
      className="chart-selected-overlay fixed z-40 inline-flex items-center gap-1 rounded-lg border border-slate-600 bg-slate-900/95 p-1 shadow-lg"
      style={{left:floatingBounds.right,top:floatingBounds.top,maxWidth:floatingBounds.width,transform:'translateX(-100%)'}}>
    <span className="sr-only">{DRAWING_LABEL[selectedDrawing.type]} selected</span>
    {selectedDrawing?.type==='path'&&<ChartActionButton type="button" aria-label={selectedDrawing.locked?'Unlock path':'Lock path'} title={selectedDrawing.locked?'Unlock path for editing':'Lock path against changes'} aria-pressed={selectedDrawing.locked} disabled={blocked} onActivate={()=>{apply({type:'update',drawing:{...selectedDrawing,locked:!selectedDrawing.locked}});}} className="inline-flex shrink-0 items-center justify-center rounded-md border border-slate-700 w-10 h-10 text-slate-300 hover:bg-slate-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400">{selectedDrawing.locked?<Lock size={15}/>:<Unlock size={15}/>}</ChartActionButton>}
    {selectedDrawing&&canEditDrawing(selectedDrawing.type)&&!selectedDrawing.locked&&<div className="relative shrink-0"><ChartActionButton type="button" aria-label="Drawing color" title="Change drawing color" aria-expanded={quickColor} onActivate={()=>setQuickColor(v=>!v)} disabled={blocked} className="inline-flex items-center justify-center rounded-md border border-slate-700 w-10 h-10"><span className="w-4 h-4 rounded-full" style={{backgroundColor:selectedDrawing.style.color}}/></ChartActionButton>{quickColor&&<div role="group" aria-label="Quick drawing color" className="absolute right-0 top-full z-50 flex gap-1 bg-slate-900 border border-slate-700 shadow-lg rounded-md p-1">{DRAWING_COLORS.map(c=><ChartActionButton key={c.value} type="button" aria-label={"Quick "+c.name+" color"} title={c.name} onActivate={()=>{apply({type:"update",drawing:{...selectedDrawing,style:{...selectedDrawing.style,color:c.value}}});setQuickColor(false);}} className="w-9 h-9 grid place-items-center rounded hover:bg-slate-700"><span className="w-5 h-5 rounded-full" style={{backgroundColor:c.value}}/></ChartActionButton>)}</div>}</div>}
    {selectedDrawing&&canEditDrawing(selectedDrawing.type)&&!selectedDrawing.locked&&<ChartActionButton ref={editButtonRef} type="button" aria-label="Edit drawing properties" title="Edit exact coordinates and color (double-click the drawing)" disabled={blocked} onActivate={()=>openProperties(selectedDrawing.id)} className="inline-flex shrink-0 items-center justify-center rounded-md border border-slate-700 bg-slate-800/40 w-10 h-10 text-indigo-200 hover:bg-slate-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400 disabled:opacity-35"><PencilLine size={17}/></ChartActionButton>}
    </div>}
    {editingDrawing&&<DrawingPropertiesEditor key={editingDrawing.id} drawing={editingDrawing} scope={scope} isChartTime={isChartTime} onApply={applyProperties} onCancel={closeProperties}/>}
  </section>;
}