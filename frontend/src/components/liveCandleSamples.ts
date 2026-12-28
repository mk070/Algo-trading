/** Display-only provisional candles from real timestamped last-price observations. */
import type { BarsHistory, CandleBar } from '../api/client';
import { marketPrice, mergeCandles, timeKey, timeValue } from './chartTradeOverlay';

export type ChartMarket = 'IN' | 'US';
export const CHART_QUOTE_POLL_MS = 10_000;
export const MAX_FRESH_SAMPLE_MS = 20_000;
const SOURCES: Record<ChartMarket, ReadonlySet<string>> = {
  IN:new Set(['upstox','angelone']), US:new Set(['alpaca_iex']),
};
const INTERVALS: Record<string,number> = {'1m':1,'3m':3,'5m':5,'15m':15,'30m':30,'1h':60};

/** Alias equivalence never equates BSE equity and NSE equity. */
export function chartSymbolIdentity(value: unknown, market: ChartMarket): string | null {
  if (typeof value !== 'string' || !value.trim()) return null;
  const raw=value.trim().toUpperCase();
  if (market==='US') return /^(NSE|BSE):|\.(NS|BO)$/.test(raw)?null:raw;
  if (/^(NASDAQ|NYSE|AMEX):/.test(raw)) return null;
  const clean=raw.replace(/^(NSE|BSE):/,'').replace(/\.(NS|BO)$/,'');
  const bse=raw.startsWith('BSE:')||raw.endsWith('.BO');
  const nse=raw.startsWith('NSE:')||raw.endsWith('.NS');
  if (['SENSEX','BSESN','^BSESN'].includes(clean)) return nse?null:'BSE:SENSEX';
  if (['NIFTY','NIFTY50','^NSEI'].includes(clean)) return bse?null:'NSE:NIFTY';
  if (['BANKNIFTY','^NSEBANK'].includes(clean)) return bse?null:'NSE:BANKNIFTY';
  return `${bse?'BSE':'NSE'}:${clean}`;
}

function localSession(ms:number,market:ChartMarket) {
  // Fixed India offset and DST-aware US exchange timezone independent of host timezone.
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone:market==='IN'?'Asia/Kolkata':'America/New_York',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).formatToParts(new Date(ms));
  const get=(key:string)=>Number(parts.find(p=>p.type===key)?.value);
  const y=get('year'),m=get('month'),d=get('day'),h=get('hour'),minute=get('minute'),second=get('second');
  const date=`${y}-${String(m).padStart(2,'0')}-${String(d).padStart(2,'0')}`;
  const weekday=new Date(Date.UTC(y,m-1,d)).getUTCDay();
  const start=market==='IN'?555:570,end=market==='IN'?930:960;
  const seconds=h*3600+minute*60+second;
  return {date,weekday,start,end,seconds,open:weekday>=1&&weekday<=5&&seconds>=start*60&&seconds<end*60};
}

/** Require both server market-open flag and genuine local session/timestamp. */
export interface VerifiedChartQuote { price:number; timestampMs:number; provider:string; sessionDate:string; }
export function verifiedChartQuote(raw: unknown, symbol:string, market:ChartMarket, nowMs=Date.now()):VerifiedChartQuote|null {
  if (!raw || typeof raw!=='object') return null;
  const q=raw as Record<string,unknown>;
  const identity=chartSymbolIdentity(symbol,market);
  if (!identity||q.market!==market||chartSymbolIdentity(q.symbol,market)!==identity||!marketPrice(q.price)||
      q.market_session_open!==true||q.freshness!=='FRESH'||q.realtime!==true||q.is_realtime===false||q.is_stale===true||
      typeof q.provider!=='string'||!SOURCES[market].has(q.provider)||
      (q.source!=null&&q.source!==q.provider)||typeof q.exchange_ts!=='string'||!/(?:Z|[+-]\d\d:\d\d)$/i.test(q.exchange_ts)) return null;
  const timestampMs=Date.parse(q.exchange_ts);
  if (!Number.isFinite(timestampMs)||timestampMs>nowMs||nowMs-timestampMs>MAX_FRESH_SAMPLE_MS) return null;
  const trade=localSession(timestampMs,market),now=localSession(nowMs,market);
  if (!trade.open||!now.open||trade.date!==now.date) return null;
  return {price:q.price,timestampMs,provider:q.provider,sessionDate:trade.date};
}

export function findChartQuote(quotes: Record<string,unknown>,symbol:string,market:ChartMarket,nowMs=Date.now()):VerifiedChartQuote|null {
  const identity=chartSymbolIdentity(symbol,market);
  let best:VerifiedChartQuote|null=null;
  for (const [key,raw] of Object.entries(quotes||{})) {
    if (identity==null||chartSymbolIdentity(key,market)!==identity) continue;
    const q=verifiedChartQuote(raw,symbol,market,nowMs);
    if(q&&(!best||q.timestampMs>best.timestampMs))best=q;
  }
  return best;
}

