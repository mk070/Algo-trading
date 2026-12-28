import { expect, test, type Page } from '@playwright/test';

const marketTime = new Date('2026-12-28T05:00:00Z');
const symbols = Array.from({length:80}, (_,i) => 'FIXTURE' + String(i).padStart(2,'0'));
const price = 1234.56;

async function setup(page:Page, unavailableStream=false) {
  await page.clock.setFixedTime(marketTime);
  await page.addInitScript((unavailableStream) => {
    sessionStorage.setItem('algo_trading_api_token','fixture-owner');
    const original=window.fetch.bind(window);
    const requests:any[]=[];
    let streamController:ReadableStreamDefaultController<Uint8Array>|null = null;
    const send=(raw:any)=>{streamController?.enqueue(new TextEncoder().encode('data: '+JSON.stringify(raw)+'\n\n'));};
    (window as any).__visibleTest={requests,send};
    window.fetch=async (input:RequestInfo|URL,init?:RequestInit)=>{
      const url = new URL(typeof input==='string'?input:input instanceof URL?input.href:input.url,location.origin);
      if(url.pathname==='/api/market/quote-stream'){
        if(unavailableStream)return new Response('Unavailable',{status:404,headers:{'content-type':'text/plain'}});
        const record={symbols:(url.searchParams.get('symbols')||'').split(','),auth:new Headers(init?.headers).get('authorization'),aborted:false};
        requests.push(record);
        let own:ReadableStreamDefaultController<Uint8Array>;
        const body=new ReadableStream<Uint8Array>({start(controller){own=controller;streamController=controller;},cancel(){record.aborted=true;}});
        init?.signal?.addEventListener('abort',()=>{record.aborted=true;try{own.close();}catch{}},{once:true});
        return new Response(body,{headers:{'content-type':'text/event-stream'}});
      }
      return original(input,init);
    };
  },unavailableStream);
  const restRequests:string[][]=[];
  const metadataFlags:(string|null)[]=[];
  await page.route(url => !['localhost','127.0.0.1'].includes(url.hostname), route=>route.abort());
  await page.route(url=>url.pathname.startsWith('/api/'), route=>{
    const url=new URL(route.request().url());
    const market=url.searchParams.get('market')||'IN';
    const regime={market,status:'UNKNOWN',index_symbol:'^NSEI',last_close:25000,sma50:0,sma200:0,allows_entries:false,detail:'Fixture'};
    if(url.pathname==='/api/regime')return route.fulfill({json:regime});
    if(url.pathname==='/api/plan')return route.fulfill({json:{market,regime,signals:[],shadow_signals:[],candidate_opportunities:[],pre_breakout_watchlist:[],data_warnings:[],universe_size:0,passed_filters:0}});
    if(url.pathname==='/api/portfolio/status')return route.fulfill({json:{configured:false,authenticated:false}});
    if(url.pathname==='/api/stream')return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    if(url.pathname==='/api/quotes'){
      const list=(url.searchParams.get('symbols')||'').split(',');
      restRequests.push(list);
      return route.fulfill({json:{}});
    }
    if(url.pathname==='/api/watchlists')return route.fulfill({json:[{id:10,name:'Visible-only list',market:'IN',items_count:symbols.length,is_default:true}]});
    if(url.pathname==='/api/watchlists/10/items'){
      metadataFlags.push(url.searchParams.get('include_quotes'));
      return route.fulfill({json:{watchlist:{id:10,market:'IN'},items:symbols.map((symbol,i)=>({id:i+1,symbol,exchange:'NSE',source:'APP_MANUAL',last_price:null,day_change_pct:null,day_volume:null,freshness:'UNAVAILABLE',is_realtime:false,market_session_open:true,setup:'MONITORING',state:'WATCHLIST',filter_category:'NO_SETUP'}))}});
    }
    return route.fulfill({json:[]});
  });
  return {restRequests,metadataFlags};
}

async function activeRequests(page:Page) {
  return page.evaluate(()=>(window as any).__visibleTest.requests.filter((r:any)=>!r.aborted));
}

