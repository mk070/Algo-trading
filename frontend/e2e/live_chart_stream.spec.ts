import { expect,test } from '@playwright/test';
import { TickMarkType } from 'lightweight-charts';
import { formatExchangeTick,formatExchangeTime } from '../src/components/chartTime';
import { exchangeLabel } from '../src/utils/exchangeLabel';
import { parseChartStreamEvent } from '../src/api/chartStreamProtocol';
import { verifiedChartQuote,verifiedStreamCandles,mergeStreamCandles } from '../src/components/liveCandleSamples';
const ms=(s:string)=>Date.parse(s);
const history={source:'upstox',price_basis:'provider_reported_ohlc'};
const stamp='2026-12-28T04:35:02Z';
const rawQuote=(symbol:string,price:number,t=stamp,ohlc:unknown[]=[])=>({type:'quote',symbol,market:'IN',provider:'upstox',price,exchange_ts:t,received_ts:t,provider_ts:t,freshness:'FRESH',realtime:true,market_session_open:true,ohlc});
const bar=(time:string|number,open=100,high=103,low=98,close=101,volume=1000)=>({time,open,high,low,close,volume});

test('chart timestamps are rendered in exchange timezone, not UTC mislabeled IST',()=>{
  const time=Date.parse('2026-12-28T03:45:00Z')/1000;
  expect(formatExchangeTick(time as any,TickMarkType.Time,'IN')).toBe('09:15');
  expect(formatExchangeTime(time as any,'IN')).toContain('09:15');
  expect(formatExchangeTick('2026-12-28' as any,TickMarkType.DayOfMonth,'IN')).toBeNull();
  expect(formatExchangeTime('2026-12-28','IN')).toContain('28 Dec 2026');
});
test('exchange labels follow explicit exchange, canonical index, and verified stock identities without changing routing',()=>{
  for (const symbol of ['SENSEX','^BSESN','BSESN','BSE:SENSEX','BSE:TATAMOTORS','TATAMOTORS.BO']) expect(exchangeLabel(symbol,'IN')).toBe('BSE');
  for (const symbol of ['TCS','RELIANCE','HDFCBANK','NSE:TATAMOTORS','TATAMOTORS.NS','NIFTY50','BANKNIFTY']) expect(exchangeLabel(symbol,'IN')).toBe('NSE');
  for (const symbol of ['UNVERIFIED','NSE:SENSEX','BSE:NIFTY','BSE:TCS.NS']) expect(exchangeLabel(symbol,'IN')).toBe('India');
  expect(exchangeLabel('UNKNOWN','US')).toBe('US');
});
test('normalized stream rejects wrong identity and provider OHLC, validates exact completed 1m and active daily',()=>{
  const prev=ms('2026-12-28T04:34:00Z')/1000;
  const raw=rawQuote('^BSESN',110,stamp,[{...bar(prev,100,106,97,104,1300),interval:'I1',completed:true},{...bar(prev+60),interval:'I1',completed:true},{...bar(prev+5),interval:'I1',completed:true},{...bar(1e15),interval:'I1',completed:true}]);
  expect(parseChartStreamEvent('data: '+JSON.stringify(raw),'SENSEX','IN')?.type).toBe('quote');
  expect(parseChartStreamEvent('data: '+JSON.stringify(raw),'TCS','IN')).toBeNull();
  const q=verifiedChartQuote(raw,'SENSEX','IN',ms(stamp)+1000)!;
  const actual=verifiedStreamCandles(raw.ohlc,q,'1m','IN',history);
  expect(actual.length).toBe(1);expect(actual[0]).toMatchObject({completed:true,bar:{time:prev,open:100,high:106,low:97,close:104,volume:1300}});
  expect(verifiedStreamCandles(raw.ohlc,q,'5m','IN',history)).toEqual([]);
  expect(verifiedStreamCandles(raw.ohlc,q,'1m','IN',{source:'angelone',price_basis:'provider_reported_ohlc'})).toEqual([]);
  const wrong={...bar(prev),interval:'I1',completed:false};expect(verifiedStreamCandles([wrong],q,'1m','IN',history)).toEqual([]);
  const day={...bar(ms('2026-12-27T18:30:00Z')/1000,91,111,90,110),volume:null,interval:'1d',completed:false};
  const daily=verifiedStreamCandles([day],q,'1D','IN',history);expect(daily[0].bar.time).toBe('2026-12-28');expect(Number.isNaN(daily[0].bar.volume)).toBeTruthy();
  expect(mergeStreamCandles(actual,[{...actual[0],completed:false}],'2026-12-28')[0].completed).toBeTruthy();
  expect(verifiedChartQuote(raw,'SENSEX','IN',ms(stamp)-1000)).not.toBeNull(); // bounded client clock skew
  for(const symbol of ['RELIANCE','TCS','HDFCBANK'])expect(verifiedChartQuote(rawQuote(symbol,120),symbol,'IN',ms(stamp)+1000)?.price).toBe(120);
});

