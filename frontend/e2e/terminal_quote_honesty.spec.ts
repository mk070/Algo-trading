import { expect, test, type Page } from '@playwright/test';

const fixtureClock = new Date('2026-12-28T05:00:00.000Z');

async function setup(page: Page, mode: 'missing' | 'partial' | 'closed') {
  await page.clock.setFixedTime(fixtureClock);
  let fail = false;
  await page.route(url => !['localhost', '127.0.0.1'].includes(url.hostname), route => route.abort());
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const url = new URL(route.request().url());
    if (url.pathname === '/api/quotes') {
      if (fail) return route.fulfill({ status: 503, json: { detail: 'Feed offline' } });
      if (mode === 'missing' || url.searchParams.get('market') === 'US') return route.fulfill({ json: {} });
      const quote = { market: 'IN', provider: 'upstox', exchange_ts: mode==='closed' ? '2026-12-24T10:29:43Z' : '2026-12-28T04:59:55Z', realtime: true, freshness: mode==='closed' ? 'STALE' : 'FRESH', market_session_open: mode!=='closed' };
      return route.fulfill({ json: {
        RELIANCE: { ...quote, price: 1234.56, prev_close: 1200, change: 34.56, change_pct: 2.88 },
        TCS: { ...quote, price: 987.65, exchange_ts: '2026-12-24T10:00:00Z', change_pct: -1.23 },
        HDFCBANK: { ...quote, price: 444.44, provider: 'synthetic_fallback' },
        TMPV: { ...quote, market: 'US', price: 555.55 },
      } });
    }
    const market = url.searchParams.get('market') || 'IN';
    const regime = { market, status: 'UNKNOWN', index_symbol: '', last_close: 0, sma50: 0, sma200: 0, allows_entries: false, detail: 'Fixture: index data unavailable' };
    if (url.pathname === '/api/regime') return route.fulfill({ json: regime });
    if (url.pathname === '/api/plan') return route.fulfill({ json: { market, regime, signals: [], shadow_signals: [], candidate_opportunities: [], pre_breakout_watchlist: [], data_warnings: [], universe_size: 0, passed_filters: 0 } });
    if (url.pathname === '/api/portfolio/status') return route.fulfill({ json: { configured: true, authenticated: false } });
    if (url.pathname === '/api/stream') return route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"CONNECTED"}\n\n' });
    return route.fulfill({ json: [] });
  });
  return { failQuotes() { fail = true; } };
}

test('terminal empty feed does not present illustrative prices, curves, percentiles or connected status', async ({ page }) => {
  await setup(page, 'missing');
  await page.goto('/');
  const reliance = page.getByTestId('market-pulse-RELIANCE');
  await expect(reliance).toContainText('UNAVAILABLE');
  await expect(reliance).not.toContainText('1,307.90');
  await expect(page.getByTestId('pinned-quote-status-TMPV')).toHaveText('UNAVAILABLE');
  await expect(page.getByText('276.70', { exact: false })).toHaveCount(0);
  await expect(page.getByTestId('topbar-regime')).toContainText('Index close unavailable');
  await expect(page.getByTestId('market-pulse-leaders')).toContainText('No verified');
  await expect(page.getByText('88%ile', { exact: false })).toHaveCount(0);
  await expect(page.getByText('+24.6%', { exact: false })).toHaveCount(0);
  await expect(page.getByText('Reconnect required', { exact: true })).toBeVisible();
  await expect(page.getByText('Zerodha Connected', { exact: true })).toHaveCount(0);
});

test('terminal preserves actual quotes and timestamps, leaves OHLC gaps and labels stale/failure', async ({ page }) => {
  const fixture = await setup(page, 'partial');
  await page.goto('/');
  const reliance = page.getByTestId('market-pulse-RELIANCE');
  await expect(reliance).toContainText('1,234.56');
  await expect(reliance).toContainText('FRESH');
  await expect(reliance).toContainText('upstox');
  await expect(reliance).toContainText('10:29 IST');
  await expect(page.getByTestId('market-pulse-TCS')).toContainText('STALE');
  await expect(page.getByTestId('market-pulse-TCS')).toContainText('987.65');
  await page.getByTestId('market-quote-row-HDFCBANK').scrollIntoViewIfNeeded();
  await expect(page.getByTestId('market-quote-row-HDFCBANK')).toContainText('UNAVAILABLE');
  await expect(page.getByTestId('market-quote-row-HDFCBANK')).not.toContainText('444.44');
  await expect(page.getByTestId('pinned-quote-status-TMPV')).toHaveText('UNAVAILABLE');
  await page.getByRole('button', { name: 'Quotes Table' }).click();
  await expect(page.getByTestId('market-quote-open-TCS')).toHaveText('—');
  await expect(page.getByTestId('market-quote-high-TCS')).toHaveText('—');
  await expect(page.getByTestId('market-quote-low-TCS')).toHaveText('—');
  await expect(page.getByTestId('market-quote-prev-TCS')).toHaveText('—');
  fixture.failQuotes();
  await page.getByRole('button', { name: 'Refresh Quotes', exact: true }).click();
  await expect(page.getByTestId('market-pulse-feed')).toContainText('Refresh failed');
  await expect(reliance).toContainText('1,234.56');
  await expect(reliance).toContainText('STALE');
});

test('market switch retains US selector but never displays stale India prices in the US workspace', async ({ page }) => {
  await setup(page, 'partial');
  await page.goto('/');
  await expect(page.getByTestId('market-pulse-RELIANCE')).toContainText('1,234.56');
  await page.locator('header').getByRole('button', { name: 'United States' }).click();
  await expect(page.getByTestId('market-pulse-SPY')).toContainText('UNAVAILABLE');
  await expect(page.getByTestId('market-pulse-SPY')).not.toContainText('1,234.56');
  await expect(page.getByTestId('market-pulse-SPY')).not.toContainText('768.18');
});

test('closed exchange retains the verified broker last price without a live label', async ({page}) => {
  await setup(page,'closed');
  await page.goto('/');
  const reliance=page.getByTestId('market-pulse-RELIANCE');
  await expect(reliance).toContainText('MARKET CLOSED');
  await expect(reliance).toContainText('upstox');
  await expect(reliance).toContainText('1,234.56');
  await expect(reliance).not.toContainText('FRESH');
  await expect(page.getByTestId('market-pulse-feed')).toContainText('Market closed');
});
