import { expect, test, type Page } from '@playwright/test';

const study = {
  id:'mobile-study',name:'Mobile Swing Study', status:'ACTIVE',capital:20000,is_test:false,
  start_date:'2026-12-28',risk_pct:.5,max_positions:5,kill_switch_triggered:false,
};
const strategy = {
  id:'S01', name:'Long fixture strategy name for readable mobile layout',description:'A deliberately long fixture description that must wrap inside the mobile strategy card.', enabled:true,
  parameters:{},config_hash:'fixture',min_history_bars:70
};
const manual = {id:7,strategy_id:'S01',symbol:'MOBILEFIXTURE',action:'BUY',suggested_entry:100,suggested_stop:99,suggested_qty:1,status:'PENDING'};
const emptyPaper = {
  study,strategies:[{strategy_id:'S01',holding_days:7,config_hash:'fixture'}],
  holdings:[],daily:[],recent_trades:[],tomorrow_orders:[],
  staleness:{last_data_date:null,missed_sessions:-1,is_stale:true,status:'UNKNOWN'},
  last_evaluation_id:null,last_evaluated_at:null,data_through_date:null
};
const fnoContract = {
  instrument_key:'FIXTURE_OPTION', expiry:'2027-01-14', strike:25000, option_type:'CE',lot_size:75,tick_size:.05,bid:19.95,ask:20,bid_size:150,ask_size:225,volume:1000,oi:4000,quote_timestamp:'2026-12-28T04:02:00Z'
};
const fno = {
  status:'READY',market_state:'OPEN',calendar_open:true,session_date:'2026-12-28',provider_configured:true,enabled:true,run_allowed:true,initialized:true,source:'upstox',
  as_of:'2026-12-28T04:02:00Z',snapshot_age_seconds:7,settings:{virtual_capital_per_strategy:20000,max_premium_risk:2000},spot:24990,
  accounts:[{strategy_id:'FIXTURE_BREAKOUT',strategy_name:'Mobile breakout fixture',initial_capital:20000,cash:18450,equity:19950,realized_pnl:0}],
  candidates:[],recent_events:[{event_id:'mobile-event',strategy_id:'FIXTURE_BREAKOUT',event_type:'ENTRY',observed_at:'2026-12-28T04:01:00Z',contract:fnoContract,quantity:75,price:20.25,fees:35,reason:'Recorded fixture'}]
};

async function mock(page: Page, statusError = false) {
  let fail = statusError;
  const calls: string[] = [];
  await page.route(url => !['localhost','127.0.0.1'].includes(url.hostname), route => route.abort());
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    calls.push(req.method() + ' ' + path);
    if (path === '/api/lab/study') return route.fulfill({json:[study]});
    if (path === '/api/lab/study/mobile-study/paper') return route.fulfill({json:emptyPaper});
    if (path === '/api/lab/study/mobile-study') return route.fulfill({json:{...study,strategies:emptyPaper.strategies,daily:[],holdings:[],recent_trades:[],promotion_checklists:{},disclaimer:'Fixture paper study'}});
    if (path === '/api/lab/strategies') return route.fulfill({json:[strategy]});
    if (path === '/api/lab/plan') return route.fulfill({json:{items:[manual]}});
    if (path === '/api/lab/trades/paper' || path === '/api/lab/trades/backtest') return route.fulfill({json:{items:[],total:0}});
    if (path === '/api/fno/status') return fail ? route.fulfill({status:503,json:{detail:'Fixture status temporarily unreachable'}}) : route.fulfill({json:fno});
    if (path === '/api/fno/events/mobile-event/chart') return route.fulfill({json:{
      symbol:'NIFTY 25000 CE',timeframe:'15m',bars:[
        {time:1798430400,open:20,high:21,low:19,close:20.25,volume:75},
        {time:1798431300,open:20.25,high:22,low:20,close:21,volume:150}],
      markers:[{date:'2026-12-28T04:01:00Z',price:20.25,type:'BUY',label:'Recorded entry',color:'#34d399'}],segments:[],
      trade_info:{entry_date:'2026-12-28T04:01:00Z',entry_price:20.25,exit_date:null,exit_price:null,stop_price:null,target_price:null},
      history:{status:'READY',source:'fixture',price_basis:'raw_option',has_more:false,next_before:null}
    }});
    if (path === '/api/stream') return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return route.fulfill({json:[]});
  });
  return {calls, fail: (value:boolean) => { fail=value; }};
}

