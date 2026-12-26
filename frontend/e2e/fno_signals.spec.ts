import { expect, test } from '@playwright/test';

const empty = {
  status: 'MARKET_CLOSED', market_state: 'MARKET_CLOSED', calendar_open: false,
  session_date: '2026-12-26', provider_configured: true, enabled: true,
  run_allowed: false, initialized: false, candidates: [], accounts: [], recent_events: [],
  settings: { virtual_capital_per_strategy: 20000, max_premium_risk: 2000 },
};
const contract = {
  instrument_key: 'FIXTURE_OPTION_KEY', expiry: '2027-01-14', strike: 25000,
  option_type: 'CE', lot_size: 75, tick_size: .05, bid: 19.95, ask: 20,
  bid_size: 150, ask_size: 225, volume: 1000, oi: 4000,
  quote_timestamp: '2026-12-28T04:02:00Z',
};
const observed = {
  ...empty, status: 'READY', market_state: 'OPEN', calendar_open: true, provider_market_open: true,
  run_allowed: true, initialized: true, source: 'upstox', candles_source: 'upstox', spot: 24990,
  secondary: { source: 'angelone', status: 'UNAVAILABLE', reason: 'Fixture secondary check unavailable', as_of: '2026-12-28T04:02:00Z' },
  as_of: '2026-12-28T04:02:00Z', snapshot_age_seconds: 7, session_date: '2026-12-28',
  accounts: [{ strategy_id: 'FIXTURE_BREAKOUT', strategy_name: 'Fixture breakout', initial_capital: 20000, cash: 18450, equity: 19950, realized_pnl: 0 }],
  candidates: [{ strategy_id: 'FIXTURE_BREAKOUT', status: 'SIGNAL', reason: 'Fixture completed-candle assessment', contract,
    quantity: 75, estimated_entry: 20, estimated_cost: 80, total_risk: 1580, signal_timestamp: '2026-12-28T04:00:00Z' }],
  recent_events: [{ event_id: 'fixture-1', strategy_id: 'FIXTURE_BREAKOUT', event_type: 'ENTRY',
    observed_at: '2026-12-28T04:01:00Z', contract, quantity: 75, price: 20.25, fees: 35, reason: 'Observed fixture ask' }],
};

test.beforeEach(async ({ page }) => {
  // No requests to market data, production or other external destinations.
  await page.route(url => !['localhost', '127.0.0.1'].includes(url.hostname), route => route.abort());
});

test('closed F&O dashboard does not fabricate paper balances or call evaluation', async ({ page }) => {
  let posts = 0;
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    if (route.request().method() === 'POST') posts++;
    if (new URL(route.request().url()).pathname === '/api/fno/status') return route.fulfill({ json: empty });
    return route.fulfill({ json: [] });
  });
  await page.goto('/fno-signals');
  await expect(page.getByRole('heading', { name: 'F&O paper signals' })).toBeVisible();
  await expect(page.getByText('No paper account state initialized yet.', { exact: false })).toBeVisible();
  await expect(page.getByText('No recorded paper activity yet.', { exact: false })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Evaluate paper signals' })).toBeDisabled();
  await expect(page.getByText('MARKET CLOSED', { exact: true }).first()).toBeVisible();
  expect(posts).toBe(0);
});

test('full lot premium and actual paper fills are clearly separated from estimates', async ({ page }) => {
  let posts = 0;
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const url = new URL(route.request().url());
    if (url.pathname === '/api/fno/run') {
      posts++;
      expect(route.request().method()).toBe('POST');
      return route.fulfill({ json: { ...observed, status: 'NO_ELIGIBLE_CONTRACT', reason: 'No contract within premium risk budget' } });
    }
    if (url.pathname === '/api/fno/status') return route.fulfill({ json: posts ? { ...observed,
      status: 'NO_ELIGIBLE_CONTRACT', candidates: [{ strategy_id: 'FIXTURE_BREAKOUT', status: 'NO_ELIGIBLE_CONTRACT', reason: 'No affordable complete lot' }] } : observed });
    return route.fulfill({ json: [] });
  });
  await page.goto('/fno-signals');
  const candidate = page.getByTestId('fno-candidate-FIXTURE_BREAKOUT');
  const account = page.getByTestId('fno-account-FIXTURE_BREAKOUT');
  const provenance = page.getByTestId('fno-provenance');
  await expect(page.getByTestId('fno-candles-source')).toHaveText('Upstox');
  await expect(provenance.getByText('UNAVAILABLE', { exact: true })).toBeVisible();
  await expect(page.getByLabel('F&O market and provider status').getByText('READY', { exact: true })).toBeVisible();
  await expect(candidate.getByText('₹1,500.00', { exact: true })).toBeVisible();
  await expect(candidate.getByText('75 units', { exact: true }).first()).toBeVisible();
  await expect(candidate.getByText('₹1,580.00', { exact: true })).toBeVisible();
  await expect(account.getByText('₹20,000.00', { exact: true })).toBeVisible();
  await expect(page.getByTestId('fno-event-history').getByText('Simulated fill', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Evaluate paper signals' })).toBeEnabled();
  await page.getByRole('button', { name: 'Evaluate paper signals' }).click();
  await expect(page.getByText('No affordable complete lot', { exact: true })).toBeVisible();
  await expect(candidate.getByText('₹1,500.00', { exact: true })).toHaveCount(0);
  expect(posts).toBe(1);
});

