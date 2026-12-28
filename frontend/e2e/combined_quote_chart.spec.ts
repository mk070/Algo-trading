import { expect,test } from '@playwright/test';

test('visible LTPC batch releases covered workspace when selected full chart opens and restores on close',async({page})=>{
  await page.setViewportSize({width:1280,height:820});
  await page.clock.setFixedTime(new Date('2026-12-28T05:00:00Z'));
  await page.addInitScript(()=>{
    sessionStorage.setItem('algo_trading_api_token','fixture-combined-owner');
    const original=window.fetch.bind(window);
    const requests:any[]=[];
    (window as any).__combined={requests,emit(kind:string,data:unknown){
      const target=[...requests].reverse().find(x=>x.kind===kind&&!x.aborted);
      if(!target)throw Error('No active fixture stream');
      target.controller.enqueue(new TextEncoder().encode('data: '+JSON.stringify(data)+'\n\n'));
    }};
    window.fetch=async(input:RequestInfo|URL,init?:RequestInit)=>{
      const u=new URL(typeof input==='string'?input:input instanceof URL?input.href:input.url,location.origin);
      const kind=u.pathname==='/api/market/chart-stream'?'full':u.pathname==='/api/market/quote-stream'?'ltpc':'';
      if(!kind)return original(input,init);
      const rec:any={kind,aborted:false,symbols:(u.searchParams.get(kind==='full'?'symbol':'symbols')||'').split(','),authorization:new Headers(init?.headers).get('authorization')};
      requests.push(rec);
      const stop=()=>{if(rec.aborted)return;rec.aborted=true;try{rec.controller.close()}catch{}};
      const stream=new ReadableStream<Uint8Array>({start(c){rec.controller=c;init?.signal?.addEventListener('abort',stop,{once:true});},cancel(){stop();}});
      return new Response(stream,{headers:{'content-type':'text/event-stream'}});
    }
  });
  await page.route(u=>!['localhost','127.0.0.1'].includes(u.hostname),r=>r.abort());
  await page.route(u=>u.pathname.startsWith('/api/'),async r=>{
    const u=new URL(r.request().url()),market=u.searchParams.get('market')||'IN';
    const regime={market,status:'UNKNOWN',index_symbol:'^NSEI',last_close:25000,sma50:0,sma200:0,allows_entries:false,detail:'Offline'};
    if(u.pathname==='/api/plan')return r.fulfill({json:{market,regime,signals:[],shadow_signals:[],candidate_opportunities:[],pre_breakout_watchlist:[],data_warnings:[],universe_size:0,passed_filters:0}});
    if(u.pathname==='/api/regime')return r.fulfill({json:regime});
    if(u.pathname==='/api/quotes')return r.fulfill({json:{}});
    if(u.pathname==='/api/value-radar')return r.fulfill({json:{ideas:[],summary:{}}});
    if(u.pathname.startsWith('/api/bars/')){
      const symbol=decodeURIComponent(u.pathname.split('/').pop()!);
      const bars=[{time:'2026-12-24',open:100,high:103,low:98,close:101,volume:1000},{time:'2026-12-28',open:101,high:103,low:100,close:102,volume:1000}];
      return r.fulfill({json:{symbol,market,provider:'upstox',feed_status:'LIVE',market_open:true,history:{source:'upstox',price_basis:'provider_reported_ohlc',status:'READY',has_more:false},current_price:102,bars}});
    }
    if(u.pathname==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  const active=()=>page.evaluate(()=> (window as any).__combined.requests.filter((r:any)=>!r.aborted).map(({kind,symbols,authorization}:any)=>({kind,symbols,authorization})));
  await page.goto('/');
  await page.getByTestId('market-pulse-TCS').scrollIntoViewIfNeeded();
  await expect.poll(async()=> (await active()).filter((r:any)=>r.kind==='ltpc').length).toBe(1);
  await expect.poll(async()=> (await active()).find((r:any)=>r.kind==='ltpc')?.symbols.includes('TCS')).toBe(true);
  expect((await active()).filter((r:any)=>r.kind==='full').length).toBe(0);
  await page.getByTestId('market-pulse-TCS').click();
  const modal=page.getByRole('dialog');
  await expect(modal.getByTestId('chart-ready')).toBeVisible();
  await expect.poll(async()=> (await active()).filter((r:any)=>r.kind==='full').length).toBe(1);
  await expect.poll(async()=> (await active()).filter((r:any)=>r.kind==='ltpc').length).toBe(0);
  expect((await active())[0]).toMatchObject({kind:'full',symbols:['TCS'],authorization:'Bearer fixture-combined-owner'});
  await page.evaluate(()=>{
    const t=new Date(Date.now()-500).toISOString();
    (window as any).__combined.emit('full',{type:'quote',symbol:'TCS',market:'IN',provider:'upstox',instrument_key:'NSE_EQ|fixture',price:122,exchange_ts:t,received_ts:t,provider_ts:t,freshness:'FRESH',realtime:true,market_session_open:true,ohlc:[]});
  });
  await expect(modal.getByTestId('chart-live-price')).toHaveText('122.00');
  await modal.getByRole('button',{name:'Close (Esc)'}).click();
  await expect.poll(async()=> (await active()).filter((r:any)=>r.kind==='full').length).toBe(0);
  await expect.poll(async()=> (await active()).filter((r:any)=>r.kind==='ltpc').length).toBe(1);
  expect((await active())[0].authorization).toBe('Bearer fixture-combined-owner');
  await page.evaluate(()=>{
    const t=new Date(Date.now()-500).toISOString();
    (window as any).__combined.emit('ltpc',{type:'quote',symbol:'TCS',market:'IN',provider:'upstox',instrument_key:'NSE_EQ|fixture',price:123,exchange_ts:t,received_ts:t,provider_ts:t,freshness:'FRESH',realtime:true,market_session_open:true});
  });
  await expect(page.getByTestId('market-pulse-TCS')).toContainText('123.00');
});

test('authoritative MARKET_CLOSED suppresses periodic visible quote requests until visibility or next IST date',async({page})=>{
  await page.setViewportSize({width:1280,height:820});
  await page.clock.install({time:new Date('2026-12-28T05:00:00Z')});
  await page.addInitScript(()=>sessionStorage.setItem('algo_trading_api_token','owner-closed-fixture'));
  let streamCalls=0,restCalls=0;
  await page.route(u=>!['localhost','127.0.0.1'].includes(u.hostname),r=>r.abort());
  await page.route(u=>u.pathname.startsWith('/api/'),async r=>{
    const u=new URL(r.request().url()),market=u.searchParams.get('market')||'IN';
    const regime={market,status:'UNKNOWN',index_symbol:'^NSEI',last_close:25000,sma50:0,sma200:0,allows_entries:false,detail:'Offline'};
    if(u.pathname==='/api/plan')return r.fulfill({json:{market,regime,signals:[],shadow_signals:[],candidate_opportunities:[],pre_breakout_watchlist:[],data_warnings:[],universe_size:0,passed_filters:0}});
    if(u.pathname==='/api/regime')return r.fulfill({json:regime});
    if(u.pathname==='/api/value-radar')return r.fulfill({json:{ideas:[],summary:{}}});
    if(u.pathname==='/api/quotes'){
      restCalls++;
      const timestamp=await page.evaluate(()=>new Date(Date.now()-500).toISOString());
      const keys=(u.searchParams.get('symbols')||'').split(',');
      return r.fulfill({json:Object.fromEntries(keys.map(symbol=>[symbol,{symbol,market:'IN',provider:'upstox',price:123,exchange_ts:timestamp,freshness:'FRESH',realtime:true,market_session_open:true}]))});
    }
    if(u.pathname==='/api/market/quote-stream'){
      streamCalls++;
      return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"status","symbol":"","market":"IN","provider":"upstox","status":"MARKET_CLOSED","reason":"CONTINUOUS_SESSION_CLOSED"}\n\n'});
    }
    if(u.pathname==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/');
  await expect(page.getByTestId('market-pulse-RELIANCE')).toContainText('MARKET CLOSED');
  await expect.poll(()=>streamCalls).toBe(1);
  const initialRest=restCalls;
  expect(initialRest).toBeGreaterThan(0);
  await page.clock.fastForward(45_000);
  expect(streamCalls).toBe(1);
  expect(restCalls).toBe(initialRest);
  await page.getByRole('button',{name:'Refresh Quotes',exact:true}).click();
  await expect.poll(()=>restCalls).toBe(initialRest+1);
  await expect(page.getByTestId('market-pulse-RELIANCE')).not.toContainText('FRESH');
  expect(streamCalls).toBe(1);
  await page.evaluate(()=>{Object.defineProperty(document,'visibilityState',{configurable:true,get:()=> 'hidden'});document.dispatchEvent(new Event('visibilitychange'));});
  await page.evaluate(()=>{Object.defineProperty(document,'visibilityState',{configurable:true,get:()=> 'visible'});document.dispatchEvent(new Event('visibilitychange'));});
  await page.clock.fastForward(1_000);
  await expect.poll(()=>streamCalls).toBe(2);
  await page.clock.setSystemTime(new Date('2026-12-29T05:00:00Z'));
  await page.clock.fastForward(3_000);
  await expect.poll(()=>streamCalls).toBe(3);
});