for (const width of [320,360,390]) {
  test(`Swing mobile controls and paper-plan table are reachable at ${width}px`, async ({page}) => {
    await page.setViewportSize({width,height:800});
    const {calls} = await mock(page);
    await page.goto('/strategy-lab');
    const views = page.getByRole('group',{name:'Swing Strategy Lab views'});
    await expect(views).toBeVisible();
    const buttons = views.getByRole('button');
    await expect(buttons).toHaveCount(4);
    for (let i=0;i<4;i++) {
      const box = (await buttons.nth(i).boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width+1);
      expect(box.height).toBeGreaterThanOrEqual(44);
    }
    await expect(page.getByText(strategy.name,{exact:true})).toBeVisible();
    await expect(page.getByTestId('run-S01-7')).toHaveCount(0);
    await expect(page.getByRole('link',{name:'Open Swing backtests'})).toBeVisible();
    await views.getByRole('button',{name:'Paper performance'}).click();
    const plan = page.getByRole('region',{name:'Manual trading plan, scroll horizontally'});
    await expect(plan).toBeVisible();
    expect(await plan.evaluate(el => el.scrollWidth > el.clientWidth)).toBe(true);
    await plan.focus();
    await expect(plan).toBeFocused();
    await plan.evaluate(el => {el.scrollLeft=el.scrollWidth;});
    const execute = plan.getByRole('button',{name:'Execute'});
    await expect(execute).toBeVisible();
    const box = (await execute.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(width+1);
    expect(box.height).toBeGreaterThanOrEqual(44);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth+1)).toBe(true);
    await page.goto('/paper-trading');
    await expect(page.getByRole('link',{name:'Review swing paper performance'})).toHaveAttribute('href','/strategy-lab?tab=paper');
    await expect(page.getByTestId('paper-account-S01')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth+1)).toBe(true);
    expect(calls.filter(x=>!/^(GET|HEAD) /.test(x))).toEqual([]);
  });
}

test('F&O status refresh failure marks prior records stale and refuses another evaluation until verified', async ({page}) => {
  await page.setViewportSize({width:360,height:800});
  const m=await mock(page);
  await page.goto('/fno-signals');
  const evaluate = page.getByRole('button',{name:'Evaluate paper signals'});
  await expect(evaluate).toBeEnabled();
  await expect(page.getByTestId('fno-account-FIXTURE_BREAKOUT')).toBeVisible();
  m.fail(true);
  await page.getByRole('button',{name:'Refresh record'}).click();
  await expect(page.getByTestId('fno-stale-records')).toContainText('not current market data');
  await expect(page.getByText('STALE RECORDS',{exact:true})).toBeVisible();
  await expect(evaluate).toBeDisabled();
  await expect(page.getByTestId('fno-account-FIXTURE_BREAKOUT')).toBeVisible();
  const history=page.getByRole('region',{name:'F&O signal history, scroll horizontally'});
  await expect(history).toBeVisible();
  expect(await history.evaluate(el=>el.scrollWidth>el.clientWidth)).toBe(true);
  m.fail(false);
  await page.getByRole('button',{name:'Refresh record'}).click();
  await expect(page.getByTestId('fno-stale-records')).toHaveCount(0);
  await expect(evaluate).toBeEnabled();
  expect(m.calls.filter(x => x.startsWith('POST '))).toEqual([]);
});

