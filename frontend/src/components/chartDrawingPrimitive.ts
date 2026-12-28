import type { IChartApi, ISeriesApi, ISeriesPrimitive, IPrimitivePaneRenderer, Time } from 'lightweight-charts';
import { positionTool, visualPositionRatio, type ChartDrawing, type DrawingAnchor } from './chartDrawingModel';
type Point={x:number;y:number}; type Segment={a:Point;b:Point};
type Shape={lines:Segment[];fill?:{x:number;y:number;w:number;h:number};labels?:{point:Point;text:string;color?:string}[];zones?:{x:number;y:number;w:number;h:number;color:string}[];handles:Point[]};
const FIB_LEVELS=[0,.236,.382,.5,.618,.786,1,1.272,1.618];
type Mapper={x:(t:DrawingAnchor['time'])=>number|null;y:(p:number)=>number|null;width:number;height:number};
export function drawingShape(d:ChartDrawing,m:Mapper):Shape|null{
  const [a,b]=d.anchors, x=m.x(a.time), y=m.y(a.price);
  const base:Shape={lines:[],handles:[]};
  if(d.hidden)return null;
  if(d.type==='hline'){if(y==null)return null;return {...base,lines:[{a:{x:0,y},b:{x:m.width,y}}],handles:x==null?[]:[{x,y}],labels:[{point:{x:6,y:y-4},text:a.price.toFixed(2)}]};}
  if(d.type==='vline'){if(x==null)return null;return {...base,lines:[{a:{x,y:0},b:{x,y:m.height}}],handles:y==null?[]:[{x,y}]};}
  if(x==null||y==null)return null;
  const p={x,y};
  if(d.type==='text')return {...base,handles:[p],labels:[{point:{x:x+6,y:y-5},text:d.text??''}]};
  if(d.type==='marker')return {...base,handles:[p],lines:[{a:{x:x-6,y:y-6},b:{x:x+6,y:y+6}},{a:{x:x-6,y:y+6},b:{x:x+6,y:y-6}}]};
  if(!b)return null;
  if(positionTool(d.type)){
    const ratio=visualPositionRatio(d),c=d.anchors[2];if(ratio===null||!c)return null;
    const targetX=m.x(c.time),targetY=m.y(c.price),stopY=m.y(b.price),stopX=m.x(b.time);
    if(targetX==null||targetY==null||stopY==null||targetX<=x)return null;
    const width=targetX-x;
    return {...base,handles:[p,{x:stopX??x,y:stopY},{x:targetX,y:targetY}],
      zones:[{x,y:Math.min(y,stopY),w:width,h:Math.abs(y-stopY),color:'#f43f5e'},
             {x,y:Math.min(y,targetY),w:width,h:Math.abs(y-targetY),color:'#10b981'}],
      lines:[{a:p,b:{x:targetX,y}},{a:{x,y:stopY},b:{x:targetX,y:stopY}},{a:{x,y:targetY},b:{x:targetX,y:targetY}}],
      labels:[{point:{x:x+4,y:y-4},text:(d.type==='long_position'?'Long':'Short')+' visual · Entry '+a.price.toFixed(2)+' · R:R '+ratio.toFixed(2)},
        {point:{x:x+4,y:stopY-4},text:'Stop '+b.price.toFixed(2),color:'#fb7185'},
        {point:{x:x+4,y:targetY-4},text:'Target '+c.price.toFixed(2),color:'#34d399'}]};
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
      base.lines.push({a:{x:left,y:lineY},b:{x:right,y:lineY}});
      base.labels.push({point:{x:right+4,y:lineY-3},text:(level*100).toFixed(1)+'% '+price.toFixed(2)});
    }
  }
  return base;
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
    if(i>=0)return {id:chosen.id,handle:i};}
  for(const d of ordered){
    const s=drawingShape(d,m);if(!s)continue;
    if(s.handles.some(h=>Math.hypot(h.x-point.x,h.y-point.y)<=radius)||s.lines.some(l=>distance(point,l)<stroke))return {id:d.id,handle:null};
    if(s.labels?.some(({point:p,text})=>point.x>=p.x-5&&point.x<=p.x+Math.min(250,text.length*7)&&Math.abs(point.y-p.y)<15))return {id:d.id,handle:null};
    if([...(s.zones??[]),...(s.fill?[s.fill]:[])].some(z=>point.x>=z.x&&point.x<=z.x+z.w&&point.y>=z.y&&point.y<=z.y+z.h))return {id:d.id,handle:null};
  }
  return null;
}
export function hitDrawing(drawings:ChartDrawing[],chart:IChartApi,series:ISeriesApi<'Candlestick'>,point:Point):string|null {
  return hitDrawingPart(drawings,chart,series,point)?.id??null;
}
export function drawingPrimitive(chart:IChartApi,series:ISeriesApi<'Candlestick'>) {
  let drawings:ChartDrawing[]=[],selected:string|null=null,pending:DrawingAnchor[]=[],preview:ChartDrawing|null=null,update:(()=>void)|undefined;
  const renderer:IPrimitivePaneRenderer={draw(target){target.useMediaCoordinateSpace(({context:ctx,mediaSize})=>{
    const m=mapper(chart,series,mediaSize.width,mediaSize.height);
    ctx.save();ctx.beginPath();ctx.rect(0,0,mediaSize.width,mediaSize.height);ctx.clip();
    for(const d of [...drawings.filter(d=>d.id!==preview?.id),...(preview?[preview]:[])]){
      const s=drawingShape(d,m);if(!s)continue;
      ctx.strokeStyle=d.style.color;ctx.fillStyle=d.style.color;ctx.lineWidth=d.style.width;
      ctx.setLineDash(d.id===preview?.id?[5,3]:d.style.dash==='dashed'?[6,4]:d.style.dash==='dotted'?[2,4]:[]);
      for(const zone of s.zones??[]){ctx.fillStyle=zone.color;ctx.globalAlpha=.18;ctx.fillRect(zone.x,zone.y,zone.w,zone.h);ctx.globalAlpha=1;}
      ctx.fillStyle=d.style.color;
      if(s.fill){ctx.globalAlpha=.13;ctx.fillRect(s.fill.x,s.fill.y,s.fill.w,s.fill.h);ctx.globalAlpha=1;}
      for(const l of s.lines){ctx.beginPath();ctx.moveTo(l.a.x,l.a.y);ctx.lineTo(l.b.x,l.b.y);ctx.stroke();}
      ctx.setLineDash([]);ctx.font='12px sans-serif';
      for(const l of s.labels??[]){ctx.fillStyle=l.color??d.style.color;ctx.fillText(l.text,l.point.x,l.point.y);}
      if(selected===d.id)for(const p of s.handles){ctx.beginPath();ctx.arc(p.x,p.y,6,0,2*Math.PI);ctx.fillStyle=d.locked?'#94a3b8':'#0f172a';ctx.fill();ctx.strokeStyle='#e2e8f0';ctx.lineWidth=1.5;ctx.stroke();}
    }
    for(const anchor of pending){const x=m.x(anchor.time),y=m.y(anchor.price);if(x!=null&&y!=null){ctx.strokeStyle='#f8fafc';ctx.lineWidth=2;ctx.beginPath();ctx.arc(x,y,5,0,2*Math.PI);ctx.stroke();}}
    ctx.restore();
  });}};
  const view={zOrder:()=> 'top' as const,renderer:()=>renderer};
  const primitive:ISeriesPrimitive<Time>={paneViews:()=>[view],attached:p=>{update=p.requestUpdate;},detached:()=>{update=undefined;}};
  return {primitive,setState(next:ChartDrawing[],id:string|null,points:DrawingAnchor[],ghost:ChartDrawing|null=null){drawings=next;selected=id;pending=points;preview=ghost;update?.();}};
}
