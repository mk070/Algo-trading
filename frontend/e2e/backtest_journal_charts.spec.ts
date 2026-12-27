import { expect, test } from '@playwright/test';

const trades = Array.from({ length: 50 }, (_, i) => ({
  symbol: `FIXTURE${i + 1}`, setup: 'PULLBACK', entry_price: 100,
  exit_price: 101, entry_date: '2026-12-01', exit_date: '2026-12-02',
  holding_days: 1, exit_reason: 'TIME_EXIT', pnl: 1, r_multiple: 0.2
}));

test.beforeEach(async ({page}) => {
  await page.route(url => !['localhost','127.0.0.1'].includes(url.hostname), route => route.abort());
});

test('legacy backtest uses 20k initial capital and paginates every returned preview trade honestly', async ({page}) => {
  const labCalls: string[] = [];
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/backtests') {
      expect(route.request().method()).toBe('POST');
      expect(route.request().postDataJSON().capital).toBe(20000);
      return route.fulfill({json: {
        metrics: {total_trades: 120, winning_trades: 60, losing_trades: 60, win_rate: 50, profit_factor: 1, expectancy_r: 0, max_drawdown_pct: 0, acceptance_gates: []},
        trades_count: 120, trades,
      }});
    }
    if (path.startsWith('/api/lab/trade/')) labCalls.push(path);
    if (path.startsWith('/api/bars/')) return route.fulfill({json:{symbol:'FIXTURE50',bars:[],feed_status:'STALE'}});
    if (path === '/api/stream') return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return route.fulfill({json:[]});
  });
  await page.goto('/backtests?tool=legacy');
  await expect(page.getByLabel('Capital:')).toHaveValue('20000');
  await page.getByRole('button',{name:'Run Backtest'}).click();
  await expect(page.getByText('50 of 120 generated trades returned.',{exact:false})).toBeVisible();
  await expect(page.getByText('Rows 1–20 of 50 returned')).toBeVisible();
  const nav=page.getByRole('navigation',{name:'Backtest trade preview pages'});
  await nav.getByRole('button',{name:'Next'}).click();
  await nav.getByRole('button',{name:'Next'}).click();
  await expect(page.getByText('Rows 41–50 of 50 returned')).toBeVisible();
  await expect(nav.getByRole('button',{name:'Next'})).toBeDisabled();
  await page.getByRole('button',{name:'Open symbol chart for FIXTURE50',exact:true}).click();
  await expect(page.getByRole('button',{name:'Close (Esc)'})).toBeVisible();
  expect(labCalls).toEqual([]);
  await page.keyboard.press('Escape');
});

test('journal only opens a symbol chart and does not use the journal row ID as a Lab trade ID', async ({page}) => {
  const labCalls: string[] = [];
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/journal') return route.fulfill({json:[
      {id:99,position_id:31,symbol:'TITAN',market:'IN',entry_date:'2026-12-01',entry_price:100,exit_date:'2026-12-02',exit_price:101,qty:1,exit_reason:'USER_EXIT',pnl_amount:1,pnl_pct:1,r_multiple:0.1,holding_days:1,fees_total:0},
      {id:100,symbol:'UNKNOWNMARKET',market:'UNKNOWN',exit_price:100}
    ]});
    if (path === '/api/stats') return route.fulfill({json:{total_trades:2,winning_trades:1,losing_trades:1,win_rate:50,profit_factor:1,avg_r_multiple:0.1,total_realized_pnl:1}});
    if (path.startsWith('/api/lab/trade/')) labCalls.push(path);
    if (path.startsWith('/api/bars/')) return route.fulfill({json:{symbol:'TITAN',bars:[],feed_status:'STALE'}});
    if (path === '/api/stream') return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return route.fulfill({json:[]});
  });
  await page.goto('/journal');
  await expect(page.getByText('TITAN',{exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:/Open symbol chart for journal trade 100/})).toHaveCount(0);
  await page.getByRole('button',{name:'Open symbol chart for journal trade 99: TITAN'}).click();
  await expect(page.getByRole('button',{name:'Close (Esc)'})).toBeVisible();
  await expect(page.getByRole('dialog').getByRole('link',{name:'Open in TradingView'})).toHaveAttribute('href','https://www.tradingview.com/chart/?symbol=NSE%3ATITAN');
  await expect(page.getByRole('dialog').getByRole('button',{name:'External TV reference'})).toHaveCount(0);
  expect(labCalls).toEqual([]);
});