test('private F&O 401 unlocks through owner token without fetching real data', async ({ page }) => {
  let authorized = 0;
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const url = new URL(route.request().url());
    if (url.pathname === '/api/fno/status') {
      if (route.request().headers()['authorization'] !== 'Bearer fixture-owner-token') {
        return route.fulfill({ status: 401, json: { detail: 'Private F&O requires authorization' } });
      }
      authorized++;
      return route.fulfill({ json: empty });
    }
    return route.fulfill({ json: [] });
  });
  await page.goto('/fno-signals');
  await expect(page.getByRole('heading', { name: 'Private workspace access' })).toBeVisible();
  await page.getByLabel('API token').fill('fixture-owner-token');
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await expect(page.getByText('No paper account state initialized yet.', { exact: false })).toBeVisible();
  expect(authorized).toBeGreaterThan(0);
});


test('Angel One candle fallback and historical cross-check remain diagnostics only', async ({ page }) => {
  let posts = 0;
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const url = new URL(route.request().url());
    if (route.request().method() === 'POST') posts++;
    if (url.pathname === '/api/fno/status') return route.fulfill({ json: { ...observed,
      candles_source: 'angelone', secondary: { source: 'angelone', status: 'VERIFIED', reason: 'Fixture prior cross-check',
        as_of: '2026-12-28T03:57:00Z', compared_quotes: 2, max_mid_difference_pct: 0.5, historical_observation: true },
      candidates: [], recent_events: [], accounts: [], initialized: false } });
    return route.fulfill({ json: [] });
  });
  await page.goto('/fno-signals');
  const provenance = page.getByTestId('fno-provenance');
  await expect(page.getByTestId('fno-candles-source')).toHaveText('Angel One');
  await expect(page.getByLabel('F&O market and provider status').getByText('Upstox', { exact: true })).toBeVisible();
  await expect(provenance.getByText('VERIFIED', { exact: true })).toBeVisible();
  await expect(provenance.getByText('Prior check only', { exact: false })).toBeVisible();
  await expect(provenance.getByText('Compared 2 contemporaneous quote(s)', { exact: false })).toBeVisible();
  await expect(page.getByText('No recorded paper activity yet.', { exact: false })).toBeVisible();
  expect(posts).toBe(0);
});


test('Strategy Lab F&O toggle loads historical replay and reviewed templates', async ({ page }) => {
  let paused = false;
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const path = new URL(route.request().url()).pathname;
    if(path === '/api/fno/strategies/FIXTURE_BREAKOUT') {
      expect(route.request().method()).toBe('PUT');
      expect(route.request().postDataJSON()).toEqual({enabled:false});
      paused = true;
      return route.fulfill({json:{enabled:false}});
    }
    if(path === '/api/fno/status') return route.fulfill({json:{...observed, accounts:[{...observed.accounts[0], enabled:!paused}]}});
    if(path === '/api/fno/history') return route.fulfill({json:{status:'READY',reason:'Fixture historical bars only',session_date:'2026-12-24',source:'upstox',candles:[{timestamp:'2026-12-24T04:00:00Z',close:25000}],strategies:[]}});
    return route.fulfill({json:[]});
  });
  await page.goto('/strategy-lab?market=fno');
  await expect(page.getByRole('button',{name:'F&O',exact:true})).toHaveAttribute('aria-pressed','true');
  await page.getByRole('button',{name:'Pause strategy'}).click();
  await expect(page.getByRole('button',{name:'Add strategy'})).toBeVisible();
  await page.getByRole('button',{name:'Replay latest session'}).click();
  await expect(page.getByText('Fixture historical bars only',{exact:false})).toBeVisible();
  await page.getByRole('button',{name:'Swing',exact:true}).click();
  await expect(page.getByRole('button',{name:'Swing',exact:true})).toHaveAttribute('aria-pressed','true');
});