test('one authenticated stream only for visible union, no hidden watchlist polling, release on scroll and tab hide', async ({page}) => {
  const state=await setup(page);
  await page.goto('/watchlist');
  await expect(page.getByText('FIXTURE00',{exact:true})).toBeVisible();
  await expect.poll(async()=> (await activeRequests(page)).length).toBe(1);
  await expect.poll(async()=> (await activeRequests(page))[0]?.symbols.includes('FIXTURE00')).toBe(true);
  const first=(await activeRequests(page))[0];
  expect(first.auth).toBe('Bearer fixture-owner');
  expect(first.symbols.length).toBeLessThanOrEqual(40);
  expect(new Set(first.symbols).size).toBe(first.symbols.length);
  expect(first.symbols).not.toContain('FIXTURE79');
  expect(state.metadataFlags).toEqual(['false']);
  await page.evaluate(({price})=>{
    (window as any).__visibleTest.send({type:'quote',symbol:'FIXTURE00',instrument_key:'NSE_EQ|fixture0',market:'IN',provider:'upstox',price,
      realtime:true,freshness:'FRESH',market_session_open:true,exchange_ts:new Date(Date.now()-1000).toISOString(),prev_close:1200,change:34.56,change_pct:2.88});
  },{price});
  const row=page.getByRole('row').filter({has:page.getByText('FIXTURE00',{exact:true})});
  await expect(row).toContainText('1,234.56');
  await expect(row).toContainText('FRESH');
  await page.getByText('FIXTURE79',{exact:true}).scrollIntoViewIfNeeded();
  await expect.poll(async()=> (await activeRequests(page))[0]?.symbols.includes('FIXTURE79')).toBe(true);
  expect((await activeRequests(page)).length).toBe(1);
  expect((await activeRequests(page))[0].symbols).not.toContain('FIXTURE00');
  expect(state.restRequests.flat()).not.toContain('FIXTURE40'); // jumping directly did not subscribe every intervening row
  await page.evaluate(()=>{
    const modal=document.createElement('div'); modal.id='fixture-covered'; modal.style.cssText='position:fixed;inset:0;z-index:9999;background:black'; document.body.append(modal); modal.click();
  });
  await expect.poll(async()=> (await activeRequests(page)).length).toBe(0);
  await page.evaluate(()=>document.getElementById('fixture-covered')?.remove());
  await expect.poll(async()=> (await activeRequests(page)).length).toBe(1);
  await page.evaluate(()=>{
    Object.defineProperty(document,'visibilityState',{configurable:true,get:()=> 'hidden'});
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await expect.poll(async()=> (await activeRequests(page)).length).toBe(0);
});

test('positions and holdings derive only fresh display P&L from visible verified ticks; record exit requires actual fill', async ({page})=>{
  await setup(page);
  let posMetadata = '', holdingsMetadata = '';
  await page.route(url=>url.pathname==='/api/positions',route=>{
    posMetadata=new URL(route.request().url()).searchParams.get('include_quotes')||'';
    return route.fulfill({json:[{id:1,symbol:'INFY',market:'IN',source:'MANUAL',mode:'PAPER',entry_date:'2026-12-21',entry_price:1500,qty:10,initial_stop:1400,active_stop:1400,target1:1700,status:'OPEN',current_price:null,unrealized_pnl:null,unrealized_pct:null,unrealized_r:null,days_held:5}]});
  });
  await page.route(url=>url.pathname==='/api/portfolio/valuation',route=>{
    holdingsMetadata=new URL(route.request().url()).searchParams.get('include_quotes')||'';
    return route.fulfill({json:{summary:{is_authenticated:true,total_invested:300,available_cash:20,total_account_equity:320,broker_reported_value:330,calculated_live_value:null,calculated_live_pnl:null},holdings:[{symbol:'TCS',exchange:'NSE',quantity:3,average_price:100,broker_reported:{last_price:110,pnl:30},calculated:{last_price:null,pnl:null}}]}});
  });
  await page.goto('/positions');
  const manual = page.locator('[data-live-quote-scope=portfolio][data-live-quote-symbol=INFY]');
  await manual.scrollIntoViewIfNeeded();
  await expect.poll(async()=> (await activeRequests(page))[0]?.symbols.includes('INFY')).toBe(true);
  expect(posMetadata).toBe('false');
  expect(holdingsMetadata).toBe('false');
  await expect(manual).not.toContainText('0.00%');
  await page.evaluate(()=>{
    (window as any).__visibleTest.send({type:'quote',symbol:'INFY',instrument_key:'NSE_EQ|fixture-infy',market:'IN',provider:'upstox',price:1600,realtime:true,freshness:'FRESH',market_session_open:true,exchange_ts:new Date(Date.now()-1000).toISOString()});
  });
  await expect(manual).toContainText('1,600.00');
  await expect(manual).toContainText('+1,000.00');
  await manual.getByRole('button',{name:'Record Exit'}).click();
  await expect(page.locator('input[placeholder="Enter actual executed fill price"]')).toHaveValue('');
  await expect(page.getByRole('button',{name:'Record Exit & Save to Journal'})).toBeDisabled();
  await page.getByRole('button',{name:'Cancel',exact:true}).click();
  const holding=page.locator('[data-live-quote-scope=portfolio][data-live-quote-symbol=TCS]');
  await holding.scrollIntoViewIfNeeded();
  await expect.poll(async()=> (await activeRequests(page))[0]?.symbols.includes('TCS')).toBe(true);
  await page.evaluate(()=>{
    (window as any).__visibleTest.send({type:'quote',symbol:'TCS',instrument_key:'NSE_EQ|fixture-tcs',market:'IN',provider:'upstox',price:120,realtime:true,freshness:'FRESH',market_session_open:true,exchange_ts:new Date(Date.now()-1000).toISOString()});
  });
  await expect(holding).toContainText('110.00');
  await expect(holding).toContainText('120.00');
  await expect(holding).toContainText('+60.00');
});

async function positionFixture(page:Page, stale:boolean) {
  await page.route(url=>url.pathname==='/api/positions',route=>route.fulfill({json:[{id:1,symbol:'INFY',market:'IN',source:'MANUAL',mode:'PAPER',entry_date:'2026-12-21',entry_price:1500,qty:10,initial_stop:1400,active_stop:1400,target1:1700,status:'OPEN',current_price:null,unrealized_pnl:null,unrealized_pct:null,unrealized_r:null,days_held:5}]}));
  await page.route(url=>url.pathname==='/api/portfolio/valuation',route=>route.fulfill({json:{summary:{is_authenticated:false},holdings:[]}}));
  await page.route(url=>url.pathname==='/api/quotes',async route=>{
    const keys=(new URL(route.request().url()).searchParams.get('symbols')||'').split(',');
    const timestamp=await page.evaluate(()=>new Date(Date.now()-500).toISOString());
    return route.fulfill({json:Object.fromEntries(keys.map(symbol=>[symbol,{symbol,market:'IN',provider:'upstox',price:1510,exchange_ts:timestamp,freshness:stale?'STALE':'FRESH',realtime:true,market_session_open:true}]))});
  });
}

test('stale positive snapshot cannot calculate position P&L; queued tick after 15:30 cannot become live',async({page})=>{
  await setup(page);
  await page.clock.setFixedTime(new Date('2026-12-28T09:59:50Z'));
  await positionFixture(page,true);
  await page.goto('/positions');
  const row=page.locator('[data-live-quote-scope=portfolio][data-live-quote-symbol=INFY]');
  await row.scrollIntoViewIfNeeded();
  await expect(row).toContainText('1,510.00');
  await expect(row).toContainText('STALE');
  await expect(row.getByRole('cell').nth(7)).toHaveText('—');
  await expect.poll(async()=> (await activeRequests(page))[0]?.symbols.includes('INFY')).toBe(true);
  await page.evaluate(()=>{
    (window as any).__visibleTest.send({type:'quote',symbol:'INFY',instrument_key:'NSE_EQ|fixture-infy',market:'IN',provider:'upstox',price:1600,realtime:true,freshness:'FRESH',market_session_open:true,exchange_ts:new Date(Date.now()-500).toISOString()});
  });
  await expect(row.getByRole('cell').nth(7)).toContainText('+1,000.00');
  await page.clock.setFixedTime(new Date('2026-12-28T10:00:00.100Z')); // 15:30 exact cutoff
  await page.evaluate(()=>{
    try{(window as any).__visibleTest.send({type:'quote',symbol:'INFY',instrument_key:'NSE_EQ|fixture-infy',market:'IN',provider:'upstox',price:1700,realtime:true,freshness:'FRESH',market_session_open:true,exchange_ts:'2026-12-28T09:59:59.900Z'});}catch{ /* the exact cutoff may already have aborted it */ }
  });
  await expect(row).toContainText('1,600.00');
  await expect(row).not.toContainText('1,700.00');
  await expect(row).toContainText('MARKET CLOSED');
  await expect(row).not.toContainText('FRESH');
  await expect(row.getByRole('cell').nth(7)).toHaveText('—');
  await expect.poll(async()=> (await activeRequests(page)).length).toBe(0);
});

test('cached formerly fresh REST quote expires at exact close even with no stream connection',async({page})=>{
  await setup(page,true);
  await page.clock.setFixedTime(new Date('2026-12-28T09:59:50Z'));
  await positionFixture(page,false);
  await page.goto('/positions');
  const row=page.locator('[data-live-quote-scope=portfolio][data-live-quote-symbol=INFY]');
  await row.scrollIntoViewIfNeeded();
  await expect(row).toContainText('1,510.00');
  await expect(row.getByRole('cell').nth(7)).toContainText('+100.00');
  await page.clock.setFixedTime(new Date('2026-12-28T10:00:00.100Z'));
  await expect(row).toContainText('1,510.00');
  await expect(row).toContainText('MARKET CLOSED');
  await expect(row).not.toContainText('FRESH');
  await expect(row.getByRole('cell').nth(7)).toHaveText('—');
});
