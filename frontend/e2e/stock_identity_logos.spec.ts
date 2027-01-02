import { expect, test, type Page } from '@playwright/test';

async function setup(page: Page, brokenLogo = false) {
  const logoRequests: string[] = [];
  const external: string[] = [];
  await page.route(url => !['localhost', '127.0.0.1'].includes(url.hostname), async route => {
    external.push(route.request().url()); await route.abort();
  });
  await page.route('**/stock-logos/*.svg', async route => {
    const pathname = new URL(route.request().url()).pathname;
    logoRequests.push(pathname);
    if (brokenLogo && pathname.includes('hdfcbank')) return route.abort();
    await route.continue();
  });
  const rows = [
    { symbol: 'HDFCBANK', exchange: 'NSE' }, { symbol: 'BSE:TCS', exchange: 'BSE' },
    { symbol: 'RELIANCE', exchange: 'NSE' }, { symbol: 'NSE:SBIN.BO', exchange: 'NSE' },
    { symbol: 'INDUSINDBK', exchange: 'NSE' },
  ];
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/watchlists') return route.fulfill({json:[{id:1, name:'Logo fixture', market:'IN', is_default:true, items_count:rows.length}]});
    if (path === '/api/watchlists/1/items') return route.fulfill({json:{watchlist:{id:1,market:'IN'}, items:rows.map((row,i)=>({id:i+1,...row,source:'fixture',last_price:null,day_change_pct:null,day_volume:null,freshness:'UNAVAILABLE',is_realtime:false,setup:'NONE',state:'WATCHING',filter_category:'NO_SETUP'}))}});
    if (path === '/api/search') return route.fulfill({json:[{symbol:'TCS',name:'Tata Consultancy Services',sector:'IT',market:'IN',exchange:'NSE'},{symbol:'BSE:INFY',name:'BSE Infosys',sector:'IT',market:'IN',exchange:'BSE'},{symbol:'OTHER',name:'Unknown issuer',sector:'Other',market:'IN'}]});
    if (path === '/api/stream') return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    if (path === '/api/heatmap') return route.fulfill({json:{market:'IN',timestamp:'2026-12-30T05:00:00Z',total_stocks:2,advancing:2,declining:0,unchanged:0,unavailable:0,known_changes:2,fresh_changes:0,sectors:[{name:'Financial',count:2,known_changes:2,average_change_pct:2,stocks:['TCS','RELIANCE'].map(symbol=>({symbol,name:symbol,sector:'Financial',price:100,change_pct:2,change:2,volume:10,freshness:'DELAYED',is_realtime:false}))}]}});
    return route.fulfill({json:[]});
  });
  return { logoRequests, external };
}

test('mobile watchlist uses qualified local asset, honest fallback, no artwork tracking', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const {logoRequests,external} = await setup(page);
  await page.goto('/watchlist');
  const watch = page.getByRole('table');
  const hdfc = watch.locator('[data-stock-logo-symbol="HDFCBANK"]');
  const indus = watch.locator('[data-stock-logo-symbol="INDUSINDBK"]');
  await expect(hdfc).toHaveAttribute('data-stock-logo','asset');
  await expect(indus).toHaveAttribute('data-stock-logo','asset');
  const bse = watch.locator('[data-stock-logo-symbol="TCS"]');
  await expect(bse).toHaveAttribute('data-stock-logo','fallback');
  await expect(bse.locator('img')).toHaveCount(0);
  await expect(watch.locator('[data-stock-logo-symbol="RELIANCE"]')).toHaveAttribute('data-stock-logo','fallback');
  await expect(watch.locator('[data-stock-logo-symbol="SBIN"]')).toHaveAttribute('data-stock-logo','fallback');
  await expect(bse).toHaveAttribute('title', /issuer logo unavailable/);
  expect(await hdfc.locator('img').evaluate((image:HTMLImageElement) => image.complete && image.naturalWidth > 0)).toBe(true);
  expect(logoRequests).toContain('/stock-logos/nse-hdfcbank-03813e8a.svg');
  await expect(watch.locator('[data-stock-logo-symbol="SBIN"] img')).toHaveCount(0);
  expect(external.filter(url=>/logo|wikimedia/i.test(url))).toEqual([]);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
});

