import type { Time } from 'lightweight-charts';

export const DRAWING_TYPES = ['hline','vline','trendline','ray','rect','fib','text','marker'] as const;
export type DrawingType = typeof DRAWING_TYPES[number];
export type DrawingTool = 'cursor' | DrawingType;
export type DrawingTime = string | number;
export type DrawingAnchor = {time:DrawingTime;price:number};
export type DrawingStyle = {color:string;width:number;dash:'solid'|'dashed'|'dotted'};
export type ChartDrawing = {id:string;type:DrawingType;anchors:DrawingAnchor[];style:DrawingStyle;text?:string|null;locked:boolean;hidden:boolean};
export type DrawingScope = {instrument:string;basis:string;scope:string};
export const MAX_DRAWINGS=100, MAX_DOCUMENT_BYTES=32768, MAX_TEXT=160;
export const DEFAULT_DRAWING_STYLE:DrawingStyle={color:'#38bdf8',width:2,dash:'solid'};
export const DRAWING_LABEL:Record<DrawingType,string>={hline:'Horizontal level',vline:'Vertical level',trendline:'Trendline',ray:'Ray',rect:'Rectangle',fib:'Fibonacci',text:'Text note',marker:'Marker'};
export const anchorCount=(t:DrawingType)=>['trendline','ray','rect','fib'].includes(t)?2:1;
const dayPattern=/^\d{4}-\d{2}-\d{2}$/;
export function validTime(v:unknown):v is DrawingTime {
  if(typeof v==='number') return Number.isSafeInteger(v)&&v>=0&&v<=4102444800;
  if(typeof v!=='string'||!dayPattern.test(v))return false;
  const d=new Date(v+'T00:00:00Z');return Number.isFinite(d.getTime())&&d.toISOString().slice(0,10)===v;
}
export function normalizeTime(t:Time|undefined|null):DrawingTime|null {
  if(t==null)return null;
  const v=typeof t==='object'? [String(t.year).padStart(4,'0'),String(t.month).padStart(2,'0'),String(t.day).padStart(2,'0')].join('-'):t;
  return validTime(v)?v:null;
}
export function validAnchor(a:unknown):a is DrawingAnchor {
  if(!a||typeof a!=='object')return false;
  const {time,price}=a as DrawingAnchor;
  return validTime(time)&&typeof price==='number'&&Number.isFinite(price)&&price>0&&price<=1e12;
}
export function validDrawing(d:unknown):d is ChartDrawing {
  if(!d||typeof d!=='object')return false;const x=d as ChartDrawing;
  return typeof x.id==='string'&&/^[a-zA-Z0-9_-]{1,64}$/.test(x.id)&&DRAWING_TYPES.includes(x.type)&&
    Array.isArray(x.anchors)&&x.anchors.length===anchorCount(x.type)&&x.anchors.every(validAnchor)&&
    Boolean(x.style&&/^#[0-9a-fA-F]{6}$/.test(x.style.color)&&Number.isInteger(x.style.width)&&x.style.width>=1&&x.style.width<=4&&['solid','dashed','dotted'].includes(x.style.dash))&&
    typeof x.locked==='boolean'&&typeof x.hidden==='boolean'&&(x.text==null||typeof x.text==='string'&&x.text.length<=MAX_TEXT)&&
    (x.type!=='text'||!!x.text?.trim());
}
export function validateDrawings(value:unknown):ChartDrawing[]|null {
  if(!Array.isArray(value)||value.length>MAX_DRAWINGS||!value.every(validDrawing)||new Set(value.map(d=>d.id)).size!==value.length)return null;
  return new TextEncoder().encode(JSON.stringify(value)).length<=MAX_DOCUMENT_BYTES?value:null;
}
export const scopeKey=(s:DrawingScope)=>'algo_chart_drawings_v1:'+JSON.stringify([s.instrument,s.basis,s.scope]);
export function createDrawing(type:DrawingType,anchors:DrawingAnchor[],text?:string):ChartDrawing {
  return {id:globalThis.crypto?.randomUUID?.()??'d_'+Date.now().toString(36)+'_'+Math.random().toString(36).slice(2),type,anchors,style:{...DEFAULT_DRAWING_STYLE},text:type==='text'?(text?.trim()||'Note'):undefined,locked:false,hidden:false};
}
export type DrawingHistory={past:ChartDrawing[][];present:ChartDrawing[];future:ChartDrawing[][]};
export const emptyHistory=(present:ChartDrawing[]=[]):DrawingHistory=>({past:[],present,future:[]});
export type DrawingAction={type:'load';drawings:ChartDrawing[]}|{type:'replace';drawings:ChartDrawing[]}|{type:'add';drawing:ChartDrawing}|{type:'update';drawing:ChartDrawing}|{type:'delete';id:string}|{type:'undo'}|{type:'redo'};
/** Immutable history, bounded independently from saved document. Locked objects may only toggle visibility/lock. */
export function drawingReducer(h:DrawingHistory,a:DrawingAction):DrawingHistory {
  if(a.type==='load')return emptyHistory(validateDrawings(a.drawings)??[]);
  if(a.type==='undo'){if(!h.past.length)return h;return{past:h.past.slice(0,-1),present:h.past[h.past.length-1],future:[h.present,...h.future]};}
  if(a.type==='redo'){if(!h.future.length)return h;return{past:[...h.past,h.present],present:h.future[0],future:h.future.slice(1)};}
  let next:ChartDrawing[];
  if(a.type==='replace')next=a.drawings;
  else if(a.type==='add')next=[...h.present,a.drawing];
  else if(a.type==='delete')next=h.present.filter(d=>d.id!==a.id||d.locked);
  else {const old=h.present.find(d=>d.id===a.drawing.id);if(!old)return h;
    const v=a.drawing; const candidate=old.locked?{...old,locked:v.locked,hidden:v.hidden}:v;
    next=h.present.map(d=>d.id===v.id?candidate:d);}
  if(!validateDrawings(next)||JSON.stringify(next)===JSON.stringify(h.present))return h;
  return {past:[...h.past.slice(-39),h.present],present:next,future:[]};
}



