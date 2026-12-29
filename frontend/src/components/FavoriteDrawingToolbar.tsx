import React,{useEffect,useRef,useState} from 'react';
import {Grip,Star,X} from 'lucide-react';
import type {IChartApi,ISeriesApi} from 'lightweight-charts';
import {ChartActionButton} from './ChartActionButton';
import type {DrawingTool} from './chartDrawingModel';

type FavoriteTool={id:DrawingTool;name:string};
type Prefs={ids:DrawingTool[];visible:boolean;x:number;y:number};
const KEY='algo_chart_favorite_tools_v1';
const initial:Prefs={ids:[],visible:true,x:.5,y:.04};
const clamp=(n:number)=>Math.max(0,Math.min(1,n));
function load(tools:FavoriteTool[]):Prefs{
  try{
    const p=JSON.parse(localStorage.getItem(KEY)??'null');
    if(!p||!Array.isArray(p.ids))return initial;
    return {ids:tools.map(t=>t.id).filter(id=>p.ids.includes(id)),visible:p.visible!==false,
      x:Number.isFinite(p.x)?clamp(p.x):initial.x,y:Number.isFinite(p.y)?clamp(p.y):initial.y};
  }catch{return initial;}
}
function save(p:Prefs){try{localStorage.setItem(KEY,JSON.stringify(p));}catch{}}
type Bounds={x:number;y:number;width:number;height:number};
export function FavoriteDrawingToolbar({chart,series,tools,active,disabled,onActivate,renderIcon}:{
  chart:IChartApi|null;series:ISeriesApi<'Candlestick'>|null;tools:FavoriteTool[];
  active:DrawingTool;disabled:boolean;onActivate:(t:DrawingTool)=>void;renderIcon:(t:DrawingTool)=>React.ReactNode;
}){
  const [prefs,setPrefs]=useState(()=>load(tools)),[menu,setMenu]=useState(false);
  const [bounds,setBounds]=useState<Bounds|null>(null),[size,setSize]=useState({width:0,height:0});
  const panel=useRef<HTMLDivElement>(null),drag=useRef<{id:number;dx:number;dy:number}|null>(null);
  const latest=useRef(prefs);latest.current=prefs;
  const update=(patch:Partial<Prefs>,persist=true)=>{const next={...latest.current,...patch};latest.current=next;setPrefs(next);if(persist)save(next);};
  useEffect(()=>{
    if(!chart||!series){setBounds(null);return;}
    const measure=()=>{
      try{
        const pane=series.getPane().getHTMLElement();if(!pane)return;
        const r=pane.getBoundingClientRect(),size=chart.paneSize(0),left=chart.priceScale('left',0).width();
        setBounds({x:r.left+left+5,y:r.top+5,width:Math.max(0,size.width-10),height:Math.max(0,size.height-10)});
      }catch{setBounds(null);}
    };
    const observer=new ResizeObserver(measure);
    try{observer.observe(chart.chartElement());const pane=series.getPane().getHTMLElement();if(pane)observer.observe(pane);}catch{observer.disconnect();setBounds(null);return;}
    window.addEventListener('resize',measure);measure();
    return()=>{observer.disconnect();window.removeEventListener('resize',measure);};
  },[chart,series]);
  useEffect(()=>{
    if(!panel.current)return;const el=panel.current;
    const measure=()=>setSize({width:el.offsetWidth,height:el.offsetHeight});
    const observer=new ResizeObserver(measure);observer.observe(el);measure();return()=>observer.disconnect();
  },[prefs.ids.length,prefs.visible,bounds?.width,bounds?.height]);
  const roomX=Math.max(0,(bounds?.width??0)-size.width),roomY=Math.max(0,(bounds?.height??0)-size.height);
  const move=(x:number,y:number,persist=true)=>{if(!bounds)return;update({x:roomX?clamp((x-bounds.x)/roomX):0,y:roomY?clamp((y-bounds.y)/roomY):0},persist);};
  const left=(bounds?.x??0)+roomX*prefs.x,top=(bounds?.y??0)+roomY*prefs.y;
  const current=tools.filter(t=>prefs.ids.includes(t.id));
  return <>
    <div className="relative shrink-0">
      <ChartActionButton type="button" aria-label="Manage favorite drawing tools" title="Favorite drawing tools" aria-expanded={menu} onActivate={()=>setMenu(v=>!v)} className="chart-favorite-toggle inline-flex items-center justify-center rounded-md w-8 h-8 text-amber-300 hover:bg-slate-800"><Star size={17} fill={current.length?'currentColor':'none'}/></ChartActionButton>
      {menu&&<div role="group" aria-label="Favorite drawing tools" className="absolute left-0 top-full z-50 w-52 max-h-[55dvh] overflow-auto rounded-lg border border-slate-700 bg-slate-900 shadow-xl p-2 text-xs text-slate-200">
        <div className="flex justify-between items-center mb-1"><strong>Favorite tools</strong><ChartActionButton type="button" aria-label="Close favorites menu" onActivate={()=>setMenu(false)}><X size={16}/></ChartActionButton></div>
        {tools.map(t=><label key={t.id} className="flex items-center gap-2 py-1.5"><input type="checkbox" checked={prefs.ids.includes(t.id)} onChange={()=>update({ids:prefs.ids.includes(t.id)?prefs.ids.filter(id=>id!==t.id):[...prefs.ids,t.id],visible:true})}/>{t.name}</label>)}
        <ChartActionButton type="button" onActivate={()=>update({visible:!prefs.visible})} disabled={!current.length} className="mt-1 w-full rounded border border-slate-700 px-2 py-1.5">{prefs.visible?'Hide floating favorites':'Show floating favorites'}</ChartActionButton>
      </div>}
    </div>
    {bounds&&prefs.visible&&current.length>0&&bounds.width>=100&&bounds.height>=45&&
      <div ref={panel} role="toolbar" aria-label="Floating favorite drawing tools" data-testid="floating-drawing-favorites"
        className="chart-favorite-panel fixed z-30 inline-flex flex-wrap items-center gap-0.5 rounded-lg border border-slate-600 bg-slate-900/95 p-1 shadow-lg"
        style={{left,top,maxWidth:bounds.width,maxHeight:bounds.height,visibility:size.width?'visible':'hidden'}}>
        <button type="button" aria-label="Move favorite drawing toolbar" title="Drag to move; arrow keys also move" className="grid place-items-center w-7 h-8 text-slate-400 cursor-grab active:cursor-grabbing touch-none"
          onPointerDown={e=>{if(e.button!==0)return;e.preventDefault();drag.current={id:e.pointerId,dx:e.clientX-left,dy:e.clientY-top};e.currentTarget.setPointerCapture(e.pointerId);}}
          onPointerMove={e=>{const d=drag.current;if(d?.id===e.pointerId)move(e.clientX-d.dx,e.clientY-d.dy,false);}}
          onPointerUp={e=>{if(drag.current?.id!==e.pointerId)return;drag.current=null;save(latest.current);if(e.currentTarget.hasPointerCapture(e.pointerId))e.currentTarget.releasePointerCapture(e.pointerId);}}
          onPointerCancel={()=>{drag.current=null;save(latest.current);}}
          onKeyDown={e=>{const keys:Record<string,[number,number]>={ArrowLeft:[-12,0],ArrowRight:[12,0],ArrowUp:[0,-12],ArrowDown:[0,12]};if(keys[e.key]){e.preventDefault();e.stopPropagation();move(left+keys[e.key][0],top+keys[e.key][1]);}}}><Grip size={18}/></button>
        {current.map(t=><ChartActionButton key={t.id} type="button" aria-label={'Favorite '+t.name} title={t.name} aria-pressed={active===t.id} onActivate={()=>onActivate(active===t.id?'cursor':t.id)} disabled={disabled} className={'grid place-items-center rounded w-8 h-8 text-slate-300 hover:bg-slate-700 '+(active===t.id?'bg-indigo-950 text-indigo-300':'')}>{renderIcon(t.id)}</ChartActionButton>)}
        <ChartActionButton type="button" aria-label="Hide favorite drawing toolbar" title="Hide floating favorites" onActivate={()=>update({visible:false})} className="grid place-items-center w-7 h-8 text-slate-400 hover:bg-slate-700 rounded"><X size={15}/></ChartActionButton>
      </div>}
  </>;
}
