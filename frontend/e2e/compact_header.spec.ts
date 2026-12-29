import {test,expect,type Page} from '@playwright/test';

const clock=new Date('2026-12-28T05:00:00Z');
async function fixture(page:Page) {
  await page.clock.setFixedTime(clock);
  let regimeReads=0;
  const quote={market:'IN',provider:'upstox',exchange_ts:'2026-12-24T10:29:43Z',realtime:true,freshness:'STALE',market_session_open:false,price:25712.5};
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),async route=>{
    const url=new URL(route.request().url()),market=url.searchParams.get('market')||'IN';
    const regime={market,status:market==='IN'?'BULLISH':'WEAK',index_symbol:market==='IN'?'^NSEI':'^GSPC',last_close:market==='IN'?25600:6000,allows_entries:market==='IN',detail:`${market} fixture: long explanatory regime text should remain in the status details, never consume the workspace strip.`,sma50:25000,sma200:24000};
    if(url.pathname==='/api/regime'){regimeReads++;return route.fulfill({json:regime});}
    if(url.pathname==='/api/plan')return route.fulfill({json:{market,regime,session_date:'2026-12-24',signals:[],shadow_signals:[],candidate_opportunities:[],pre_breakout_watchlist:[],data_warnings:[],universe_size:0,passed_filters:0}});
    if(url.pathname==='/api/quotes')return route.fulfill({json:market==='IN'?{NIFTY50:quote}:{}});
    if(url.pathname==='/api/stream')return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    if(url.pathname==='/api/fno/lab/strategies')return route.fulfill({json:{strategies:[],templates:[],research_candidates:[]}});
    if(url.pathname==='/api/value-radar')return route.fulfill({json:{ideas:[],summary:{},explanation:'Fixture'}});
    return route.fulfill({json:[]});
  });
  return ()=>regimeReads;
}

for(const width of [320,390,768,1024,1280,1440]){
  test(`compact header keeps active tabs and controls reachable at ${width}px`,async({page})=>{
    await page.setViewportSize({width,height:900});const reads=await fixture(page);await page.goto('/strategy-lab?market=fno');
    const header=page.locator('header').first(),strip=header.locator('[aria-label="Open workspaces"]');
    const inFlag=header.getByRole('button',{name:'India',exact:true}),usFlag=header.getByRole('button',{name:'United States',exact:true});
    await expect(inFlag).toHaveCount(1);await expect(usFlag).toHaveCount(1);await expect(inFlag).toHaveAttribute('aria-pressed','true');
    for(const control of [inFlag,usFlag,header.getByRole('button',{name:'Search stocks',exact:true}),header.getByRole('button',{name:/^Market status:/})]){await expect(control).toBeVisible();const box=await control.boundingBox();expect(box!.x).toBeGreaterThanOrEqual(0);expect(box!.x+box!.width).toBeLessThanOrEqual(width+1);if(width<1024)expect(box!.height).toBeGreaterThanOrEqual(44);}
    await expect.poll(async()=>{const active=await strip.locator('[aria-pressed="true"]').boundingBox();const viewport=await strip.boundingBox();return !!active&&!!viewport&&active.x>=viewport.x-1&&active.x+active.width<=viewport.x+viewport.width+1;}).toBeTruthy();
    const status=header.getByRole('button',{name:/^Market status:/});await expect(status).toHaveAccessibleName(/BULLISH/);await status.click();
    const details=header.getByRole('region',{name:'Market status details'});await expect(details).toBeVisible();await expect(details).toContainText('Benchmark regime: BULLISH');await expect(details).toContainText('NSEI last close');await expect(details).toContainText('other rules still apply');
    if(width>=1280){await expect(header.getByTestId('observed-ltp-NIFTY')).toContainText('MARKET CLOSED');await expect(details).toContainText('upstox');await expect(details).not.toContainText('FRESH');}
    await page.keyboard.press('Escape');await expect(details).toHaveCount(0);await expect(status).toBeFocused();
    if(width<1024){const menu=header.getByRole('button',{name:'Toggle Navigation Drawer'});await expect(menu).toBeVisible();await menu.click();const drawer=page.getByRole('dialog',{name:'Trading navigation'});await expect(drawer).toBeVisible();await drawer.getByRole('link',{name:'F&O paper signals',exact:true}).click();await expect(page).toHaveURL(/fno-signals/);await header.getByRole('button',{name:'More workspace actions'}).click();await expect(header.getByRole('region',{name:'Workspace actions'})).toBeVisible();}
    else {const nav=page.getByRole('navigation',{name:'Trading workflows'});await expect(nav).toBeVisible();await nav.getByRole('link',{name:'F&O paper signals',exact:true}).click();await expect(page).toHaveURL(/fno-signals/);}
    const before=reads();await header.getByRole('button',{name:'Refresh market regime'}).click();await expect.poll(reads).toBeGreaterThan(before);
    await usFlag.click();await expect(usFlag).toHaveAttribute('aria-pressed','true');await expect(inFlag).toHaveAttribute('aria-pressed','false');await expect(status).toHaveAccessibleName(/WEAK/);await expect(header.getByTestId('observed-ltp-NIFTY')).toHaveCount(0);await expect(page).toHaveURL(/fno-signals/);
    const box=await header.boundingBox();expect(box!.x+box!.width).toBeLessThanOrEqual(width+1);expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
    const tab=strip.locator('[aria-pressed="true"]');await expect(tab).toHaveText('F&O paper signals');await expect.poll(async()=>{const a=await tab.boundingBox(),v=await strip.boundingBox();return !!a&&!!v&&a.x>=v.x-1&&a.x+a.width<=v.x+v.width+1;}).toBeTruthy();
  });
}
