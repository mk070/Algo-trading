import { axisBadge } from './chartAxisBadges';
import { visualPriceText } from './chartDrawingModel';
import type { CandleBar, StrategyOverlay } from '../api/client';
import type { Time, IChartApi, ISeriesApi, ISeriesPrimitive, IPrimitivePaneRenderer } from 'lightweight-charts';

export interface TradeMarker {
  date?: string;
  time?: string | number;
  price?: number | null;
  type: 'SIGNAL' | 'BUY' | 'SELL' | 'PLANNED_EXIT' | string;
  label: string;
  color: string;
}

export interface TradeSegment {
  startDate?: string;
  endDate?: string;
  startTime?: string | number;
  endTime?: string | number;
  price: number;
  type: 'STOP' | 'ENTRY' | 'TARGET' | string;
  color: string;
  style?: 'dashed' | 'solid';
}

export interface TradePosition {
  entry_date?: string | null;
  entry_price?: number | null;
  exit_date?: string | null;
  exit_price?: number | null;
  stop_price?: number | null;
  target_price?: number | null;
  planned_exit_date?: string | null;
  // Backend records currently use bought stock/option premium. Explicit short
  // positions may also be read, but never infer side from option type or P&L.
  direction?: string | null;
  position_side?: string | null;
  status?: string | null;
  exit_reason?: string | null;
}

export const marketPrice = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value > 0;

export const timeValue = (time: string | number): number =>
  typeof time === 'number' ? time * 1000 : Date.parse(time);

export const timeKey = (time: string | number): string => String(time);
export const mergeCandles = (previous: CandleBar[], incoming: CandleBar[]): CandleBar[] => {
  const candles = new Map<string, CandleBar>();
  for (const b of [...previous, ...incoming]) {
    if (!Number.isFinite(timeValue(b.time)) || ![b.open, b.high, b.low, b.close].every(marketPrice)) continue;
    if (b.high < Math.max(b.open, b.close, b.low) || b.low > Math.min(b.open, b.close, b.high)) continue;
    candles.set(timeKey(b.time), b);
  }
  return [...candles.values()].sort((a, b) => timeValue(a.time) - timeValue(b.time));
};

/** Only map to an actual supplied candle. No nearest-bar substitution for missing dates. */
export function markerTime(marker: TradeMarker, bars: CandleBar[]): Time | null {
  const value = marker.time ?? marker.date;
  if (value == null) return null;
  const actual = bars.find(bar => timeKey(bar.time) === timeKey(value));
  return actual ? actual.time as Time : null;
}

export function defaultTradeRange(markers: TradeMarker[], bars: CandleBar[]) {
  const indexes = markers.filter(m => m.type === 'BUY' || m.type === 'SELL')
    .map(m => bars.findIndex(b => timeKey(b.time) === timeKey(m.time ?? m.date ?? '')))
    .filter(index => index >= 0);
  if (!indexes.length) return null;
  return { from: bars[Math.max(0, Math.min(...indexes) - 20)].time as Time,
    to: bars[Math.min(bars.length - 1, Math.max(...indexes) + 20)].time as Time };
}

export interface RecordedPositionGeometry {
  direction:'LONG'|'SHORT'; entry:number; stop:number|null; target:number|null;
  exit:number|null; entryTime:Time; endTime:Time; closed:boolean; status:string;
}
/** Exact stored fill timestamps and bounded stored segments only. An absent
 * target remains absent; a PE contract is not a short premium position. */
