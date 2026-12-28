import { useEffect, useRef } from 'react';
import { consumeChartStream, type ChartStreamEvent, type ChartStreamStatus } from '../api/chartStream';
import { isMarketOpenClient,isTabVisible } from '../utils/polling';
import type { ChartMarket } from './liveCandleSamples';

/** Only the selected, visible, non-audit native Indian chart owns a connection. */
export function useChartMarketStream(symbol:string,market:ChartMarket,enabled:boolean,onQuote:(event:ChartStreamEvent)=>boolean,onStatus:(status:ChartStreamStatus)=>void,scope:string){
  const quoteRef=useRef(onQuote);quoteRef.current=onQuote;
  const statusRef=useRef(onStatus);statusRef.current=onStatus;
  useEffect(()=>{
    if(!enabled||market!=='IN'||!symbol)return;
    let disposed=false,terminal=false,marketClosed=false,attempt:AbortController|null=null,retry:ReturnType<typeof setTimeout>|undefined,delay=5000;
    const stop=()=>{attempt?.abort();attempt=null;if(retry){clearTimeout(retry);retry=undefined;}};
    const permitted=()=>!disposed&&!terminal&&isTabVisible()&&isMarketOpenClient(market);
    const retrySoon=()=>{if(!permitted()||retry||marketClosed)return;retry=setTimeout(()=>{retry=undefined;connect();},delay);delay=Math.min(delay*2,30_000);};
    const connect=()=>{
      if(!permitted()||attempt||retry||marketClosed)return;
      const controller=new AbortController();attempt=controller;statusRef.current('CONNECTING');
      void consumeChartStream(symbol,market,controller.signal,event=>{
        if(disposed||controller.signal.aborted||attempt!==controller)return;
        if(event.type==='quote'){
          if(quoteRef.current(event)){delay=5000;statusRef.current('LIVE');}
        }else if(event.status!=='LIVE')statusRef.current(event.status as ChartStreamStatus); // transport status alone is not a live quote
      }).then(end=>{
        if(disposed||controller.signal.aborted||attempt!==controller)return;
        attempt=null;
        if(end==='AUTH'||end==='UNSUPPORTED'){terminal=true;statusRef.current('UNAVAILABLE');}
        else if(end==='CLOSED'){marketClosed=true;statusRef.current('MARKET_CLOSED');}
        else {statusRef.current('DISCONNECTED');retrySoon();}
      }).catch(()=>{if(!disposed&&!controller.signal.aborted&&attempt===controller){attempt=null;statusRef.current('DISCONNECTED');retrySoon();}});
    };
    let lastClientOpen=isMarketOpenClient(market);
    const visibility=()=>{
      if(!isTabVisible()){stop();statusRef.current('DISCONNECTED');return;}
      // Reconnect only if this chart and exchange are actually active.
      connect();
    };
    const sessionTimer=setInterval(()=>{
      const open=isMarketOpenClient(market);
      if(!open&&lastClientOpen){stop();statusRef.current('MARKET_CLOSED');}
      if(open&&!lastClientOpen){marketClosed=false;delay=5000;connect();}
      lastClientOpen=open;
      if(open&&!marketClosed&&!attempt&&!retry)connect();
    },10_000);
    document.addEventListener('visibilitychange',visibility);connect();
    return()=>{disposed=true;stop();clearInterval(sessionTimer);document.removeEventListener('visibilitychange',visibility);};
  },[symbol,market,enabled,scope]);
}