test('selected native chart uses one owner-authenticated broker stream, suppresses REST while healthy, preserves pan, reconnects and cleans up',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.clock.install({time:new Date('2026-12-28T04:33:50Z')});await page.clock.pauseAt(new Date('2026-12-28T04:34:10Z'));
  await page.addInitScript(()=>{
    sessionStorage.setItem('algo_trading_api_token','offline-owner-token');
    const realFetch=window.fetch.bind(window);let current:ReadableStreamDefaultController<Uint8Array>|null=null;
    const opened:Array<{symbol:string|null;authorization:string|null;url:string}>=[];let stopped=0;
    const encoder=new TextEncoder();
    (window as any).__streamFixture={opened,getStopped:()=>stopped,emit:(event:unknown)=>{if(!current)throw Error('No open stream');current.enqueue(encoder.encode('data: '+JSON.stringify(event)+'\n\n'));}};
    window.fetch=(input,init)=>{
      const url=new URL(input instanceof Request?input.url:String(input),location.origin);
      if(url.pathname!=='/api/market/chart-stream')return realFetch(input,init);
      opened.push({symbol:url.searchParams.get('symbol'),authorization:new Headers(init?.headers).get('Authorization'),url:url.pathname+url.search});
      let own:ReadableStreamDefaultController<Uint8Array>|null=null;let closed=false;
      const stop=()=>{if(closed)return;closed=true;stopped++;if(current===own)current=null;try{own?.close();}catch{} };
      const body=new ReadableStream<Uint8Array>({start(c){own=c;current=c;init?.signal?.addEventListener('abort',stop,{once:true});},cancel(){stop();}});
      return Promise.resolve(new Response(body,{status:200,headers:{'Content-Type':'text/event-stream'}}));
    };
  });
  let polls=0;
  await page.route(u=>!['localhost','127.0.0.1'].includes(u.hostname),r=>r.abort());
  await page.route(u=>u.pathname.startsWith('/api/'),async r=>{
    const p=new URL(r.request().url());const market=p.searchParams.get('market')||'IN';const regime={market,status:'UNKNOWN',index_symbol:'',last_close:0,sma50:0,sma200:0,allows_entries:false,detail:'Offline fixture'};
    if(p.pathname==='/api/plan')return r.fulfill({json:{market,regime,signals:[],shadow_signals:[],candidate_opportunities:[],pre_breakout_watchlist:[],data_warnings:[],universe_size:0,passed_filters:0}});
    if(p.pathname==='/api/regime')return r.fulfill({json:regime});
    if(p.pathname==='/api/value-radar')return r.fulfill({json:{ideas:[],summary:{}}});
    if(p.pathname==='/api/quotes'){
      if(p.searchParams.get('symbols')==='SENSEX'){polls++;const t=await page.evaluate(()=>new Date(Date.now()).toISOString());return r.fulfill({json:{SENSEX:rawQuote('SENSEX',115,t)}});}
      return r.fulfill({json:{}});
    }
    if(p.pathname.includes('/bars/')){
      const tf=p.searchParams.get('tf');const symbol=decodeURIComponent(p.pathname.split('/').pop()!);
      const bars=tf==='1m'?Array.from({length:50},(_,i)=>bar(ms('2026-12-28T03:45:00Z')/1000+i*60)):[bar('2026-12-24'),bar('2026-12-28')];
      return r.fulfill({json:{symbol,market,provider:'upstox',feed_status:'LIVE',market_open:true,history:{...history,status:'READY',has_more:false},current_price:101,bars}});
    }
    if(p.pathname==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});return r.fulfill({json:[]});
  });
  const opened=()=>page.evaluate(()=>(window as any).__streamFixture.opened as Array<{symbol:string;authorization:string;url:string}>);
  const stopped=()=>page.evaluate(()=>(window as any).__streamFixture.getStopped() as number);
  const emit=(event:unknown)=>page.evaluate(event=>(window as any).__streamFixture.emit(event),event);
  const price=async(symbol:string,value:number,ohlc:unknown[]=[])=>{
    const t=await page.evaluate(()=>new Date(Date.now()-500).toISOString());await emit(rawQuote(symbol,value,t,ohlc));
  };
  await page.goto('/');await page.getByTestId('market-pulse-SENSEX').click();const modal=page.getByRole('dialog');await expect(modal.getByTestId('chart-ready')).toBeVisible();
  await expect(modal.getByTestId('chart-modal-exchange')).toHaveText('BSE');await expect(modal.getByTestId('chart-header-exchange')).toHaveText('BSE');
  await expect.poll(async()=>(await opened()).length).toBe(1);expect((await opened())[0]).toMatchObject({symbol:'SENSEX',authorization:'Bearer offline-owner-token',url:'/api/market/chart-stream?symbol=SENSEX&market=IN'});
  await modal.getByRole('button',{name:'1m',exact:true}).click();await expect(modal.getByTestId('chart-active-candle')).toHaveAttribute('data-candle-time',String(ms('2026-12-28T04:34:00Z')/1000));expect((await opened()).length).toBe(1);
  await price('^BSESN',105);await expect(modal.getByTestId('chart-live-price')).toHaveText('105.00');await expect(modal.getByTestId('chart-active-candle')).toContainText('C: 105.00');await expect(modal.getByTestId('chart-live-sampling')).toContainText('authenticated broker stream');
  const originalCanvas=await modal.getByTestId('chart-ready').locator('canvas').first().elementHandle();
  // Continue actual normalized frames for >30s; the selected-symbol REST poll must stay at zero.
  for(const value of [106,107,108]){await page.clock.fastForward(10_000);await price('SENSEX',value);await expect(modal.getByTestId('chart-live-price')).toHaveText(value.toFixed(2));}
  expect(polls).toBe(0);expect(await modal.getByTestId('chart-ready').locator('canvas').first().evaluate((node,other)=>node===other,originalCanvas)).toBeTruthy();
  await page.clock.fastForward(10_000);await price('SENSEX',109);await expect(modal.getByTestId('chart-live-price')).toHaveText('109.00');
  await page.clock.fastForward(15_000);
  const closed=ms('2026-12-28T04:34:00Z')/1000;
  await price('SENSEX',110,[{...bar(closed,100,109,97,108,1300),interval:'I1',completed:true}]);
  await expect(modal.getByTestId('chart-live-price')).toHaveText('110.00');await expect(modal.getByTestId('chart-active-candle')).toHaveAttribute('data-candle-time',String(closed+60));await expect(modal.getByTestId('chart-active-candle')).toContainText('110.00');await expect(modal.getByText('50 Provider Bars · 1 sampled',{exact:true})).toBeVisible();expect(polls).toBe(0);
  // Zoom/pan away from latest; a live stream event must not remount the canvas or snap to newest.
  const chart=modal.getByTestId('chart-ready');const box=(await chart.boundingBox())!;
  await page.mouse.move(box.x+box.width*.25,box.y+Math.min(80,box.height/2));await page.mouse.wheel(0,-900);await page.clock.fastForward(200);
  await page.mouse.down();await page.mouse.move(box.x+box.width*.75,box.y+Math.min(80,box.height/2),{steps:8});await page.mouse.up();await page.clock.fastForward(200);
  const from=await chart.getAttribute('data-view-from'),to=await chart.getAttribute('data-view-to');
  expect(Number(to)).toBeLessThan(closed+60);
  await page.clock.fastForward(1000);await price('SENSEX',112);await expect(modal.getByTestId('chart-live-price')).toHaveText('112.00');
  expect(await chart.getAttribute('data-view-from')).toBe(from);expect(await chart.getAttribute('data-view-to')).toBe(to);
  // CSS fallback (mobile browser denying native fullscreen), responsive rotation,
  // same candle canvas/subscription and date range, all native chart controls intact.
  await page.evaluate(()=>{(window as any).__requestFullscreenBefore=HTMLElement.prototype.requestFullscreen;HTMLElement.prototype.requestFullscreen=function(){return Promise.reject(new Error('offline mobile fullscreen denied'));};});
  const maximize=modal.getByRole('button',{name:'Maximize chart'});
  await expect(maximize).toHaveCount(1);
  await maximize.click();await expect(modal).toHaveAttribute('data-fullscreen','true');
  const layout=async(width:number,height:number)=>{
    await page.setViewportSize({width,height});await page.clock.fastForward(500);
    const bounds=(await modal.boundingBox())!;const c=(await chart.boundingBox())!;
    const tz=(await modal.getByTestId('chart-timezone').boundingBox())!;
    expect(bounds.width).toBeGreaterThanOrEqual(width-2);expect(bounds.height).toBeGreaterThanOrEqual(height-2);
    expect(c.height).toBeGreaterThan(height*.35);expect(c.y+c.height).toBeLessThanOrEqual(height+1);
    expect(tz.y+tz.height).toBeLessThanOrEqual(height+1);
    const timeAxis=(await chart.locator('tr').last().boundingBox())!;
    expect(timeAxis.y+timeAxis.height).toBeLessThanOrEqual(height+1);
    expect(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.scrollHeight<=el.clientHeight+1)).toBeTruthy();
    expect(await chart.locator('canvas').first().evaluate((node,other)=>node===other,originalCanvas)).toBeTruthy();
  };
  await layout(390,844);await layout(844,390);
  await expect(modal.getByTestId('chart-timezone')).toHaveText('IST (UTC+5:30)');
  await modal.getByRole('button',{name:'Tools & data +'}).click();await expect(modal.getByTestId('chart-live-sampling')).toBeVisible();
  await modal.getByRole('button',{name:'Tools & data −'}).click();
  await page.clock.fastForward(1000);await price('SENSEX',113);
  await expect(modal.getByTestId('chart-live-price')).toHaveText('113.00');expect((await opened()).length).toBe(1);
  await page.keyboard.press('Escape');await expect(modal).toHaveAttribute('data-fullscreen','false');await expect(modal).toBeVisible();
  await page.setViewportSize({width:390,height:844});await page.clock.fastForward(500);
  expect(await chart.getAttribute('data-view-from')).toBe(from);expect(await chart.getAttribute('data-view-to')).toBe(to);
  // Fit changes zoom only; it never toggles fullscreen.
  await modal.getByRole('button',{name:'Fit chart to loaded candles'}).click();
  await page.clock.fastForward(500);await expect(modal).toHaveAttribute('data-fullscreen','false');await expect.poll(async()=>Number(await chart.getAttribute('data-view-to'))).toBeGreaterThan(Number(to));
  // Actual Chromium fullscreen API, not an injected mock. Exit restores the modal.
  await page.evaluate(()=>{HTMLElement.prototype.requestFullscreen=(window as any).__requestFullscreenBefore;});
  await page.setViewportSize({width:1280,height:800});
  await maximize.click();await expect(modal).toHaveAttribute('data-fullscreen','true');
  await expect.poll(()=>page.evaluate(()=>document.fullscreenElement?.getAttribute('role'))).toBe('dialog');
  await expect(modal.getByTestId('chart-timezone')).toBeVisible();
  const desktop=await page.evaluate(()=>({w:innerWidth,h:innerHeight}));const fullBounds=(await modal.boundingBox())!;
  expect(fullBounds.width).toBeGreaterThanOrEqual(desktop.w-2);expect(fullBounds.height).toBeGreaterThanOrEqual(desktop.h-2);
  const axisBounds=(await chart.locator('tr').last().boundingBox())!;expect(axisBounds.y+axisBounds.height).toBeLessThanOrEqual(desktop.h+1);
  await modal.getByRole('button',{name:'Exit Fullscreen'}).click();
  await expect.poll(()=>page.evaluate(()=>document.fullscreenElement===null)).toBeTruthy();
  await expect(modal).toHaveAttribute('data-fullscreen','false');expect((await opened()).length).toBe(1);
  await page.setViewportSize({width:390,height:844});
  // An explicit transport failure permits the bounded REST fallback and reconnect.
  await emit({type:'status',status:'DISCONNECTED',symbol:'SENSEX',market:'IN',provider:'upstox'});
  await expect(modal.getByTestId('chart-live-price')).toHaveText('115.00');expect(polls).toBe(1);
  await page.clock.fastForward(5000);await expect.poll(async()=>(await opened()).length).toBe(2);
  await price('SENSEX',116);await expect(modal.getByTestId('chart-live-price')).toHaveText('116.00');
  // Hidden tab tears down the selected stream and does not poll or reconnect.
  await page.evaluate(()=>{Object.defineProperty(document,'visibilityState',{configurable:true,get:()=> 'hidden'});document.dispatchEvent(new Event('visibilitychange'));});
  await expect.poll(stopped).toBeGreaterThanOrEqual(2);const count=polls;await page.clock.fastForward(30_000);expect((await opened()).length).toBe(2);expect(polls).toBe(count);
  await page.evaluate(()=>{Object.defineProperty(document,'visibilityState',{configurable:true,get:()=> 'visible'});document.dispatchEvent(new Event('visibilitychange'));});
  await expect.poll(async()=>(await opened()).length).toBe(3);await price('SENSEX',117);await expect(modal.getByTestId('chart-live-price')).toHaveText('117.00');
  await modal.getByRole('button',{name:'Close (Esc)'}).click();await expect.poll(stopped).toBeGreaterThanOrEqual(3);
  for(const symbol of ['RELIANCE','TCS','HDFCBANK']){
    await page.getByTestId(`market-pulse-${symbol}`).click();await expect(modal.getByTestId('chart-ready')).toBeVisible();
    await expect(modal.getByTestId('chart-modal-exchange')).toHaveText('NSE');await expect(modal.getByTestId('chart-header-exchange')).toHaveText('NSE');
    await expect.poll(async()=>(await opened()).at(-1)?.symbol).toBe(symbol);
    // Edge-to-edge modal opens under the pointer. Move off the plot so this
    // asserts the latest quote/candle, not intentional blank-space inspection.
    await modal.getByRole('button',{name:'Close (Esc)'}).hover();await page.clock.fastForward(250);
    await price(symbol,120);await expect(modal.getByTestId('chart-live-price')).toHaveText('120.00');
    await expect(modal.getByTestId('chart-active-candle')).toContainText('C: 120.00');
    await modal.getByRole('button',{name:'Close (Esc)'}).click();
  }
  const final=(await opened()).length;await page.clock.fastForward(25_000);expect((await opened()).length).toBe(final);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
});