test('local image failure switches to equal footprint symbol badge and native heatmap inherits mapping', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await setup(page,true);
  await page.goto('/watchlist');
  const hdfc = page.getByRole('table').locator('[data-stock-logo-symbol="HDFCBANK"]');
  await expect(hdfc).toHaveAttribute('data-stock-logo','fallback');
  await expect(hdfc.locator('img')).toHaveCount(0);
  expect(await hdfc.evaluate(el => (el as HTMLElement).offsetWidth)).toBe(28);
  await page.goto('/heatmap');
  const tcs=page.getByRole('button',{name:'Open chart TCS',exact:true});
  await expect(tcs.locator('[data-stock-logo]')).toHaveAttribute('data-stock-logo','asset');
  await expect(page.getByRole('button',{name:'Open chart RELIANCE',exact:true}).locator('[data-stock-logo]')).toHaveAttribute('data-stock-logo','fallback');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
});


test('search presents the same verified identity badges without guessing exchange', async ({page}) => {
  test.setTimeout(180000);
  await page.setViewportSize({width:390,height:844});
  await setup(page);
  await page.goto('/');
  await page.locator('header').getByRole('button',{name:'Search stocks',exact:true}).click();
  const modal=page.getByRole('dialog',{name:'Instrument search'});
  await modal.getByRole('searchbox',{name:'Search symbol or company name'}).fill('test');
  await expect(modal.getByRole('button',{name:'Open TCS chart'}).locator('[data-stock-logo]')).toHaveAttribute('data-stock-logo','asset',{timeout:30000});
  await expect(modal.getByRole('button',{name:'Open BSE:INFY chart'}).locator('[data-stock-logo]')).toHaveAttribute('data-stock-logo','fallback');
  await expect(modal.getByRole('button',{name:'Open OTHER chart'}).locator('[data-stock-logo]')).toHaveAttribute('data-stock-logo','fallback');
});

test('configured CDN requests only exact qualified listings and preserves fallback footprint', async ({ page }) => {
  test.skip(!process.env.VITE_LOGO_DEV_PUBLISHABLE_KEY, 'Run with an offline fixture key to exercise CDN integration');
  await page.setViewportSize({ width: 390, height: 844 });
  await setup(page);
  const requests: string[] = [];
  await page.route('https://img.logo.dev/**', async route => {
    const url = new URL(route.request().url());
    requests.push(decodeURIComponent(url.pathname));
    expect(url.searchParams.get('fallback')).toBe('404');
    expect(url.searchParams.get('token')).toBe(process.env.VITE_LOGO_DEV_PUBLISHABLE_KEY);
    expect([...url.searchParams.keys()].sort()).toEqual(['fallback','format','size','token']);
    if (url.pathname === '/ticker/RELIANCE.NS') {
      return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64" fill="#157d6a"/></svg>' });
    }
    return route.fulfill({ status: 404, body: '' });
  });
  await page.goto('/watchlist');
  const table = page.getByRole('table');
  const reliance = table.locator('[data-stock-logo-symbol="RELIANCE"]');
  const bse = table.locator('[data-stock-logo-symbol="TCS"]');
  await expect(reliance).toHaveAttribute('data-stock-logo-provider', 'logo.dev');
  await expect(table.locator('[data-stock-logo-symbol="HDFCBANK"]')).toHaveAttribute('data-stock-logo-provider', 'local');
  await expect.poll(() => requests.includes('/ticker/TCS.BO')).toBe(true);
  await expect(bse).toHaveAttribute('data-stock-logo', 'fallback');
  await expect(bse.locator('img')).toHaveCount(0);
  await expect(table.locator('[data-stock-logo-symbol="SBIN"]')).toHaveAttribute('data-stock-logo', 'fallback');
  expect(requests).not.toContain('/ticker/SBIN.NS');
  expect(requests).not.toContain('/ticker/HDFCBANK.NS');
  expect(await bse.evaluate(el => (el as HTMLElement).offsetWidth)).toBe(28);
  await expect(page.getByRole('link', { name: 'Logos provided by Logo.dev' })).toHaveAttribute('href','https://www.logo.dev');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
});

