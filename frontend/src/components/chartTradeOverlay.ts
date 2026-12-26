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

/**
 * Read-only position annotation drawn inside the actual candlestick pane.
 * Attached as a Lightweight Charts primitive so pan, price-scale drag and
 * resize all re-render at the correct coordinates. No synthetic target.
 */
export function longPositionPrimitive(chart: IChartApi, series: ISeriesApi<'Candlestick'>,
  bars: CandleBar[], markers: TradeMarker[], position: TradePosition): ISeriesPrimitive<Time> | null {
  const entryMarker = markers.find(m => m.type === 'BUY');
  const exitMarker = markers.find(m => m.type === 'SELL');
  const entryTime = entryMarker ? markerTime(entryMarker, bars) : null;
  if (entryTime == null || !marketPrice(position.entry_price)) return null;
  const entry = position.entry_price;
  const exitTime = exitMarker ? markerTime(exitMarker, bars) : null;
  // Missing closed-fill candle is not a reason to extend a closed position.
  const lastObserved = bars[bars.length - 1]?.time as Time | undefined;
  const endTime = exitTime ?? (position.exit_date ? null : lastObserved);
  if (endTime == null) return null;

  const renderer: IPrimitivePaneRenderer = {
    draw(target) {
      const x1 = chart.timeScale().timeToCoordinate(entryTime);
      const x2 = chart.timeScale().timeToCoordinate(endTime);
      const yEntry = series.priceToCoordinate(entry);
      if (x1 == null || x2 == null || yEntry == null) return;
      const yStop = marketPrice(position.stop_price) ? series.priceToCoordinate(position.stop_price) : null;
      const yTarget = marketPrice(position.target_price) ? series.priceToCoordinate(position.target_price) : null;
      const yExit = exitTime != null && marketPrice(position.exit_price) ? series.priceToCoordinate(position.exit_price) : null;
      target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
        const halfBar = Math.max(2, chart.timeScale().options().barSpacing / 2);
        const left = Math.max(0, Math.min(x1, x2) - halfBar);
        const right = Math.min(mediaSize.width, Math.max(x1, x2) + halfBar);
        if (right <= left) return;
        ctx.save();
        ctx.beginPath();
        ctx.rect(0, 0, mediaSize.width, mediaSize.height);
        ctx.clip();
        const zone = (y: number | null, color: string) => {
          if (y == null) return;
          ctx.fillStyle = color;
          ctx.fillRect(left, Math.min(y, yEntry), right - left, Math.abs(y - yEntry));
        };
        zone(yStop, 'rgba(244,63,94,0.16)');
        zone(yTarget, 'rgba(16,185,129,0.16)');
        function level(y: number | null, color: string, label: string, dashed = false) {
          if (y == null) return;
          ctx.strokeStyle = color;
          ctx.lineWidth = 1.2;
          ctx.setLineDash(dashed ? [5, 4] : []);
          ctx.beginPath();
          ctx.moveTo(left, y);
          ctx.lineTo(right, y);
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.font = '10px sans-serif';
          const w = ctx.measureText(label).width + 10;
          const lx = Math.min(Math.max(0, left + 3), Math.max(0, mediaSize.width - w));
          const ly = Math.max(0, Math.min(mediaSize.height - 14, y - 15));
          ctx.fillStyle = '#0f172a';
          ctx.fillRect(lx, ly, w, 14);
          ctx.fillStyle = color;
          ctx.fillText(label, lx + 5, ly + 10);
        }
        level(yEntry, '#34d399', 'Entry ' + entry.toFixed(2));
        if (marketPrice(position.stop_price)) level(yStop, '#fb7185', 'Saved stop ' + position.stop_price.toFixed(2), true);
        if (marketPrice(position.target_price)) level(yTarget, '#2dd4bf', 'Saved target ' + position.target_price.toFixed(2), true);
        if (yExit != null && marketPrice(position.exit_price)) {
          ctx.fillStyle = '#60a5fa';
          ctx.beginPath();
          ctx.arc(x2, yExit, 4, 0, 2 * Math.PI);
          ctx.fill();
          ctx.font = '11px sans-serif';
          const label = 'Exit ' + position.exit_price.toFixed(2);
          const width = ctx.measureText(label).width + 10;
          const x = Math.max(0, Math.min(mediaSize.width - width, x2 - width / 2));
          const y = Math.max(0, Math.min(mediaSize.height - 14, yExit + 7));
          ctx.fillStyle = '#0f172a';
          ctx.fillRect(x, y, width, 14);
          ctx.fillStyle = '#93c5fd';
          ctx.fillText(label, x + 5, y + 10);
        }
        ctx.restore();
      });
    },
  };
  const pane = { zOrder: () => 'top' as const, renderer: () => renderer };
  return { paneViews: () => [pane] };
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
  return {paneViews:()=>[pane],autoscaleInfo:(start,end)=> {
    if(index>end||index+10<start)return null;
    return {priceRange:{minValue:marketPrice(stop)?stop:entry,maxValue:marketPrice(target)?target:entry}};
  }};
}
