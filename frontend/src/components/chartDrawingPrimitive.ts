import type { IChartApi, ISeriesApi, ISeriesPrimitive, IPrimitivePaneRenderer, ISeriesPrimitiveAxisView, Time } from 'lightweight-charts';
import { axisBadge, axisPriceText } from './chartAxisBadges';
import { formatExchangeTime } from './chartTime';
import { positionTool, visualPositionRatio, visualPriceText, type ChartDrawing, type DrawingAnchor } from './chartDrawingModel';
type Point={x:number;y:number}; type Segment={a:Point;b:Point;color?:string;opacity?:number};
type Label={point:Point;text:string;color?:string;priority?:number;alternate?:string;maxWidth?:number;right?:boolean;center?:boolean};
type Shape={lines:Segment[];fill?:{x:number;y:number;w:number;h:number};labels?:Label[];zones?:{x:number;y:number;w:number;h:number;color:string}[];handles:Point[];handleIndices?:number[]};
const priceText=(price:number)=>price.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2});
const FIB_LEVELS=[0,.236,.382,.5,.618,.786,1,1.272,1.618];
type Mapper={x:(t:DrawingAnchor['time'])=>number|null;y:(p:number)=>number|null;width:number;height:number};
export function drawingShape(d:ChartDrawing,m:Mapper):Shape|null{
  if(d.hidden||!d.anchors.length)return null;
  const base:Shape={lines:[],handles:[]};
  if(d.type==='path'){
    const points=d.anchors.map(anchor=>{const x=m.x(anchor.time),y=m.y(anchor.price);return x==null||y==null?null:{x,y};});
    const handleIndices:number[]=[];
    points.forEach((point,index)=>{
      if(!point)return;
      base.handles.push(point);handleIndices.push(index);
      const previous=points[index-1];if(previous)base.lines.push({a:previous,b:point});
    });
    return base.handles.length?{...base,handleIndices}:null;
  }
  const [a,b]=d.anchors, x=m.x(a.time), y=m.y(a.price);
  if(d.type==='hline'){if(y==null)return null;return {...base,lines:[{a:{x:0,y},b:{x:m.width,y}}],handles:x==null?[]:[{x,y}],labels:[{point:{x:8,y:y-4},text:priceText(a.price),priority:2}]};}
  if(d.type==='vline'){if(x==null)return null;return {...base,lines:[{a:{x,y:0},b:{x,y:m.height}}],handles:y==null?[]:[{x,y}]};}
  if(x==null||y==null)return null;
  const p={x,y};
  if(d.type==='text')return {...base,handles:[p],labels:[{point:{x:x+6,y:y-5},text:d.text??''}]};
  if(d.type==='marker')return {...base,handles:[p],lines:[{a:{x:x-6,y:y-6},b:{x:x+6,y:y+6}},{a:{x:x-6,y:y+6},b:{x:x+6,y:y-6}}]};
  if(!b)return null;
  if(positionTool(d.type)){
    const ratio=visualPositionRatio(d),c=d.anchors[2];if(ratio===null||!c)return null;
    const targetX=m.x(c.time),targetY=m.y(c.price),stopY=m.y(b.price);
    if(targetX==null||targetY==null||stopY==null||targetX<=x)return null;
    const width=targetX-x;
    return {...base,handles:[p,{x:targetX,y:stopY},{x:targetX,y:targetY}],
      zones:[{x,y:Math.min(y,stopY),w:width,h:Math.abs(y-stopY),color:'#f43f5e'},
             {x,y:Math.min(y,targetY),w:width,h:Math.abs(y-targetY),color:'#10b981'}],
      lines:[{a:p,b:{x:targetX,y},color:d.style.color},{a:{x,y:stopY},b:{x:targetX,y:stopY},color:'#fb7185'},{a:{x,y:targetY},b:{x:targetX,y:targetY},color:'#34d399'}],
      labels:[{point:{x:x+width/2,y:y-3},text:(d.type==='long_position'?'Long':'Short')+' · '+visualPriceText(a.price)+' · '+ratio.toFixed(2)+' R',alternate:(d.type==='long_position'?'Long':'Short')+' · '+ratio.toFixed(2)+' R',center:true,maxWidth:width-8,color:d.style.color,priority:4},
        {point:{x:x+5,y:stopY-3},text:'Stop '+visualPriceText(b.price),alternate:'Stop',maxWidth:width-9,color:'#fb7185',priority:2},
        {point:{x:x+5,y:targetY-3},text:'Target '+visualPriceText(c.price),alternate:'Target',maxWidth:width-9,color:'#34d399',priority:2}]};
  }
  const x2=m.x(b.time),y2=m.y(b.price);
  if(x2==null||y2==null)return null;
  const q={x:x2,y:y2};base.handles=[p,q];
  if(d.type==='trendline')return {...base,lines:[{a:p,b:q}]};
  if(d.type==='ray'){
    const dx=q.x-p.x,dy=q.y-p.y;
    if(dx===0&&dy===0)return {...base,lines:[{a:p,b:q}]};
    // Extend from first anchor through second to the edge in its actual direction.
    const edgeX=dx>0?m.width:0, edgeY=dy>0?m.height:0;
    const t=dx===0?(edgeY-p.y)/dy:(edgeX-p.x)/dx;if(t<0)return null;
    const edge=dx===0?{x:p.x,y:edgeY}: {x:edgeX,y:p.y+dy*t};
    return {...base,lines:[{a:p,b:edge}]};
  }
  const left=Math.min(x,x2),right=Math.max(x,x2),top=Math.min(y,y2),bottom=Math.max(y,y2);
  if(d.type==='rect')return {...base,handles:[p,q,{x:p.x,y:q.y},{x:q.x,y:p.y}],fill:{x:left,y:top,w:right-left,h:bottom-top},lines:[
    {a:{x:left,y:top},b:{x:right,y:top}},{a:{x:right,y:top},b:{x:right,y:bottom}},
    {a:{x:right,y:bottom},b:{x:left,y:bottom}},{a:{x:left,y:bottom},b:{x:left,y:top}},
  ]};
  if(d.type==='fib') {
    base.labels=[];
    for(const level of FIB_LEVELS){
      const price=a.price+(b.price-a.price)*level; if(price<=0)continue;
      const lineY=m.y(price); if(lineY==null)continue;
      const key=level===0||level===1||level===.618, color=level===.618?'#fbbf24':d.style.color;
      base.lines.push({a:{x:left,y:lineY},b:{x:right,y:lineY},color,opacity:key?.95:.58});
      base.labels.push({point:{x:right+5,y:lineY},text:(level*100).toFixed(1)+'% '+priceText(price),alternate:(level*100).toFixed(1)+'%',color,priority:key?4:level===.5?3:1,right:true});
    }
  }
  return base;
}
type LabelBox={x:number;y:number;w:number;h:number};
function overlaps(a:LabelBox,b:LabelBox){return a.x<b.x+b.w+2&&a.x+a.w+2>b.x&&a.y<b.y+b.h+2&&a.y+a.h+2>b.y;}
/** Compact, collision-aware badges. Primary levels win; zooming in reveals
 * lower-priority ratios. Narrow positions use short labels, with their exact
 * entry/stop/target still in the selected-object toolbar. */