test('paper setup, holding and recorded chart use the same logo; search keeps catalog exchange', async ({page}) => {
  test.skip(!process.env.VITE_LOGO_DEV_PUBLISHABLE_KEY, 'Run with offline fixture CDN key');
  await page.setViewportSize({width:390,height:844});
  await setup(page);
  const paths: string[] = [];
  await page.route('https://img.logo.dev/**', route => {
    const path = new URL(route.request().url()).pathname;
    paths.push(path);
    return route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64" fill="#157d6a"/></svg>'});
  });
  const day='2026-12-30', study={id:'stock-logo-fixture',name:'Logo profile fixture',status:'ACTIVE',start_date:'2026-12-28',capital:20000,is_test:false,risk_pct:.5,max_positions:5};
  const bars=[{time:'2026-12-29',open:99,high:105,low:98,close:101,volume:100},{time:day,open:101,high:106,low:100,close:104,volume:110}];
  const hist={status:'READY',source:'persisted_research',price_basis:'raw_research',has_more:false};
  await page.route('**/api/lab/study', route => route.fulfill({json:[study]}));
  await page.route('**/api/lab/study/stock-logo-fixture/paper', route => route.fulfill({json:{study,strategies:[{strategy_id:'S01',holding_days:7,config_hash:'fixture'}],holdings:[{id:42,symbol:'TITAN',strategy_id:'S01',qty:1,entry_date:day,entry_price:100,stop_price:95,unrealized_pnl:4}],daily:[],recent_trades:[],tomorrow_orders:[],staleness:{is_stale:false,status:'DONE'}}}));
  await page.route('**/api/lab/paper-watchlist', route => route.fulfill({json:{storage_available:true,session_date:day,server_time:day+'T12:00:00Z',source_data_through_date:day,setups:[{symbol:'TITAN',order_key:'logo-setup',study_id:study.id,strategy_id:'S01',signal_date:day,next_session:'2026-12-31',status:'PENDING'}]}}));
  await page.route('**/api/lab/trade/holding/42/chart*', route => route.fulfill({json:{symbol:'TITAN',timeframe:'1D',bars,history:hist,trade_info:{entry_date:day,entry_price:100,stop_price:95,target_price:null},markers:[],segments:[]}}));
  await page.route('**/api/search*', route => route.fulfill({json:[{symbol:'TITAN',name:'Titan Company',market:'IN',exchange:'NSE',sector:'Consumer'}]}));
  await page.route('**/api/bars/TITAN*', route => route.fulfill({json:{symbol:'TITAN',market:'IN',timeframe:'1D',bars,history:{...hist,source:'upstox',price_basis:'provider_reported_ohlc'},feed_status:'DELAYED',provider:'upstox'}}));
  await page.goto('/paper-trading');
  const card=page.getByTestId('paper-setup-logo-setup');
  await card.scrollIntoViewIfNeeded();
  await expect(card.locator('[data-stock-logo-symbol="TITAN"]')).toHaveAttribute('data-stock-logo-provider','logo.dev');
  const holding=page.getByTestId('paper-holding-42');
  await holding.scrollIntoViewIfNeeded();
  await expect(holding.locator('[data-stock-logo-symbol="TITAN"]')).toHaveAttribute('data-stock-logo-provider','logo.dev');
  await holding.getByRole('button',{name:/View holding chart/}).click();
  const recorded=page.getByRole('dialog',{name:'TRADE VIEW: TITAN'});
  await expect(recorded.locator('.chart-symbol [data-stock-logo-symbol="TITAN"]')).toHaveAttribute('data-stock-logo-provider','logo.dev');
  await expect(recorded.getByRole('button',{name:'Close (Esc)'})).toBeVisible();
  await recorded.getByRole('button',{name:'Close (Esc)'}).click();
  await page.locator('header').getByRole('button',{name:'Search stocks',exact:true}).click();
  const search=page.getByRole('dialog',{name:'Instrument search'});
  await search.getByRole('searchbox').fill('TITAN');
  await search.getByRole('button',{name:'Open TITAN chart'}).click();
  const chart=page.getByRole('dialog',{name:'MARKET CHART: TITAN'});
  await expect(chart.locator('.chart-symbol [data-stock-logo-symbol="TITAN"]')).toHaveAttribute('data-stock-logo-provider','logo.dev');
  expect(paths).toContain('/ticker/TITAN.NS');
  expect(paths.every(x=>x==='/ticker/TITAN.NS')).toBe(true);
  expect(await chart.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
});


test('US stocks use the US ticker namespace across watchlist, search and chart, with safe misses', async ({page}) => {
  test.skip(!process.env.VITE_LOGO_DEV_PUBLISHABLE_KEY, 'Run with offline fixture CDN key');
  await page.setViewportSize({width:390,height:844});
  await page.addInitScript(()=>localStorage.setItem('algo_trading_market','US'));
  await setup(page);
  const rows=[
    {symbol:'AAPL',exchange:null},{symbol:'MSFT',exchange:'US'},
    {symbol:'NASDAQ:NVDA',exchange:'US'},{symbol:'NYSE:JPM',exchange:'NYSE'},
    {symbol:'BRK.B',exchange:'US'},{symbol:'ZZZZ',exchange:'US'},
    {symbol:'NSE:TCS',exchange:'US'},{symbol:'NASDAQ:AMZN',exchange:'NYSE'},
    {symbol:'SHOP.TO',exchange:'US'},{symbol:'SPX500',exchange:'US'},
  ];
  const paths:string[]=[];
  await page.route('https://img.logo.dev/**',route=>{
    const url=new URL(route.request().url());
    const path=decodeURIComponent(url.pathname);
    paths.push(path);
    expect(url.searchParams.get('fallback')).toBe('404');
    expect(url.searchParams.get('token')).toBe(process.env.VITE_LOGO_DEV_PUBLISHABLE_KEY);
    if(path==='/ticker/ZZZZ')return route.fulfill({status:429,body:''});
    return route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64" fill="#157d6a"/></svg>'});
  });
  await page.route(url=>url.pathname==='/api/watchlists',route=>route.fulfill({json:[{id:1,name:'US logo fixture',market:'US',is_default:true,items_count:rows.length}]}));
  await page.route(url=>url.pathname==='/api/watchlists/1/items',route=>route.fulfill({json:{watchlist:{id:1,market:'US'},items:rows.map((row,i)=>({id:i+1,...row,source:'fixture',last_price:null,day_change_pct:null,day_volume:null,freshness:'UNAVAILABLE',is_realtime:false,setup:'NONE',state:'WATCHING',filter_category:'NO_SETUP'}))}}));
  await page.route(url=>url.pathname==='/api/search',route=>route.fulfill({json:[{symbol:'AAPL',name:'Apple',market:'US',exchange:null,sector:'Technology'}]}));
  const bars=[{time:'2026-12-30',open:99,high:105,low:98,close:101,volume:100},{time:'2026-12-31',open:101,high:106,low:100,close:104,volume:110}];
  await page.route('**/api/bars/AAPL*',route=>route.fulfill({json:{symbol:'AAPL',market:'US',timeframe:'1D',bars,history:{status:'READY',source:'alpaca',price_basis:'provider_reported_ohlc',has_more:false},feed_status:'DELAYED',provider:'alpaca'}}));
  await page.goto('/watchlist');
  const table=page.getByRole('table');
  for(const ticker of ['AAPL','MSFT','NVDA','JPM','BRK.B']){
    const logo=table.locator('[data-stock-logo-symbol="'+ticker+'"]');
    await logo.scrollIntoViewIfNeeded();
    await expect(logo).toHaveAttribute('data-stock-logo-provider','logo.dev');
  }
  const missing=table.locator('[data-stock-logo-symbol="ZZZZ"]');
  await missing.scrollIntoViewIfNeeded();
  await expect.poll(()=>paths.includes('/ticker/ZZZZ')).toBe(true);
  await expect(missing).toHaveAttribute('data-stock-logo','fallback');
  for(const ticker of ['TCS','AMZN','SHOP.TO','SPX500']){
    const logo=table.locator('[data-stock-logo-symbol="'+ticker+'"]');
    await logo.scrollIntoViewIfNeeded();
    await expect(logo).toHaveAttribute('data-stock-logo','fallback');
    await expect(logo.locator('img')).toHaveCount(0);
  }
  expect(new Set(paths)).toEqual(new Set(['/ticker/AAPL','/ticker/MSFT','/ticker/NVDA','/ticker/JPM','/ticker/BRK.B','/ticker/ZZZZ']));
  await page.locator('header').getByRole('button',{name:'Search stocks',exact:true}).click();
  const search=page.getByRole('dialog',{name:'Instrument search'});
  await search.getByRole('searchbox').fill('AAPL');
  const result=search.getByRole('button',{name:'Open AAPL chart'});
  await expect(result.locator('[data-stock-logo]')).toHaveAttribute('data-stock-logo-provider','logo.dev');
  await result.click();
  const chart=page.getByRole('dialog',{name:'MARKET CHART: AAPL'});
  await expect(chart.locator('.chart-symbol [data-stock-logo-symbol="AAPL"]')).toHaveAttribute('data-stock-logo-provider','logo.dev');
  expect(await chart.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
});

test('client soft budget admits at most 60 newly seen CDN URLs per rolling minute', async ({page})=>{
  await setup(page);
  await page.goto('/strategy-lab');
  const result=await page.evaluate(async()=>{
    const modulePath='/src/components/StockLogo.tsx';
    const {admitLogoDevRequest}=await import(modulePath);
    const now=Date.now()+600_000;
    const admitted=Array.from({length:65},(_,i)=>admitLogoDevRequest('https://img.logo.dev/ticker/fixture-'+i,now));
    return {count:admitted.filter(Boolean).length,repeat:admitLogoDevRequest('https://img.logo.dev/ticker/fixture-0',now),nextMinute:admitLogoDevRequest('https://img.logo.dev/ticker/fixture-64',now+60_000)};
  });
  expect(result).toEqual({count:60,repeat:true,nextMinute:true});
});