export function recordedPositionGeometry(bars:CandleBar[],markers:TradeMarker[],position:TradePosition,segments:TradeSegment[]=[]):RecordedPositionGeometry|null {
  const side=String(position.direction??position.position_side??'').toUpperCase();
  if(side&&!['LONG','SHORT','BUY','SELL'].includes(side))return null;
  const sameStamp=(a:string|undefined,b:string|null|undefined)=>!!a&&!!b&&(a===b||Date.parse(a)===Date.parse(b));
  // Legacy side=SELL identifies the closure row, not a short position. Read
  // direction only from a position field or an unambiguous exact entry marker.
  const entries=markers.filter(m=>['BUY','SELL'].includes(m.type)&&sameStamp(m.date,position.entry_date)&&m.price===position.entry_price);
  const direction=side==='SHORT'||side==='SELL'||!side&&entries.some(m=>m.type==='SELL')&&!entries.some(m=>m.type==='BUY')?'SHORT':'LONG';
  const entryKind=direction==='LONG'?'BUY':'SELL',exitKind=direction==='LONG'?'SELL':'BUY';
  const entryMarker=markers.find(m=>m.type===entryKind&&sameStamp(m.date,position.entry_date)&&m.price===position.entry_price);
  const entryTime=entryMarker?markerTime(entryMarker,bars):null;
  if(entryTime==null||!marketPrice(position.entry_price))return null;
  const entry=position.entry_price;
  const closed=!!position.exit_date||String(position.status).toUpperCase()==='CLOSED';
  const exitMarker=closed?markers.find(m=>m.type===exitKind&&sameStamp(m.date,position.exit_date)&&m.price===position.exit_price):null;
  const exitTime=exitMarker?markerTime(exitMarker,bars):null;
  if(closed&&(exitTime==null||!marketPrice(position.exit_price)))return null;
  // Open positions extend only to the last candle covered by the persisted
  // entry segment. Later retrospective context is not extra held exposure.
  const bounded=segments.find(seg=>seg.type==='ENTRY'&&seg.price===entry&&timeKey(seg.startTime??seg.startDate??'')===timeKey(entryTime as string|number));
  const endValue=bounded?.endTime??bounded?.endDate;
  const coveredEnd=endValue==null?null:[...bars].reverse().find(b=>timeValue(b.time)<=timeValue(endValue)&&timeValue(b.time)>=timeValue(entryTime as string|number));
  const endTime=exitTime??(coveredEnd?.time as Time|undefined)??entryTime;
  if(timeValue(endTime as string|number)<timeValue(entryTime as string|number))return null;
  const sign=direction==='LONG'?1:-1;
  // Do not paint a contradictory stored level as a valid reward/risk zone.
  const stop=marketPrice(position.stop_price)&&sign*(entry-position.stop_price)>0?position.stop_price:null;
  const target=marketPrice(position.target_price)&&sign*(position.target_price-entry)>0?position.target_price:null;
  const status=closed?String(position.exit_reason||'Closed').replace(/_/g,' '):'Open · recorded';
  return {direction,entry,stop,target,exit:exitTime!=null&&marketPrice(position.exit_price)?position.exit_price:null,entryTime,endTime,closed,status};
}

/** Read-only geometry drawn against exact recorded prices, plus native axis
 * labels; no user drawing id, persisted edits, future candles or fake target. */
