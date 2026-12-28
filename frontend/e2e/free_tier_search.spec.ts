import { expect, test } from '@playwright/test';

test('Indian Quick Search requests metadata only and preserves catalog result', async ({ page }) => {
  const searches: URL[] = [];
  await page.clock.setFixedTime(new Date('2026-12-28T05:00:00Z'));
  await page.addInitScript(() => sessionStorage.setItem('algo_trading_api_token', 'fixture-owner'));
  await page.route(url => !['localhost', '127.0.0.1'].includes(url.hostname), route => route.abort());
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const u = new URL(route.request().url());
    if (u.pathname === '/api/search') {
      searches.push(u);
      return route.fulfill({ json: [{ symbol: 'TCSTEST', name: 'Catalog fixture', sector: 'IT', market: 'IN' }] });
    }
    if (u.pathname.endsWith('-stream') || u.pathname === '/api/stream')
      return route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"CONNECTED"}\n\n' });
    if (u.pathname === '/api/quotes') return route.fulfill({ json: {} });
    if (u.pathname === '/api/regime') return route.fulfill({ json: { status: 'UNKNOWN', market: 'IN' } });
    if (u.pathname === '/api/plan') return route.fulfill({ json: {
      market: 'IN', regime: { status: 'UNKNOWN' }, signals: [], shadow_signals: [], candidate_opportunities: [],
      pre_breakout_watchlist: [], data_warnings: [], universe_size: 0, passed_filters: 0
    } });
    return route.fulfill({ json: [] });
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Search stocks', exact: true }).click();
  await page.getByPlaceholder('Search India symbols or company names...').fill('TCSTEST');
  await expect(page.getByText('Catalog fixture')).toBeVisible();
  expect(searches).toHaveLength(1);
  expect(searches[0].searchParams.get('include_quotes')).toBe('false');
  expect(searches[0].searchParams.get('market')).toBe('IN');
  await page.keyboard.press('Escape');
  await expect(page.getByText('Catalog fixture')).toHaveCount(0);
});
