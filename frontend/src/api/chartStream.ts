/** Authenticated, bounded SSE reader. Never put bearer or broker credentials in a URL. */
import { API_BASE, apiFetch } from './client';
import type { ChartMarket } from '../components/liveCandleSamples';
import { parseChartStreamEvent,type ChartStreamEvent } from './chartStreamProtocol';
export type {ChartStreamStatus,ChartStreamEvent} from './chartStreamProtocol';
export type StreamEnd='UNSUPPORTED'|'AUTH'|'CLOSED'|'RETRY';
const MAX_EVENT_BUFFER=64*1024;

/** One selected chart subscription; callable by a shared visible-quote transport later. */
export async function consumeChartStream(symbol:string,market:ChartMarket,signal:AbortSignal,onEvent:(event:ChartStreamEvent)=>void):Promise<StreamEnd>{
  const query=new URLSearchParams({symbol,market});
  const response=await apiFetch(`${API_BASE}/market/chart-stream?${query}`,{headers:{Accept:'text/event-stream'},signal,cache:'no-store'});
  if(response.status===401||response.status===403)return 'AUTH';
  if(response.status===404||response.status===405||response.status===422)return 'UNSUPPORTED';
  if(!response.ok||!response.body)return 'RETRY';
  if(!(response.headers.get('content-type')||'').toLowerCase().includes('text/event-stream'))return 'UNSUPPORTED';
  const reader=response.body.getReader();const decoder=new TextDecoder();let buffer='';
  try {
    while(!signal.aborted){
      const {value,done}=await reader.read();
      if(done||signal.aborted)break;
      buffer+=decoder.decode(value,{stream:true});
      const frames=buffer.split(/\r?\n\r?\n/);buffer=frames.pop()||'';
      if(buffer.length>MAX_EVENT_BUFFER||frames.some(frame=>frame.length>MAX_EVENT_BUFFER))throw new Error('Market stream frame exceeds limit');
      for(const message of frames){
        if(signal.aborted)break;
        const event=parseChartStreamEvent(message,symbol,market);if(!event)continue;
        onEvent(event);
        if(event.type==='status'&&event.status==='MARKET_CLOSED')return 'CLOSED';
        if(event.type==='status'&&event.status==='UNAVAILABLE')return 'UNSUPPORTED';
        if(event.type==='status'&&event.status==='DISCONNECTED')return 'RETRY';
      }
    }
  } finally {try{await reader.cancel();}catch{} reader.releaseLock();}
  return 'RETRY';
}