export function recordedPositionPrimitive(chart:IChartApi,series:ISeriesApi<'Candlestick'>,position:RecordedPositionGeometry):ISeriesPrimitive<Time> {
  const {entry,stop,target,exit,entryTime,endTime,direction,status}=position;
  const sign=direction==='LONG'?1:-1;
  const levels=[{price:entry,color:'#64748b'},...(stop!=null?[{price:stop,color:'#f43f5e'}]:[]),...(target!=null?[{price:target,color:'#10b981'}]:[]),...(exit!=null?[{price:exit,color:'#60a5fa'}]:[])];
  const badges=levels.filter((l,i)=>levels.findIndex(other=>other.price===l.price)===i).map(l=>axisBadge(()=>series.priceToCoordinate(l.price),visualPriceText(l.price),l.color,()=>chart.paneSize(0).height));
  const renderer:IPrimitivePaneRenderer={draw(canvas){
    const x1=chart.timeScale().timeToCoordinate(entryTime),x2=chart.timeScale().timeToCoordinate(endTime),yEntry=series.priceToCoordinate(entry);
    if(x1==null||x2==null||yEntry==null)return;
    const yStop=stop==null?null:series.priceToCoordinate(stop),yTarget=target==null?null:series.priceToCoordinate(target),yExit=exit==null?null:series.priceToCoordinate(exit);
    canvas.useMediaCoordinateSpace(({context:ctx,mediaSize})=>{
      // A same-bar fill has one candle of *visual* width only. Never project a
      // closed trade into a later session, or invent an intrabar timestamp.
      const halfBar=Math.max(2,chart.timeScale().options().barSpacing/2);
      const left=Math.max(0,x1-halfBar),right=Math.min(mediaSize.width,x2+halfBar);
      if(right<=left)return;
      ctx.save();ctx.beginPath();ctx.rect(0,0,mediaSize.width,mediaSize.height);ctx.clip();
      const zone=(level:number|null,color:string)=>{if(level!=null){ctx.fillStyle=color;ctx.fillRect(left,Math.min(level,yEntry),right-left,Math.abs(level-yEntry));}};
      zone(yStop,'rgba(244,63,94,0.23)');zone(yTarget,'rgba(16,185,129,0.23)');
      function line(y:number|null,color:string,dashed=false){if(y==null)return;ctx.strokeStyle=color;ctx.lineWidth=1.4;ctx.setLineDash(dashed?[4,3]:[]);ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(right,y);ctx.stroke();ctx.setLineDash([]);}
      line(yEntry,'#94a3b8');line(yStop,'#fb7185');line(yTarget,'#34d399');
      // Exact execution points; exit below/above a saved stop is not silently
      // rounded to the stop. Arrow takes the color of the recorded result.
      ctx.fillStyle='#cbd5e1';ctx.beginPath();ctx.arc(x1,yEntry,3,0,Math.PI*2);ctx.fill();
      if(yExit!=null&&exit!=null){ctx.fillStyle=sign*(exit-entry)>=0?'#34d399':'#fb7185';ctx.beginPath();ctx.arc(x2,yExit,4,0,Math.PI*2);ctx.fill();ctx.strokeStyle='#090d16';ctx.lineWidth=1;ctx.stroke();}
      // A single compact title avoids multiple overlapping in-pane text
      // callouts. Precise prices are always shown by the native axis labels
      // and recorded details, not visually inferred from the zone.
      ctx.font='500 11px system-ui, sans-serif';const title=direction+' · '+status.slice(0,50);
      const short=direction+' · '+(position.closed?'Closed':'Open');const text=ctx.measureText(title).width+10<mediaSize.width-8?title:short;
      const width=ctx.measureText(text).width+10,height=19;
      const lx=Math.max(3,Math.min(mediaSize.width-width-3,right+5));
      const ly=Math.max(3,Math.min(mediaSize.height-height-3,Math.min(yEntry,yStop??yEntry,yTarget??yEntry,yExit??yEntry)-height-5));
      ctx.fillStyle='#111827';ctx.fillRect(lx,ly,width,height);ctx.fillStyle='#e2e8f0';ctx.textBaseline='middle';ctx.fillText(text,lx+5,ly+height/2);
      ctx.restore();
    });
  }};
  const pane={zOrder:()=> 'top' as const,renderer:()=>renderer};
  return {paneViews:()=>[pane],priceAxisViews:()=>badges,autoscaleInfo:(start,end)=>{
    const a=chart.timeScale().timeToIndex(entryTime),b=chart.timeScale().timeToIndex(endTime);
    if(a==null||b==null||a>end||b<start)return null;
    const values=levels.map(l=>l.price);return {priceRange:{minValue:Math.min(...values),maxValue:Math.max(...values)}};
  }};
}


const PLANNED_STATES = new Set(['VALID_SETUP','SETUP_READY','APPROACHING','PRE_BREAKOUT_WATCHLIST','TRIGGERED_PROVISIONAL','TRIGGERED_CONFIRMED','BUY_CONFIRMED']);
export function validPlannedSetup(plan: StrategyOverlay | null | undefined): plan is StrategyOverlay {
  return !!plan && plan.levels_valid !== false && PLANNED_STATES.has(plan.state) &&
    ['VCP','PULLBACK','BREAKOUT'].includes(plan.setup) &&
    marketPrice(plan.trigger) && marketPrice(plan.stop) && plan.trigger > plan.stop;
}

/** The actual recorded scan session is the anchor, never a guessed most recent candle. */
export function setupAnchorIndex(bars: CandleBar[], session: string | null | undefined, market: 'IN'|'US'): number {
  if (!session || !/^\d{4}-\d{2}-\d{2}$/.test(session)) return -1;
  const formatter = new Intl.DateTimeFormat('en-CA',{year:'numeric',month:'2-digit',day:'2-digit',timeZone:market==='IN'?'Asia/Kolkata':'America/New_York'});
  for (let i=bars.length-1;i>=0;i--) {
    const time=bars[i].time;
    if(typeof time==='string' && /^\d{4}-\d{2}-\d{2}$/.test(time)) { if(time===session)return i; continue; }
    const millis=timeValue(time);
    if(!Number.isFinite(millis)) continue;
    const parts=formatter.formatToParts(new Date(millis));
    const part=(type:string)=>parts.find(p=>p.type===type)?.value;
    if([part('year'),part('month'),part('day')].join('-')===session)return i;
  }
  return -1;
}