function drawLabel(ctx:CanvasRenderingContext2D,label:Label,d:ChartDrawing,m:Mapper,occupied:LabelBox[]){
  const p=label.point;
  if(p.y<-3||p.y>m.height+3||p.x<-12||p.x>m.width+12)return;
  const max=Math.min(m.width-8,label.maxWidth??m.width-8);
  if(max<22)return;
  let content=label.text,w=ctx.measureText(content).width+10;
  if(w>max&&label.alternate){content=label.alternate;w=ctx.measureText(content).width+10;}
  if(w>max)return;
  const h=17;
  let x=label.center?p.x-w/2:p.x;
  // Fib labels usually sit after the segment. Near the right axis, place
  // inside the segment instead; avoid overpainting the axis or clipping text.
  if(label.right&&x+w>m.width-3)x=p.x-w-10;
  x=Math.max(3,Math.min(m.width-w-3,x));
  const y=Math.max(2,Math.min(m.height-h-2,label.right?p.y-h/2:p.y-h));
  const box={x,y,w,h};if(occupied.some(other=>overlaps(box,other)))return;
  occupied.push(box);
  ctx.fillStyle='rgba(12, 19, 32, .92)';ctx.fillRect(x,y,w,h);
  ctx.fillStyle=label.color??d.style.color;ctx.textBaseline='middle';ctx.fillText(content,x+5,y+h/2+.25);
}
function distance(p:Point,s:Segment):number {
  const dx=s.b.x-s.a.x,dy=s.b.y-s.a.y,den=dx*dx+dy*dy;
  const t=den===0?0:Math.max(0,Math.min(1,((p.x-s.a.x)*dx+(p.y-s.a.y)*dy)/den));
  return Math.hypot(p.x-(s.a.x+t*dx),p.y-(s.a.y+t*dy));
}
function mapper(chart:IChartApi,series:ISeriesApi<'Candlestick'>,width:number,height:number):Mapper {
  return {width,height,x:t=>chart.timeScale().timeToCoordinate(t as Time),y:p=>series.priceToCoordinate(p)};
}
export type DrawingHit={id:string;handle:number|null};
export function hitDrawingPart(drawings:ChartDrawing[],chart:IChartApi,series:ISeriesApi<'Candlestick'>,point:Point,selected:string|null=null,touch=false):DrawingHit|null {
  const size=chart.paneSize(0),m=mapper(chart,series,size.width,size.height);
  if(point.x<0||point.y<0||point.x>size.width||point.y>size.height)return null;
  const radius=touch?19:10, stroke=touch?13:8;
  const ordered=[...drawings].reverse();
  // Selected handles take priority even when another shape overlaps.
  const chosen=ordered.find(d=>d.id===selected);
  if(chosen&&!chosen.locked){const shape=drawingShape(chosen,m);
    const distances=shape?.handles.map((h,i)=>({i,distance:Math.hypot(h.x-point.x,h.y-point.y)})).filter(h=>h.distance<=radius).sort((a,b)=>a.distance-b.distance)??[];
    const i=distances[0]?.i??-1;
    if(i>=0)return {id:chosen.id,handle:shape?.handleIndices?.[i]??i};}
  for(const d of ordered){
    const s=drawingShape(d,m);if(!s)continue;
    if(s.handles.some(h=>Math.hypot(h.x-point.x,h.y-point.y)<=radius)||s.lines.some(l=>distance(point,l)<stroke))return {id:d.id,handle:null};
    // Geometry and regions are authoritative hit targets. Label badges may
    // collapse/reposition with collisions; never intercept empty plot space.
    if([...(s.zones??[]),...(s.fill?[s.fill]:[])].some(z=>point.x>=z.x&&point.x<=z.x+z.w&&point.y>=z.y&&point.y<=z.y+z.h))return {id:d.id,handle:null};
  }
  return null;
}
export function hitDrawing(drawings:ChartDrawing[],chart:IChartApi,series:ISeriesApi<'Candlestick'>,point:Point):string|null {
  return hitDrawingPart(drawings,chart,series,point)?.id??null;
}
export function drawingPrimitive(chart:IChartApi,series:ISeriesApi<'Candlestick'>,market='IN') {
  let drawings:ChartDrawing[]=[],selected:string|null=null,pending:DrawingAnchor[]=[],preview:ChartDrawing|null=null,guide:DrawingAnchor|null=null,update:(()=>void)|undefined;
  let priceViews:ISeriesPrimitiveAxisView[]=[],timeViews:ISeriesPrimitiveAxisView[]=[];
  function updateBadges(){
    const visible=preview&&preview.id===selected?preview:drawings.find(d=>d.id===selected);
    const levels:{price:number;color:string}[]=[];
    if(visible&&!visible.hidden&&visible.type!=='vline'){
      const anchors=visible.anchors;
      // Keep a many-vertex Path usable: show end vertices, not 64 overlapping badges.
      const indexes=anchors.length>8?[0,anchors.length-1]:anchors.map((_,i)=>i);
      for(const i of indexes){const price=anchors[i].price;
        const color=positionTool(visible.type)&&i===1?'#f43f5e':positionTool(visible.type)&&i===2?'#10b981':visible.style.color;
        if(!levels.some(l=>l.price===price))levels.push({price,color});
      }
    }
    if(guide&&!levels.some(l=>l.price===guide!.price))levels.push({price:guide.price,color:'#334155'});
    priceViews=levels.map(l=>axisBadge(()=>series.priceToCoordinate(l.price),axisPriceText(l.price),l.color,()=>chart.paneSize(0).height));
    const cursor=guide;
    timeViews=cursor?[axisBadge(()=>chart.timeScale().timeToCoordinate(cursor.time as Time),formatExchangeTime(cursor.time as Time,market),'#334155',()=>chart.paneSize(0).width)]:[];
  }
  const renderer:IPrimitivePaneRenderer={draw(target){target.useMediaCoordinateSpace(({context:ctx,mediaSize})=>{
    const m=mapper(chart,series,mediaSize.width,mediaSize.height);
    ctx.save();ctx.beginPath();ctx.rect(0,0,mediaSize.width,mediaSize.height);ctx.clip();
    const visible=[...drawings.filter(d=>d.id!==preview?.id),...(preview?[preview]:[])];
    const labels:{label:Label;drawing:ChartDrawing}[]=[],handles:{shape:Shape;drawing:ChartDrawing}[]=[];
    for(const d of visible){
      const s=drawingShape(d,m);if(!s)continue;
      ctx.strokeStyle=d.style.color;ctx.fillStyle=d.style.color;ctx.lineWidth=d.style.width;
      ctx.setLineDash(d.id===preview?.id?[5,3]:d.style.dash==='dashed'?[6,4]:d.style.dash==='dotted'?[2,4]:[]);
      for(const zone of s.zones??[]){ctx.fillStyle=zone.color;ctx.globalAlpha=.14;ctx.fillRect(zone.x,zone.y,zone.w,zone.h);ctx.globalAlpha=1;}
      ctx.fillStyle=d.style.color;
      if(s.fill){ctx.globalAlpha=.09;ctx.fillRect(s.fill.x,s.fill.y,s.fill.w,s.fill.h);ctx.globalAlpha=1;}
      for(const l of s.lines){ctx.strokeStyle=l.color??d.style.color;ctx.globalAlpha=l.opacity??1;ctx.lineWidth=positionTool(d.type)?Math.max(2,d.style.width):d.style.width;ctx.beginPath();ctx.moveTo(l.a.x,l.a.y);ctx.lineTo(l.b.x,l.b.y);ctx.stroke();ctx.globalAlpha=1;}
      for(const label of s.labels??[])labels.push({label,drawing:d});
      if(selected===d.id)handles.push({shape:s,drawing:d});
    }
    ctx.setLineDash([]);ctx.font='500 11px system-ui, sans-serif';
    const occupied:LabelBox[]=[];
    labels.sort((a,b)=>Number(b.drawing.id===selected)-Number(a.drawing.id===selected)||(b.label.priority??0)-(a.label.priority??0));
    for(const {label,drawing} of labels)drawLabel(ctx,label,drawing,m,occupied);
    for(const {shape,drawing} of handles)for(const p of shape.handles){ctx.beginPath();ctx.arc(p.x,p.y,6,0,2*Math.PI);ctx.fillStyle=drawing.locked?'#94a3b8':'#0f172a';ctx.fill();ctx.strokeStyle='#e2e8f0';ctx.lineWidth=1.5;ctx.stroke();}
    for(const anchor of pending){const x=m.x(anchor.time),y=m.y(anchor.price);if(x!=null&&y!=null){ctx.strokeStyle='#f8fafc';ctx.lineWidth=2;ctx.beginPath();ctx.arc(x,y,5,0,2*Math.PI);ctx.stroke();}}
    if(guide){const x=m.x(guide.time),y=m.y(guide.price);
      if(x!=null&&y!=null&&x>=0&&x<=m.width&&y>=0&&y<=m.height){
        ctx.strokeStyle='#60a5fa';ctx.lineWidth=1;ctx.setLineDash([6,6]);ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,m.height);ctx.moveTo(0,y);ctx.lineTo(m.width,y);ctx.stroke();ctx.setLineDash([]);
        ctx.beginPath();ctx.arc(x,y,3,0,2*Math.PI);ctx.fillStyle='#60a5fa';ctx.fill();
      }
    }
    ctx.restore();
  });}};
  const view={zOrder:()=> 'top' as const,renderer:()=>renderer};
  const primitive:ISeriesPrimitive<Time>={paneViews:()=>[view],priceAxisViews:()=>priceViews,timeAxisViews:()=>timeViews,attached:p=>{update=p.requestUpdate;},detached:()=>{update=undefined;}};
  return {primitive,setState(next:ChartDrawing[],id:string|null,points:DrawingAnchor[],ghost:ChartDrawing|null=null,cursor:DrawingAnchor|null=null){drawings=next;selected=id;pending=points;preview=ghost;guide=cursor;updateBadges();update?.();}};
}
