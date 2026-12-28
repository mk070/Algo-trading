import { expect, test } from '@playwright/test';
import { applyCandleSample, chartSymbolIdentity, displayCandleSamples, findChartQuote, reconcileCandleSamples, sampleBucket, verifiedChartQuote } from '../src/components/liveCandleSamples';
import type { CandleBar } from '../src/api/client';
const history={source:'upstox',price_basis:'provider_reported_ohlc'};
const ms=(x:string)=>Date.parse(x);
const candle=(time:string|number,open=100,high=103,low=98,close=101,volume=1000):CandleBar=>({time,open,high,low,close,volume});
const quote=(symbol:string,price:number,stamp:string,extra:Record<string,unknown>={})=>({symbol,market:'IN',provider:'upstox',price,exchange_ts:stamp,received_ts:stamp,freshness:'FRESH',realtime:true,market_session_open:true,...extra});
const verified=(symbol:string,price:number,stamp:string)=>verifiedChartQuote(quote(symbol,price,stamp),symbol,'IN',ms(stamp)+500)!;

test('quote identity and freshness reject another market/exchange, stale/unverified/future and invalid provider',()=>{
  const now=ms('2026-12-28T04:30:01Z');const stamp='2026-12-28T04:30:00Z';
  expect(chartSymbolIdentity('BSE:SENSEX','IN')).toBe('BSE:SENSEX');
  expect(chartSymbolIdentity('NSE:SENSEX','IN')).toBeNull();
  expect(chartSymbolIdentity('BSE:RELIANCE','IN')).not.toBe(chartSymbolIdentity('RELIANCE','IN'));
  expect(findChartQuote({'BSE:SENSEX':quote('^BSESN',120,stamp)},'SENSEX','IN',now)?.price).toBe(120);
  expect(findChartQuote({'SENSEX':quote('TCS',999,stamp)},'SENSEX','IN',now)).toBeNull();
  for(const extra of [{market:'US'},{freshness:'STALE'},{freshness:'DELAYED'},{realtime:false},{is_stale:true},{market_session_open:false},{provider:'yfinance'},{exchange_ts:'2026-12-28T04:29:30Z'},{exchange_ts:'2026-12-28T04:30:02Z'},{exchange_ts:'2026-12-28T04:30:00'},{exchange_ts:null}])expect(verifiedChartQuote(quote('TCS',120,stamp,extra),'TCS','IN',now)).toBeNull();
  expect(verifiedChartQuote(quote('TCS',120,'2026-12-25T04:30:00Z'),'TCS','IN',now)).toBeNull();
  expect(verifiedChartQuote(quote('TCS',120,'2026-12-27T04:30:00Z'),'TCS','IN',ms('2026-12-27T04:30:01Z'))).toBeNull();
  const usa={...quote('AAPL',210,'2026-12-28T14:30:00Z'),market:'US',provider:'alpaca_iex'};
  expect(verifiedChartQuote(usa,'AAPL','US',ms('2026-12-28T14:30:01Z'))?.price).toBe(210);
});

