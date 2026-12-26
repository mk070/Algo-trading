import { expect, test } from '@playwright/test';

test('news timeline sorts actual timestamps, filters actual categories and distinguishes unavailable from empty', async ({ page }) => {
  await page.route(url => !['localhost', '127.0.0.1'].includes(url.hostname), route => route.abort());
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const url = new URL(route.request().url());
    if (url.pathname === '/api/news') {
      if (url.searchParams.get('symbol') === 'FAIL') return route.fulfill({ status: 503, json: { detail: 'Feed offline' } });
      if (url.searchParams.get('symbol') === 'EMPTY') return route.fulfill({ json: [] });
      return route.fulfill({ json: [
        { id: 1, symbol: 'TCS', source: 'NSE', title: 'Older result', category: 'EARNINGS', severity: 'GREEN', published_at: '2026-12-24T03:00:00Z' },
        { id: 2, symbol: 'RELIANCE', source: 'NSE', title: 'Latest disclosure', category: 'ORDERS', severity: 'UNKNOWN', published_at: '2026-12-24T04:00:00Z' },
        { id: 3, symbol: 'INFY', source: 'NSE', title: 'No verified time', category: null, severity: null, published_at: null },
      ] });
    }
    if (url.pathname === '/api/stream') return route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"CONNECTED"}\n\n' });
    return route.fulfill({ json: {} });
  });
  await page.goto('/news');
  const rows = page.getByTestId('news-timeline-event');
  await expect(rows).toHaveCount(3);
  await expect(rows.first()).toContainText('Latest disclosure');
  await expect(rows.first()).toContainText('NSE');
  await expect(rows.first().locator('time')).toHaveAttribute('datetime', '2026-12-24T04:00:00Z');
  await expect(rows.first().getByText('UNKNOWN', { exact: true })).toHaveClass(/bg-slate/);
  await expect(rows.last()).toContainText('Publication time unavailable');
  const filter = page.getByRole('combobox', { name: 'News event category' });
  await filter.selectOption('EARNINGS');
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('Older result');
  const search = page.getByPlaceholder('Search symbol (e.g. RELIANCE)...');
  await search.fill('FAIL');
  await expect(page.getByRole('alert')).toContainText('News unavailable');
  await expect(page.getByText('No disclosures found for criteria.')).toHaveCount(0);
  await search.fill('EMPTY');
  await expect(page.getByText('No disclosures found for criteria.')).toBeVisible();
});
