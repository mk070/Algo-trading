import { expect, test } from '@playwright/test';

function bar(time: string, close: number) {
  return { time, open: close - 1, high: close + 2, low: close - 3, close, volume: 100000 };
}

test.beforeEach(async ({ page }) => {
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.hostname !== 'localhost' && url.hostname !== '127.0.0.1') return route.abort();
    return route.fallback();
  });
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    if (route.request().method() !== 'GET') return route.abort();
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/plan')) return route.fulfill({ status: 503, json: { detail: 'Fixture no scan' } });
    if (path.endsWith('/quotes')) return route.fulfill({ json: {} });
    return route.fulfill({ json: [] });
  });
});

test('dashboard requests multi-year default then pins source for older history', async ({ page }) => {
  const seen: URL[] = [];
  await page.route('**/api/bars/RELIANCE*', route => {
    const url = new URL(route.request().url());
    seen.push(url);
    const older = url.searchParams.get('before') !== null;
    return route.fulfill({ json: {
      symbol: 'RELIANCE', market: 'IN', timeframe: '1d', provider: 'upstox', feed_status: 'DELAYED',
      bars: older ? [bar('2023-01-02', 112), bar('2024-01-02', 115)] : [bar('2025-01-02', 119), bar('2026-01-02', 120), bar('2026-12-24', 121)],
      history: { source: 'upstox', price_basis: 'raw', has_more: !older,
        next_before: older ? null : '2025-01-02', status: 'READY' }
    } });
  });
  await page.goto('/');
  await page.getByTestId('market-pulse-RELIANCE').click();
  await expect(page.getByTestId('chart-ready')).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId('chart-history-coverage')).toContainText('2025-01-02');
  expect(seen.some(url => url.searchParams.get('n') === '600' && !url.searchParams.has('before'))).toBeTruthy();
  await page.getByRole('button',{name:'Tools & data +'}).click();
  await page.getByRole('button', { name: 'Load older candles' }).click();
  await expect(page.getByTestId('chart-history-coverage')).toContainText('5 bars');
  await expect(page.getByTestId('chart-history-coverage')).toContainText('2023-01-02');
  expect(seen.filter(url => url.searchParams.get('before') === '2025-01-02').every(url => url.searchParams.get('history_source') === 'upstox')).toBeTruthy();
  await expect(page.getByRole('button', { name: 'All loaded' })).toBeVisible();
  await page.getByRole('button', { name: 'Zoom range 1Y' }).click();
  await expect(page.getByTestId('chart-ready')).toBeVisible();
});

test('audit trade chart pages only its exact endpoint and keeps missing target null', async ({ page }) => {
  const calls: URL[] = [];
  let genericBars = 0;
  const recorded = {
    id: 91, source: 'paper', strategy_id: 'S01', symbol: 'RELIANCE', side: 'SELL', qty: 10,
    signal_date: '2026-12-21', entry_date: '2026-12-22', exec_date: '2026-12-24',
    exit_date: '2026-12-24', entry_price: 121, exit_price: 124, fill_price: 124,
    stop_price: 116, target_price: null, planned_exit_date: '2026-12-24',
    net_pnl: 20, gross_pnl: 30, reason_text: 'Fixture time-exit', exit_reason: 'TIME_EXIT',
    trade_key: 'fixture-time', data_through_date: '2026-12-24'
  };
  await page.route('**/api/lab/trades/paper*', route => route.fulfill({ json: { total: 1, items: [recorded] } }));
  await page.route('**/api/lab/trades/backtest*', route => route.fulfill({ json: { total: 0, items: [] } }));
  await page.route('**/api/bars/**', route => { genericBars++; return route.abort(); });
  await page.route('**/api/lab/trade/paper/91/chart*', route => {
    const url = new URL(route.request().url()); calls.push(url);
    const older = url.searchParams.has('history_before');
    return route.fulfill({ json: {
      symbol: recorded.symbol, timeframe: '1D', provider: 'persisted research',
      bars: older ? [bar('2023-01-02', 110)] : [bar('2025-01-02', 115), bar('2026-12-21', 120), bar('2026-12-22', 121), bar('2026-12-23', 123), bar('2026-12-24', 124)],
      markers: [
        { date: recorded.entry_date, price: recorded.entry_price, type: 'BUY', color: '#34d399', label: 'Paper entry' },
        { date: recorded.exit_date, price: recorded.exit_price, type: 'SELL', color: '#60a5fa', label: 'Paper exit' },
      ],
      segments: [{ startDate: recorded.entry_date, endDate: recorded.exit_date, price: recorded.stop_price, type: 'STOP', color: '#f43f5e' }],
      trade_info: recorded,
      history: { source: 'persisted_research', price_basis: 'raw_research', has_more: !older, next_before: older ? null : '2025-01-02', status: 'READY' }
    } });
  });
  await page.goto('/strategy-lab');
  await page.getByRole('button',{ name: /Trade Cards/i }).click();
  await page.getByRole('main').getByText('RELIANCE', { exact: true }).click();
  const modal = page.getByRole('dialog');
  await expect(modal.getByTestId('chart-ready')).toBeVisible({ timeout: 15000 });
  await expect(modal.getByText('No price target recorded',{exact:true})).toBeVisible();
  await expect(modal.getByText('Saved stop',{exact:true})).toBeVisible();
  await expect(modal.getByText('₹116.00',{exact:true})).toBeVisible();
  const position = await page.evaluate(() => (window as any).__chartDebug?.position);
  expect(position.target_price).toBeNull();
  expect(position.entry_price).toBe(121);
  expect(position.exit_price).toBe(124);
  await modal.getByRole('button',{name:'Load older candles'}).click();
  await expect(modal.getByTestId('chart-history-coverage')).toContainText('2023-01-02');
  expect(calls.some(url => url.searchParams.get('history_before') === '2025-01-02')).toBeTruthy();
  expect(genericBars).toBe(0);
  await expect(modal.getByRole('button',{name:'Focus trade'})).toBeVisible();
  await page.getByTitle('Close (Esc)').click();
});