test('IST buckets preserve source candles and append only observed current buckets, without fabricated volume or indicators',()=>{
  expect(sampleBucket(ms('2026-12-28T04:29:59Z'),'1h','IN')).toBe(ms('2026-12-28T03:45:00Z')/1000);
  expect(sampleBucket(ms('2026-12-28T04:30:02Z'),'15m','IN')).toBe(ms('2026-12-28T04:30:00Z')/1000);
  expect(sampleBucket(ms('2026-12-28T04:30:02Z'),'1D','IN')).toBe('2026-12-28');
  expect(sampleBucket(ms('2026-12-30T04:30:02Z'),'1W','IN')).toBe('2026-12-28');
  expect(sampleBucket(ms('2026-07-01T13:31:01Z'),'1h','US')).toBe(ms('2026-07-01T13:30:00Z')/1000);
  const old=ms('2026-12-28T04:29:00Z')/1000,next=ms('2026-12-28T04:30:00Z')/1000;
  const base=[candle(old)];let samples=applyCandleSample([],verified('RELIANCE',105,'2026-12-28T04:29:50Z'),'1m','IN',history,base)!;
  samples=applyCandleSample(samples,verified('RELIANCE',97,'2026-12-28T04:29:55Z'),'1m','IN',history,base)!;
  const display=displayCandleSamples(base,samples);expect(display[0]).toMatchObject({open:100,high:105,low:97,close:97,sampled:true});
  expect(Number.isNaN(display[0].volume)).toBeTruthy();expect(base[0].close).toBe(101);expect(base[0].volume).toBe(1000);
  expect(applyCandleSample(samples,verified('RELIANCE',999,'2026-12-28T04:29:51Z'),'1m','IN',history,base)).toBe(samples);
  samples=applyCandleSample(samples,verified('RELIANCE',110,'2026-12-28T04:30:05Z'),'1m','IN',history,base)!;
  expect(displayCandleSamples(base,samples)[1]).toMatchObject({time:next,open:110,high:110,low:110,close:110,sampled:true});
  const authoritative=[candle(old,100,106,95,104),candle(next,108,112,107,109)];
  const rec=reconcileCandleSamples(samples,authoritative,'1m','IN',history,true,ms('2026-12-28T04:30:20Z'));
  expect(rec.length).toBe(1);const reconciled=displayCandleSamples(authoritative,rec);
  expect(reconciled[0]).toEqual(authoritative[0]);expect(reconciled[1]).toMatchObject({open:108,high:112,low:107,close:110,sampled:true});
  expect(reconcileCandleSamples(samples,authoritative,'1m','IN',history,false)).toEqual([]);
  for(const incompatible of [{source:'persisted:upstox',price_basis:'stored_provider_ohlc'},{source:'angelone',price_basis:'provider_reported_ohlc'},{source:'upstox',price_basis:'unknown'}])expect(applyCandleSample([],verified('TCS',110,'2026-12-28T04:30:05Z'),'1m','IN',incompatible,base)).toBeNull();
  const daily=[candle('2026-12-24')];const daySample=applyCandleSample([],verified('TCS',110,'2026-12-28T04:30:05Z'),'1D','IN',history,daily)!;
  expect(displayCandleSamples(daily,daySample).map(x=>x.time)).toEqual(['2026-12-24','2026-12-28']);expect(daily[0].close).toBe(101);
});

