import { expect, test } from '@playwright/test';

const current = { id: 'current-study', name: 'India Swing Study', status: 'ACTIVE', start_date: '2026-12-28', capital: 20_000, legacy_capital: false };
const fixture = {
  study: { ...current, is_test: false, risk_pct: 0.5, max_positions: 5, kill_switch_triggered: false, kill_switch_threshold_pct: 10 },
  strategies: [
    { strategy_id: 'S01', holding_days: 7, config_hash: 'fixture1' },
    { strategy_id: 'S05', holding_days: 7, config_hash: 'fixture2' },
  ],
  holdings: [], daily: [], recent_trades: [], tomorrow_orders: [],
  staleness: { last_data_date: null, missed_sessions: -1, is_stale: true, status: 'UNKNOWN', stale_symbols: [] },
  last_evaluation_id: null, last_evaluated_at: null, data_through_date: null,
};

async function setup(page: import('@playwright/test').Page, variant: 'empty' | 'recorded' | 'error' | 'performance' | 'partial' | 'inconsistent' = 'empty') {
  const calls: string[] = [];
  await page.route(url => !['localhost', '127.0.0.1'].includes(url.hostname), route => route.abort());
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    calls.push(`${request.method()} ${path}`);
    if (path === '/api/lab/study') {
      if (variant === 'error') return route.fulfill({status: 503, json: {detail: 'Fixture study unavailable'}});
      return route.fulfill({ json: [
        {...current, id: 'legacy', name: 'Old research ₹70,500', capital: 70500, legacy_capital: true},
        {...current, id: 'paused', name: 'Old paused strategy', status: 'PAUSED'},
        {...current, id: 'rehearsal', name: 'Rehearsal only', is_test:true},
        current,
      ] });
    }
    if (path === '/api/lab/study/rehearsal/paper') return route.fulfill({json: {...fixture, study: {...fixture.study, id: 'rehearsal', name: 'Rehearsal only', is_test: true}}});
    if (path === '/api/lab/study/current-study') return route.fulfill({json: {
      ...fixture.study, strategies:fixture.strategies, daily:[], holdings:[],
      recent_trades:variant === 'recorded' ? [{id:1,strategy_id:'S01',symbol:'OTHER',side:'SELL',qty:1,exec_date:'2026-12-29',fill_price:150,realized_pnl:12.34,exit_reason:'test'}] : [],
      promotion_checklists:{},disclaimer:'Fixture paper research',
    }});
    if (path === '/api/lab/study/current-study/paper') {
      if(variant==='performance'||variant==='partial'||variant==='inconsistent')return route.fulfill({json:{
        ...fixture,last_evaluation_id:'stored-evaluation',last_evaluated_at:'2026-12-29T12:00:00Z',data_through_date:'2026-12-29',
        staleness:{last_data_date:'2026-12-29',missed_sessions:0,is_stale:false,status:'DONE',stale_symbols:[]},
        daily:[
          {strategy_id:'S01',date:'2026-12-28',total_equity:20050,cumulative_return_pct:.25,drawdown_pct:0,realized_pnl:0,unrealized_pnl:50,trades_today:0,open_positions:1},
          {strategy_id:'S01',date:'2026-12-29',total_equity:20120,cumulative_return_pct:.6,drawdown_pct:0,realized_pnl:50,unrealized_pnl:70,trades_today:variant==='partial'?3:2,open_positions:1},
          {strategy_id:'S05',date:'2026-12-28',total_equity:20000,cumulative_return_pct:0,drawdown_pct:0,realized_pnl:0,unrealized_pnl:0,trades_today:0,open_positions:0},
          {strategy_id:'S05',date:'2026-12-29',total_equity:20000,cumulative_return_pct:0,drawdown_pct:0,realized_pnl:0,unrealized_pnl:0,trades_today:0,open_positions:0},
          {strategy_id:'S99',date:'2026-12-29',total_equity:990000,cumulative_return_pct:999,drawdown_pct:0,realized_pnl:970000,unrealized_pnl:0,trades_today:99},
        ],
        holdings:[{id:42,strategy_id:'S01',symbol:'FIXTURE',qty:3,entry_date:'2026-12-29',entry_price:100,stop_price:95,target_price:null,planned_exit_date:'2027-01-07',unrealized_pnl:70}],
        recent_trades:[
          {id:1,strategy_id:'S01',symbol:'WIN_FIXTURE',side:'SELL',qty:2,exec_date:'2026-12-29',fill_price:150,entry_date:'2026-12-28',entry_price:105,stop_price:95,target_price:null,signal_date:'2026-12-24',planned_exit_date:'2026-12-29',net_pnl:80,gross_pnl:90,r_multiple:2,exit_reason:'TIME_EXIT',reason_text:'Stored time exit'},
          {id:2,strategy_id:'S01',symbol:'LOSS_FIXTURE',side:'SELL',qty:1,exec_date:variant==='inconsistent'?'2026-12-28':'2026-12-29',fill_price:90,entry_date:'2026-12-28',entry_price:110,stop_price:95,target_price:null,net_pnl:-30,exit_reason:'GAP_THROUGH_STOP'},
          {id:3,strategy_id:'S99',symbol:'HISTORY_FIXTURE',side:'SELL',qty:1,exec_date:'2026-12-29',fill_price:999,net_pnl:970000,exit_reason:'TIME_EXIT'},
        ],
      }});
      if (variant === 'recorded') {
        return route.fulfill({json: {
          ...fixture,
          last_evaluation_id: 'eval-1', last_evaluated_at: '2026-12-29T12:00:00Z', data_through_date: '2026-12-29',
          staleness: {last_data_date: '2026-12-29', missed_sessions: 0, is_stale: false, status: 'DONE', stale_symbols: []},
          daily: [{strategy_id:'S01',date:'2026-12-29',total_equity:20123.45,cumulative_return_pct:0.62,drawdown_pct:-0.1,realized_pnl:12.34,unrealized_pnl:111.11}],
          holdings: [{id:42,strategy_id:'S01',symbol:'FIXTURE',qty:3,entry_date:'2026-12-29',entry_price:100,stop_price:95,unrealized_pnl:5,is_stale_data:false}],
          recent_trades: [{id:1,strategy_id:'S01',symbol:'OTHER',side:'SELL',qty:1,exec_date:'2026-12-29',fill_price:150,net_pnl:12.34,exit_reason:'test'}],
        }});
      }
      return route.fulfill({json:fixture});
    }
    if (path === '/api/lab/trade/holding/42/chart' || path === '/api/lab/trade/paper/1/chart') {
      const holding = path.includes('/holding/');
      return route.fulfill({json: {
        symbol: holding ? 'FIXTURE' : 'OTHER', timeframe:'1d',
        bars:[{ time:'2026-12-28',open:99,high:105,low:98,close:101,volume:100 },
          {time:'2026-12-29',open:101,high:106,low:100,close:104,volume:110}],
        markers: holding ? [{date:'2026-12-29',price:100,type:'BUY',label:'Recorded entry',color:'#34d399'}]
          : [{date:'2026-12-29',price:150,type:'SELL',label:'Recorded exit',color:'#60a5fa'}],
        segments:[], trade_info: {
          entry_date: holding ? '2026-12-29' : null, entry_price:holding ? 100 : null,
          exit_date: holding ? null : '2026-12-29',exit_price:holding ? null : 150,
          stop_price:holding ? 95 : null,target_price:null,planned_exit_date:null,
        },
        history:{status:'READY',source:'fixture',first_time:'2026-12-28',last_time:'2026-12-29',has_more:false,next_before:null}
      }});
    }
    if (path === '/api/lab/strategies') return route.fulfill({json:[{id:'S01',name:'Pullback'},{id:'S05',name:'Momentum'}]});
    if (path === '/api/stream') return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return route.fulfill({json:[]});
  });
  return calls;
}