test('F&O first failed status read is not shown as an empty account or no-signal session', async ({page}) => {
  await page.setViewportSize({width:390,height:800});
  await mock(page,true);
  await page.goto('/fno-signals');
  await expect(page.getByRole('alert')).toContainText('Fixture status temporarily unreachable');
  await expect(page.getByText('API UNAVAILABLE',{exact:true})).toBeVisible();
  await expect(page.getByText('No empty account or no-signal result is implied.',{exact:false})).toBeVisible();
  await expect(page.getByText('No paper account state initialized yet.',{exact:false})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Evaluate paper signals'})).toBeDisabled();
});

test('mobile F&O exact chart is accessible from scrollable event history and can close', async ({page}) => {
  await page.setViewportSize({width:390,height:800});
  const m=await mock(page);
  await page.goto('/fno-signals');
  const action=page.getByRole('button',{name:/View ENTRY option event chart/});
  await expect(action).toBeVisible();
  await action.click();
  const dialog=page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await expect(dialog.getByTestId('chart-ready')).toBeVisible();
  const box=(await dialog.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x+box.width).toBeLessThanOrEqual(391);
  const close=dialog.getByRole('button',{name:'Close (Esc)'});
  const full=dialog.getByRole('button',{name:'Maximize chart',exact:true});
  for (const button of [close,full]) {
    const r=(await button.boundingBox())!;
    expect(r.height).toBeGreaterThanOrEqual(44);
    expect(r.width).toBeGreaterThanOrEqual(44);
  }
  expect(await page.evaluate(()=>document.documentElement.style.overflow)).toBe('hidden');
  // All exact chart views own the viewport immediately; landscape needs no
  // scrolling of the entire dialog. Recorded evidence has its own region.
  await page.setViewportSize({width:640,height:360});
  const region=dialog.getByRole('region',{name:'Chart and recorded details',exact:true});
  await expect(region).toBeVisible();
  await expect.poll(async()=>{const b=await dialog.boundingBox();return b&&Math.abs(b.x)<=1&&Math.abs(b.y)<=1&&Math.abs(b.width-640)<=1&&Math.abs(b.height-360)<=1;}).toBeTruthy();
  expect(await region.evaluate(el=>el.scrollHeight<=el.clientHeight+1&&el.clientHeight>0)).toBe(true);
  const chart=dialog.getByTestId('chart-ready');
  await expect.poll(async()=>(await chart.boundingBox())!.height).toBeGreaterThan(180);
  const details=dialog.getByTestId('trade-recorded-details'),toggle=dialog.getByRole('button',{name:'Recorded trade details',exact:true});
  await expect(details).toBeHidden();await toggle.click();await expect(details).toBeVisible();
  expect(await details.evaluate(el=>el.clientHeight>0&&el.scrollHeight>=el.clientHeight)).toBe(true);
  await toggle.click();await expect(details).toBeHidden();
  await close.focus();
  await page.keyboard.press('Tab');
  expect(await dialog.evaluate(el=>el.contains(document.activeElement))).toBe(true);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(action).toBeFocused();
  expect(await page.evaluate(()=>document.documentElement.style.overflow)).toBe('');
  expect(m.calls.filter(x=>x.includes('/api/fno/events/mobile-event/chart')).length).toBeGreaterThanOrEqual(1);
  expect(m.calls.filter(x=>x.startsWith('GET /api/bars/'))).toEqual([]);
  expect(m.calls.filter(x=>x.startsWith('POST '))).toEqual([]);
});


test('desktop paper page keeps sidebar and header fixed while content scrolls without clipping', async ({page}) => {
  await page.setViewportSize({width:1440,height:600});
  await mock(page);
  await page.route('**/api/lab/study/mobile-study/paper', route=>route.fulfill({json:{
    ...emptyPaper, strategies:['S01','S02','S03','S05'].map(strategy_id=>({strategy_id,holding_days:7,config_hash:'fixture'}))
  }}));
  await page.goto('/paper-trading');
  const sidebar = page.getByTestId('desktop-trading-sidebar');
  await expect(sidebar).toBeVisible();
  await expect(page.getByTestId('paper-account-S01')).toBeVisible();
  const before = (await sidebar.boundingBox())!;
  expect(Math.abs(before.y)).toBeLessThanOrEqual(1);
  const cards = page.getByTestId(/^paper-account-S0/);
  await expect(cards).toHaveCount(4);
  for (const card of await cards.all()) { const box=(await card.boundingBox())!; expect(box.x + box.width).toBeLessThanOrEqual(1441); }
  await page.evaluate(()=>window.scrollTo(0, document.documentElement.scrollHeight));
  await expect.poll(()=>page.evaluate(()=>window.scrollY)).toBeGreaterThan(0);
  const after = (await sidebar.boundingBox())!;
  expect(Math.abs(after.y)).toBeLessThanOrEqual(1);
  expect(after.height).toBeLessThanOrEqual(601);
  expect(Math.abs((await page.locator('header').boundingBox())!.y)).toBeLessThanOrEqual(1);
  await expect(sidebar.getByRole('navigation',{name:'Trading workflows'})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
});
