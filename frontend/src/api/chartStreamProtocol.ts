import { chartSymbolIdentity, type ChartMarket } from '../components/liveCandleSamples';

export type ChartStreamStatus='CONNECTING'|'LIVE'|'UNAVAILABLE'|'DISCONNECTED'|'MARKET_CLOSED'|'STALE';
export type ChartStreamEvent = Record<string,unknown> & {type:'status'|'quote'};
const STATES=new Set<ChartStreamStatus>(['CONNECTING','LIVE','UNAVAILABLE','DISCONNECTED','MARKET_CLOSED','STALE']);

export function parseChartStreamEvent(message:string,symbol:string,market:ChartMarket):ChartStreamEvent|null {
  const payload=message.split(/\r?\n/).filter(line=>line.startsWith('data:')).map(line=>line.slice(5).trim()).join('\n');
  if(!payload)return null;
  try {
    const p=JSON.parse(payload);
    const expected=chartSymbolIdentity(symbol,market);
    if(!p||typeof p!=='object'||!expected||p.market!==market||chartSymbolIdentity(p.symbol,market)!==expected||p.provider!=='upstox')return null;
    if(p.type==='quote')return p;
    if(p.type==='status'&&STATES.has(p.status))return p;
  }catch{ /* malformed, non-JSON or wrong-symbol frame */ }
  return null;
}
