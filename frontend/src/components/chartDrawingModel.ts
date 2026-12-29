import type { Time } from 'lightweight-charts';

export const DRAWING_TYPES = ['hline','vline','trendline','ray','rect','fib','text','marker','long_position','short_position','path'] as const;
export type DrawingType = typeof DRAWING_TYPES[number];
export type DrawingTool = 'cursor' | DrawingType;
export type DrawingTime = string | number;
export type DrawingAnchor = {time:DrawingTime;price:number};
export type DrawingStyle = {color:string;width:number;dash:'solid'|'dashed'|'dotted'};
export type ChartDrawing = {id:string;type:DrawingType;anchors:DrawingAnchor[];style:DrawingStyle;text?:string|null;locked:boolean;hidden:boolean};
export type DrawingScope = {instrument:string;basis:string;scope:string};
export const MAX_DRAWINGS=100, MAX_DOCUMENT_BYTES=32768, MAX_TEXT=160, MAX_PATH_POINTS=64;
export const DEFAULT_DRAWING_STYLE:DrawingStyle={color:'#38bdf8',width:2,dash:'solid'};
export const DRAWING_LABEL:Record<DrawingType,string>={hline:'Horizontal level',vline:'Vertical level',trendline:'Trendline',ray:'Ray',rect:'Rectangle',fib:'Fibonacci',text:'Text note',marker:'Marker',long_position:'Long position (visual)',short_position:'Short position (visual)',path:'Path'};
export const positionTool=(t:DrawingType|string)=>t==='long_position'||t==='short_position';
export const anchorCount=(t:DrawingType)=>positionTool(t)?3:['trendline','ray','rect','fib','path'].includes(t)?2:1;
export const positionAnchorName=(i:number)=>['Entry','Stop','Target'][i]??'Anchor';
export function validVisualPosition(type:DrawingType,anchors:DrawingAnchor[]):boolean {
  if(!positionTool(type))return true;
  if(anchors.length!==3||!anchors.every(validAnchor))return false;
  const [entry,stop,target]=anchors;
  if(typeof entry.time!==typeof target.time||target.time<=entry.time)return false;
  return type==='long_position'?stop.price<entry.price&&entry.price<target.price:target.price<entry.price&&entry.price<stop.price;
}
/** Preserve the exact numeric precision shown in a position editor/label. */
export function visualPriceText(price:number):string {
  const text=String(price);if(/[eE]/.test(text))return text;
  const [integer,fraction='']=text.split('.');
  return Number(integer).toLocaleString('en-IN')+'.'+fraction.padEnd(2,'0');
}
export function visualPositionRatio(d:ChartDrawing):number|null {
  if(!positionTool(d.type)||!validVisualPosition(d.type,d.anchors))return null;
  const [e,s,t]=d.anchors;return Math.abs(t.price-e.price)/Math.abs(e.price-s.price);
}
const dayPattern=/^\d{4}-\d{2}-\d{2}$/;
export function validTime(v:unknown):v is DrawingTime {
  if(typeof v==='number') return Number.isSafeInteger(v)&&v>=315532800&&v<=4102444800;
  if(typeof v!=='string'||!dayPattern.test(v)||v<'1980-01-01'||v>'2100-01-01')return false;
  const d=new Date(v+'T00:00:00Z');return Number.isFinite(d.getTime())&&d.toISOString().slice(0,10)===v;
}
export function normalizeTime(t:Time|undefined|null):DrawingTime|null {
  if(t==null)return null;
  const v=typeof t==='object'? [String(t.year).padStart(4,'0'),String(t.month).padStart(2,'0'),String(t.day).padStart(2,'0')].join('-'):t;
  return validTime(v)?v:null;
}
export function validAnchor(a:unknown):a is DrawingAnchor {
  if(!a||typeof a!=='object')return false;
  if(Object.keys(a).some(k=>!['time','price'].includes(k)))return false;
  const {time,price}=a as DrawingAnchor;
  return validTime(time)&&typeof price==='number'&&Number.isFinite(price)&&price>0&&price<=1e12;
}
export const sameAnchor=(a:DrawingAnchor,b:DrawingAnchor)=>a.time===b.time&&a.price===b.price;
export function validDrawingAnchors(type:DrawingType,anchors:unknown):anchors is DrawingAnchor[]{
  if(!Array.isArray(anchors))return false;
  if(type==='path'?(anchors.length<2||anchors.length>MAX_PATH_POINTS):anchors.length!==anchorCount(type))return false;
  if(!anchors.every(validAnchor))return false;
  if(type==='path')return anchors.length>=2&&anchors.length<=MAX_PATH_POINTS&&anchors.every((a,i)=>i===0||!sameAnchor(a,anchors[i-1]));
  return anchors.length===anchorCount(type)&&validVisualPosition(type,anchors);
}
export function validDrawing(d:unknown):d is ChartDrawing {
  if(!d||typeof d!=='object'||Object.keys(d).some(k=>!['id','type','anchors','style','text','locked','hidden'].includes(k)))return false;const x=d as ChartDrawing;
  return typeof x.id==='string'&&/^[a-zA-Z0-9_-]{1,64}$/.test(x.id)&&DRAWING_TYPES.includes(x.type)&&
    validDrawingAnchors(x.type,x.anchors)&&
    Boolean(x.style&&!Object.keys(x.style).some(k=>!['color','width','dash'].includes(k))&&/^#[0-9a-fA-F]{6}$/.test(x.style.color)&&Number.isInteger(x.style.width)&&x.style.width>=1&&x.style.width<=4&&['solid','dashed','dotted'].includes(x.style.dash))&&
    typeof x.locked==='boolean'&&typeof x.hidden==='boolean'&&(x.text==null||typeof x.text==='string'&&x.text.length<=MAX_TEXT&&!Array.from(x.text).some(c=>{const n=c.codePointAt(0)!;return n<32||n===127||n>=0xD800&&n<=0xDFFF;}))&&
    (x.type!=='text'||!!x.text?.trim());
}
export function validateDrawings(value:unknown):ChartDrawing[]|null {
  if(!Array.isArray(value)||value.length>MAX_DRAWINGS||!value.every(validDrawing)||new Set(value.map(d=>d.id)).size!==value.length)return null;
  // Canonical field ordering and explicit null avoid false cloud conflicts after
  // PostgreSQL JSON is serialized with sorted keys. The backend document also
  // has scope/revision/time fields; keep byte headroom for that envelope.
  const canonical=value.map(d=>({id:d.id,type:d.type,anchors:d.anchors.map(a=>({time:a.time,price:a.price})),style:{color:d.style.color,width:d.style.width,dash:d.style.dash},text:d.text??null,locked:d.locked,hidden:d.hidden}));
  return new TextEncoder().encode(JSON.stringify(canonical)).length<=MAX_DOCUMENT_BYTES-1024?canonical:null;
}
export function validateScopedDrawings(value:unknown,scope:DrawingScope):ChartDrawing[]|null {
  const drawings=validateDrawings(value);
  const daily=scope.scope==='1D'||scope.scope==='1W';
  return drawings&&drawings.every(d=>d.anchors.every(a=>(typeof a.time==='string')===daily))?drawings:null;
}
export function sameDrawings(a:ChartDrawing[],b:ChartDrawing[]):boolean {
  const left=validateDrawings(a),right=validateDrawings(b);
  return left!==null&&right!==null&&JSON.stringify(left)===JSON.stringify(right);
}
export function parseDrawingExport(value:unknown,scope:DrawingScope):ChartDrawing[]|null {
  if(!value||typeof value!=='object')return null;
  const doc=value as {schema_version?:unknown;scope?:DrawingScope;drawings?:unknown};
  if(Object.keys(doc).some(k=>!['schema_version','scope','drawings'].includes(k))||doc.schema_version!==1||
    !doc.scope||Object.keys(doc.scope).length!==3||doc.scope.instrument!==scope.instrument||doc.scope.basis!==scope.basis||doc.scope.scope!==scope.scope)return null;
  return validateScopedDrawings(doc.drawings,scope);
}
export const scopeKey=(s:DrawingScope)=>'algo_chart_drawings_v1:'+JSON.stringify([s.instrument,s.basis,s.scope]);
export function createDrawing(type:DrawingType,anchors:DrawingAnchor[],text?:string):ChartDrawing {
  return {id:globalThis.crypto?.randomUUID?.()??'d_'+Date.now().toString(36)+'_'+Math.random().toString(36).slice(2),type,anchors,style:{...DEFAULT_DRAWING_STYLE},text:type==='text'?(text?.trim()||'Note'):null,locked:false,hidden:false};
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
  const valid=validateDrawings(next);if(!valid||sameDrawings(valid,h.present))return h;
  next=valid;
  return {past:[...h.past.slice(-39),h.present],present:next,future:[]};
}