test('Paper Trading Lab excludes all legacy, paused and rehearsal studies and does not invent balances', async ({page}) => {
  const calls = await setup(page);
  await page.goto('/paper-trading');
  await expect(page.getByRole('heading',{name:'Paper Trading Lab'})).toBeVisible();
  await expect(page.getByRole('heading',{name:'India Swing Study'})).toBeVisible();
  await expect(page.getByText('Awaiting owner approval',{exact:false})).toHaveCount(0);
  await expect(page.getByText('70,500',{exact:false})).toHaveCount(0);
  await expect(page.getByText('Rehearsal only',{exact:false})).toHaveCount(0);
  for (const id of ['S01','S05']) {
    const card = page.getByTestId(`paper-account-${id}`);
    await expect(card.getByText('₹20,000',{exact:true})).toBeVisible();
    await expect(card.getByText('No recorded valuation yet')).toBeVisible();
    await expect(card.getByText('₹20,000.00',{exact:true})).toHaveCount(0);
  }
  await expect(page.getByText('No open paper holdings recorded.')).toBeVisible();
  await expect(page.getByText('No paper fills recorded.')).toBeVisible();
  await expect(page.getByRole('link',{name:'Manage swing strategies'})).toHaveAttribute('href','/strategy-lab');
  expect(calls.filter(call => call.includes('/paper-trading/') || call.includes('/legacy/') || call.includes('/paused/'))).toEqual([]);
  expect(calls.filter(call => /^(POST|PUT|PATCH|DELETE) \/api\/lab\//.test(call))).toEqual([]);
});

test('Paper Trading Lab reads real per-strategy recorded equity and does not transfer it across accounts', async ({page}) => {
  await setup(page,'recorded');
  await page.goto('/paper-trading');
  await expect(page.getByTestId('paper-account-S01').getByText('₹20,123.45',{exact:true})).toBeVisible();
  await expect(page.getByTestId('paper-account-S05').getByText('₹20,123.45',{exact:true})).toHaveCount(0);
  await expect(page.getByTestId('paper-account-S05').getByText('No recorded valuation yet')).toBeVisible();
  await expect(page.getByText('FIXTURE',{exact:true})).toBeVisible();
  await expect(page.getByText('OTHER',{exact:true})).toBeVisible();
});

test('Paper Trading Lab reports unavailable current studies without fabricating accounts', async ({page}) => {
  await setup(page,'error');
  await page.goto('/paper-trading');
  await expect(page.getByRole('alert')).toContainText('Fixture study unavailable');
  await expect(page.getByTestId('active-paper-study')).toHaveCount(0);
  await expect(page.getByTestId('paper-account-S01')).toHaveCount(0);
});


test('Holding and trade rows open the saved chart identity using read-only requests', async ({page}) => {
  const calls = await setup(page,'recorded');
  await page.goto('/paper-trading');
  const holding = page.getByRole('button',{name:'View holding chart for FIXTURE, S01'});
  await expect(holding).toBeVisible();
  // Keyboard activation as well as pointer activation must work.
  await holding.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByText('TRADE VIEW')).toBeVisible();
  await expect.poll(() => calls.filter(c => c === 'GET /api/lab/trade/holding/42/chart').length).toBeGreaterThan(0);
  await expect(page.locator('[data-testid="chart-ready"]')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByText('TRADE VIEW')).toHaveCount(0);
  const trade = page.getByRole('button',{name:'View SELL paper trade chart for OTHER, S01, 2026-12-29'});
  await trade.click();
  await expect(page.getByText('TRADE VIEW')).toBeVisible();
  await expect.poll(() => calls.filter(c => c === 'GET /api/lab/trade/paper/1/chart').length).toBeGreaterThan(0);
  await expect(page.locator('[data-testid="chart-ready"]')).toBeVisible();
  expect(calls.filter(c => /^(POST|PUT|PATCH|DELETE) \/api\/lab\//.test(c))).toEqual([]);
});


test('Strategy Lab Swing Paper tab opens the same saved trade chart', async ({page}) => {
  const calls = await setup(page,'recorded');
  await page.goto('/strategy-lab?tab=paper');
  await page.getByRole('button',{name:'View SELL paper trade chart for OTHER, S01, 2026-12-29'}).click();
  await expect(page.getByText('TRADE VIEW')).toBeVisible();
  await expect.poll(() => calls.filter(c => c === 'GET /api/lab/trade/paper/1/chart').length).toBeGreaterThan(0);
  await expect(page.locator('[data-testid="chart-ready"]')).toBeVisible();
  expect(calls.filter(c => /^(POST|PUT|PATCH|DELETE) \/api\/lab\//.test(c))).toEqual([]);
});


for(const width of [390,1280]){
  test('recorded cohort performance and trade cards stay separate from other strategies at '+width+'px',async({page},testInfo)=>{
    await page.setViewportSize({width,height:844});
    const calls=await setup(page,'performance');
    await page.goto('/paper-trading');
    const panel=page.getByTestId('active-paper-study');
    const metric=(scope:ReturnType<typeof page.getByTestId>,label:string)=>scope.getByText(label,{exact:true}).locator('..');
    await expect(panel.getByRole('heading',{name:'Frozen strategy accounts (2)'})).toBeVisible();
    await expect(panel.getByTestId('paper-account-S99')).toHaveCount(0);
    await expect(metric(panel,'Aggregate net paper P&L')).toContainText('120.00');
    await expect(metric(panel,'Recorded-session change')).toContainText('70.00');
    await expect(metric(panel,'Closed paper trades')).toContainText('2');
    const account=panel.getByTestId('paper-account-S01'),other=panel.getByTestId('paper-account-S05');
    await expect(metric(account,'Closed trades')).toContainText('2');
    await expect(metric(account,'Win rate')).toContainText('50.00%');
    await expect(metric(account,'Net paper P&L')).toContainText('120.00');
    await expect(metric(account,'Latest session closes')).toContainText('2');
    await expect(metric(other,'Closed trades')).toContainText('0');
    await expect(metric(other,'Win rate')).toContainText('N/A');
    const holding=panel.getByTestId('paper-holding-42');
    await expect(holding.getByText('Open holding',{exact:true})).toBeVisible();
    await expect(metric(holding,'Model target')).toContainText('No fixed target');
    await expect(metric(holding,'Planned exit')).toContainText('07 Jan 2027');
    const trade=panel.getByTestId('paper-trade-1');
    await expect(trade.getByText('Closed trade',{exact:true})).toBeVisible();
    await expect(metric(trade,'Recorded entry')).toContainText('105.00');
    await expect(metric(trade,'Recorded exit')).toContainText('150.00');
    await expect(metric(trade,'Model target')).toContainText('No fixed target');
    await trade.getByRole('button',{name:'Trade reason for WIN_FIXTURE'}).click();
    await expect(page.getByRole('dialog',{name:'Trade reason for WIN_FIXTURE'})).toContainText('Exit reason: Time exit');
    await page.keyboard.press('Escape');
    await panel.getByTestId('paper-account-S01').screenshot({path:testInfo.outputPath('cohort-metric-card.png')});
    await trade.screenshot({path:testInfo.outputPath('recorded-trade-card.png')});
    const old=panel.getByTestId('paper-other-strategy-records');
    await expect(old.getByText('HISTORY_FIXTURE',{exact:true})).not.toBeVisible();
    await old.getByText('Other recorded strategy records (1)',{exact:true}).click();
    await expect(old.getByText('HISTORY_FIXTURE',{exact:true})).toBeVisible();
    await expect(old.getByText(/Outside configured cohort/)).toBeVisible();
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
    expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
  });
}

test('bounded trade list cannot invent a full-study win rate',async({page})=>{
  await setup(page,'partial');
  await page.goto('/paper-trading');
  const account=page.getByTestId('paper-account-S01');
  await expect(account.getByText('Closed trades',{exact:true}).locator('..')).toContainText('3');
  await expect(account.getByText('Win rate',{exact:true}).locator('..')).toContainText('Not verified');
  await expect(account.getByText(/2 recent exit record/)).toBeVisible();
});


test('inconsistent daily exit evidence never displays a reconciled close count or win rate',async({page})=>{
  await setup(page,'inconsistent');
  await page.goto('/paper-trading');
  const account=page.getByTestId('paper-account-S01');
  await expect(account.getByText('Closed trades',{exact:true}).locator('..')).toContainText('Not recorded');
  await expect(account.getByText('Win rate',{exact:true}).locator('..')).toContainText('Not verified');
});