/** A planned risk/reward visualization, not a fill or future candle. */
export function plannedSetupPrimitive(chart:IChartApi, series:ISeriesApi<'Candlestick'>,
  bars:CandleBar[], plan:StrategyOverlay, market:'IN'|'US',
  visible:{entry:boolean,stop:boolean,target:boolean}): ISeriesPrimitive<Time>|null {
  if(!validPlannedSetup(plan) || !visible.entry)return null;
  const index=setupAnchorIndex(bars,plan.setup_session,market);
  if(index<0)return null;
  const entry=plan.trigger!, stop=visible.stop ? plan.stop : null;
  const target=visible.target && marketPrice(plan.target1) && plan.target1>entry ? plan.target1 : null;
  const currency=market==='IN'?'₹':'$';
  const badges=[{price:entry,color:'#64748b'},...(marketPrice(stop)?[{price:stop,color:'#f43f5e'}]:[]),...(marketPrice(target)?[{price:target,color:'#10b981'}]:[])].map(l=>axisBadge(()=>series.priceToCoordinate(l.price),visualPriceText(l.price),l.color,()=>chart.paneSize(0).height));
  const renderer: IPrimitivePaneRenderer = {
    draw(targetCanvas){
      const x1=chart.timeScale().timeToCoordinate(bars[index].time as Time);
      // Right edge uses chart-space width, not invented future timestamps.
      const x2=chart.timeScale().logicalToCoordinate((index+10) as any);
      const y=series.priceToCoordinate(entry);
      if(x1==null||x2==null||y==null)return;
      const ys=marketPrice(stop)?series.priceToCoordinate(stop):null;
      const yt=marketPrice(target)?series.priceToCoordinate(target):null;
      targetCanvas.useMediaCoordinateSpace(({context:ctx,mediaSize})=>{
        const left=Math.max(0,x1),right=Math.min(mediaSize.width,x2);
        if(right<=left)return;
        ctx.save();ctx.beginPath();ctx.rect(0,0,mediaSize.width,mediaSize.height);ctx.clip();
        const fill=(level:number|null,color:string)=>{if(level==null)return;ctx.fillStyle=color;ctx.fillRect(left,Math.min(y,level),right-left,Math.abs(level-y));};
        fill(yt,'rgba(16,185,129,0.20)');fill(ys,'rgba(244,63,94,0.18)');
        const line=(level:number|null,color:string,label:string)=>{
          if(level==null)return;
          ctx.strokeStyle=color;ctx.lineWidth=1.2;ctx.beginPath();ctx.moveTo(left,level);ctx.lineTo(right,level);ctx.stroke();
          ctx.font='11px sans-serif';const w=ctx.measureText(label).width+10;
          const lx=Math.max(0,Math.min(mediaSize.width-w,right-w-1));const ly=Math.max(0,Math.min(mediaSize.height-16,level-16));
          ctx.fillStyle='#0f172a';ctx.fillRect(lx,ly,w,15);ctx.fillStyle=color;ctx.fillText(label,lx+5,ly+11);
        };
        line(yt,'#34d399',target==null?'':'Target '+currency+target.toFixed(2));
        line(y,'#e2e8f0','Plan entry '+currency+entry.toFixed(2));
        line(ys,'#fb7185',stop==null?'':'Stop '+currency+stop.toFixed(2));
        ctx.restore();
      });
    }
  };
  const pane={zOrder:()=> 'top' as const, renderer:()=>renderer};
  return {paneViews:()=>[pane],priceAxisViews:()=>badges,autoscaleInfo:(start,end)=> {
    if(index>end||index+10<start)return null;
    return {priceRange:{minValue:marketPrice(stop)?stop:entry,maxValue:marketPrice(target)?target:entry}};
  }};
}
