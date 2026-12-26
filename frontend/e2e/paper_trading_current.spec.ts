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

async function setup(page: import('@playwright/test').Page, variant: 'empty' | 'recorded' | 'error' = 'empty') {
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
