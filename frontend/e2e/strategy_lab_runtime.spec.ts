import { expect, test } from '@playwright/test';

const strategy = { id: 'S01', name: 'Fixture Swing Strategy', description: 'Mocked strategy for frontend smoke test', enabled: true, parameters: {}, config_hash: 'test', min_history_bars: 70 };

// Every API request is intercepted: these tests never call a broker, DB, or deployed backend.
test('authorizing a protected workspace remounts the initial Strategy Lab loaders', async ({ page }) => {
  const authenticatedRequests: string[] = [];
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (request.headers()['authorization'] !== 'Bearer local-fixture-token') {
      return route.fulfill({ status: 401, json: { detail: 'Fixture auth required' } });
    }
    authenticatedRequests.push(url.pathname);
    if (url.pathname === '/api/lab/strategies') return route.fulfill({ json: [strategy] });
    if (url.pathname === '/api/stream') return route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"CONNECTED"}\n\n' });
    return route.fulfill({ json: [] });
  });
  await page.goto('/strategy-lab');
  await expect(page.getByRole('heading', { name: 'Private workspace access' })).toBeVisible();
  await page.getByLabel('API token').fill('local-fixture-token');
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await expect(page.getByText(strategy.name)).toBeVisible();
  expect(authenticatedRequests).toContain('/api/lab/strategies');
  expect(authenticatedRequests).not.toContain('/api/lab/runs');
  await expect(page.getByRole('link', {name:'Open Swing backtests'})).toBeVisible();
});

test('backtest polling continues past the first refresh and reports completion', async ({ page }) => {
  let submitted = false;
  let polls = 0;
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname === '/api/lab/strategies') return route.fulfill({ json: [strategy] });
    if (url.pathname === '/api/lab/run' && request.method() === 'POST') {
      submitted = true;
      return route.fulfill({ json: { run_id: 'fixture-1', status: 'PENDING' } });
    }
    if (url.pathname === '/api/lab/runs') {
      if (!submitted) return route.fulfill({ json: [] });
      polls += 1;
      return route.fulfill({ json: [{ id: 'fixture-1', strategy_id: 'S01', holding_days: 7, capital: 20000, data_window:'latest', status: polls >= 3 ? 'DONE' : 'RUNNING', progress_pct: polls * 20, submitted_at: '2026-12-26T00:00:00Z', completed_at: null, error_message: null }] });
    }
    if (url.pathname === '/api/stream') return route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"CONNECTED"}\n\n' });
    return route.fulfill({ json: [] });
  });
  await page.goto('/backtests');
  await page.getByTestId('run-S01-7').click();
  await expect(page.getByTestId('run-status-S01-7')).toHaveText('DONE', { timeout: 15000 });
  await expect(page.getByTestId('run-S01-7')).toBeEnabled();
  expect(polls).toBeGreaterThanOrEqual(3);
});