test('actual native mobile Sensex chart updates LTP and current candle together, rolls over and cleans up on chart close',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.clock.install({time:new Date('2026-12-28T04:28:50Z')});
  await page.clock.pauseAt(new Date('2026-12-28T04:29:10Z'));
  let scopePolls=0,mode:'VALID'|'WRONG'|'STALE'='VALID';
  await page.route(u=>!['localhost','127.0.0.1'].includes(u.hostname),r=>r.abort());
  await page.route(u=>u.pathname.startsWith('/api/'),async r=>{
    const p=new URL(r.request().url());const market=p.searchParams.get('market')||'IN';
    const regime={market,status:'UNKNOWN',index_symbol:'',last_close:0,sma50:0,sma200:0,allows_entries:false,detail:'Offline fixture'};
    if(p.pathname==='/api/plan')return r.fulfill({json:{market,regime,signals:[],shadow_signals:[],candidate_opportunities:[],pre_breakout_watchlist:[],data_warnings:[],universe_size:0,passed_filters:0}});
    if(p.pathname==='/api/regime')return r.fulfill({json:regime});
    if(p.pathname==='/api/value-radar')return r.fulfill({json:{ideas:[],summary:{}}});
    if(p.pathname==='/api/quotes'){
      const symbols=p.searchParams.get('symbols');
      if(symbols==='SENSEX'){
        scopePolls++;
        const stamp=await page.evaluate(()=>new Date(Date.now()-500).toISOString());
        const price=scopePolls===1?105:scopePolls===2?97:110;
        const raw=mode==='WRONG'?quote('TCS',999,stamp):mode==='STALE'?quote('^BSESN',999,stamp,{freshness:'STALE'}):quote('^BSESN',price,stamp);
        return r.fulfill({json:{'BSE:SENSEX':raw}});
      }
      return r.fulfill({json:{}});
    }
    if(p.pathname.includes('/bars/')){
      const tf=p.searchParams.get('tf');const symbol=decodeURIComponent(p.pathname.split('/').pop()!);
      const bars=tf==='1m'?Array.from({length:40},(_,i)=>candle(ms('2026-12-28T03:50:00Z')/1000+i*60)):[candle('2026-12-24'),candle('2026-12-28')];
      return r.fulfill({json:{symbol,market,provider:'upstox',feed_status:'LIVE',market_open:true,history:{...history,status:'READY',has_more:false},current_price:101,bars}});
    }
    if(p.pathname==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/');await page.getByTestId('market-pulse-SENSEX').click();
  const modal=page.getByRole('dialog');await expect(modal.getByTestId('chart-ready')).toBeVisible();
  await modal.getByRole('button',{name:'1m',exact:true}).click();
  await expect(modal.getByTestId('chart-active-candle')).toHaveAttribute('data-candle-time',String(ms('2026-12-28T04:29:00Z')/1000));
  const canvas=await modal.getByTestId('chart-ready').locator('canvas').first().elementHandle();
  await page.clock.fastForward(10_000);
  await expect(modal.getByTestId('chart-live-price')).toHaveText('105.00');
  await expect(modal.getByTestId('chart-active-candle')).toHaveAttribute('data-sampled','true');
  await expect(modal.getByTestId('chart-active-candle')).toContainText('C: 105.00');
  await expect(modal.getByTestId('chart-live-sampling')).toContainText('Live sampled candles');
  expect(await modal.getByTestId('chart-ready').locator('canvas').first().evaluate((node,other)=>node===other,canvas)).toBeTruthy();
  await page.clock.fastForward(10_000);
  await expect(modal.getByTestId('chart-live-price')).toHaveText('97.00');
  await expect(modal.getByTestId('chart-active-candle')).toContainText('H: 105.00');
  await expect(modal.getByTestId('chart-active-candle')).toContainText('L: 97.00');
  await page.clock.fastForward(35_000);
  await expect(modal.getByTestId('chart-active-candle')).toHaveAttribute('data-candle-time',String(ms('2026-12-28T04:30:00Z')/1000));
  await expect(modal.getByTestId('chart-live-price')).toHaveText('110.00');
  await expect(modal.getByTestId('chart-active-candle')).toContainText('O: 110.00');
  await expect(modal.getByTestId('chart-active-candle')).not.toContainText('Vol:');
  mode='WRONG';await page.clock.fastForward(10_000);await expect(modal.getByTestId('chart-live-price')).toHaveText('110.00');
  mode='STALE';await page.clock.fastForward(10_000);await expect(modal.getByTestId('chart-live-price')).toHaveText('110.00');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  // Background tabs should not poll. On visibility return, the same selected
  // chart resumes within the existing cadence (no burst or stale callback).
  await page.evaluate(()=>{Object.defineProperty(document,'visibilityState',{configurable:true,get:()=> 'hidden'});document.dispatchEvent(new Event('visibilitychange'));});
  const hiddenCount=scopePolls;await page.clock.fastForward(20_000);expect(scopePolls).toBe(hiddenCount);
  mode='VALID';await page.evaluate(()=>{Object.defineProperty(document,'visibilityState',{configurable:true,get:()=> 'visible'});document.dispatchEvent(new Event('visibilitychange'));});
  await expect.poll(()=>scopePolls).toBe(hiddenCount+1);
  await modal.getByRole('button',{name:'Close (Esc)'}).click();const before=scopePolls;
  await page.clock.fastForward(20_000);expect(scopePolls).toBe(before);
});