/** Intraday bars use exchange-opening aligned buckets (09:15 IST, 09:30 ET), not UTC-hour flooring. */
export function sampleBucket(ms:number,timeframe:string,market:ChartMarket):string|number|null {
  const session=localSession(ms,market);
  if (!session.open) return null;
  const tf=timeframe.toLowerCase();
  if (tf==='1d') return session.date;
  if (tf==='1w') {
    const monday=new Date(`${session.date}T00:00:00Z`);
    monday.setUTCDate(monday.getUTCDate()-(session.weekday-1));
    return monday.toISOString().slice(0,10);
  }
  const minutes=INTERVALS[tf];
  if(!minutes)return null;
  const offset=(session.seconds-session.start*60)%(minutes*60);
  return Math.floor(ms/1000)-offset;
}

export interface CandleSample { time:string|number; open:number;high:number;low:number;close:number;firstMs:number;lastMs:number;sessionDate:string;provider:string;count:number; }
export type DisplayCandle = CandleBar & {sampled?:true};

/** Never mix persisted/unknown/split-adjusted history or another provider's prices. */
export function compatibleSampleHistory(history:BarsHistory|null|undefined,quote:VerifiedChartQuote):boolean {
  return history?.source===quote.provider&&history?.price_basis==='provider_reported_ohlc';
}
export function applyCandleSample(samples:CandleSample[],quote:VerifiedChartQuote,timeframe:string,market:ChartMarket,history:BarsHistory|null|undefined,base:CandleBar[]):CandleSample[]|null {
  if(!base.length||!compatibleSampleHistory(history,quote))return null;
  const time=sampleBucket(quote.timestampMs,timeframe,market);
  if(time==null||timeValue(time)<timeValue(base[base.length-1].time))return null;
  // Numeric and business-day series are never mixed.
  if(typeof time!==typeof base[base.length-1].time)return null;
  const sameSession=samples.filter(s=>s.sessionDate===quote.sessionDate&&s.provider===quote.provider);
  const last=sameSession[sameSession.length-1];
  if(last&&quote.timestampMs<=last.lastMs)return samples;
  const current=last&&timeKey(last.time)===timeKey(time)?{...last,high:Math.max(last.high,quote.price),low:Math.min(last.low,quote.price),close:quote.price,lastMs:quote.timestampMs,count:last.count+1}:null;
  return current?[...sameSession.slice(0,-1),current]:[...sameSession,{time,open:quote.price,high:quote.price,low:quote.price,close:quote.price,firstMs:quote.timestampMs,lastMs:quote.timestampMs,sessionDate:quote.sessionDate,provider:quote.provider,count:1}].slice(-600);
}

/** Completed provider candles replace provisional samples; the current candle keeps its latest sampled close. */
export function reconcileCandleSamples(samples:CandleSample[],base:CandleBar[],timeframe:string,market:ChartMarket,history:BarsHistory|null|undefined,marketOpen:boolean,nowMs=Date.now()):CandleSample[] {
  if(!marketOpen||!samples.length)return [];
  const current=sampleBucket(nowMs,timeframe,market);
  if(current==null)return [];
  const session=localSession(nowMs,market).date;
  const last=base[base.length-1]?.time;
  const providerTimes=new Set(base.map(b=>timeKey(b.time)));
  return samples.filter(s=>s.sessionDate===session&&s.provider===history?.source&&history?.price_basis==='provider_reported_ohlc'&&
    !(timeValue(s.time)<timeValue(current)&&providerTimes.has(timeKey(s.time)))&&
    !(last!=null&&timeValue(s.time)<timeValue(last)&&providerTimes.has(timeKey(s.time))));
}

export function displayCandleSamples(base:CandleBar[],samples:CandleSample[]):DisplayCandle[] {
  if(!samples.length)return base;
  const baseByTime=new Map(base.map(b=>[timeKey(b.time),b]));
  const provisional:DisplayCandle[]=samples.map(s=>{
    const b=baseByTime.get(timeKey(s.time));
    // Do not synthesize volume or recompute indicators. A sample-only opening
    // price is the first observed quote, not a claimed official session open.
    return {time:s.time,open:b?.open??s.open,high:Math.max(b?.high??s.high,s.high),low:Math.min(b?.low??s.low,s.low),close:s.close,volume:Number.NaN,sampled:true};
  });
  return mergeCandles(base,provisional) as DisplayCandle[];
}
