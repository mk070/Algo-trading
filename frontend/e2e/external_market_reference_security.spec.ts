import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';

const deployment = JSON.parse(readFileSync(new URL('../vercel.json', import.meta.url), 'utf-8'));
const csp = deployment.headers.flatMap((rule: any) => rule.headers).find((header: any) => header.key === 'Content-Security-Policy').value;

// All market requests and third-party potential requests are intercepted. The
// production CSP is applied to the offline built SPA document so the browser,
// not a source regex, verifies script execution isolation.
test('native charts and sandboxed heatmap frames never embed scripts in the authenticated origin', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 850 });
  await page.addInitScript(() => sessionStorage.setItem('algo_trading_api_token', 'offline-fixture-token'));
  let thirdPartyRequests = 0;
  let widgetFrames = 0;
  await page.route(url => !['127.0.0.1','localhost'].includes(url.hostname), route => {
    const url=new URL(route.request().url());
    if(url.hostname==='www.tradingview-widget.com'&&url.pathname==='/embed-widget/stock-heatmap/') {
      widgetFrames++;
      return route.fulfill({contentType:'text/html',body:`<p id="isolation">Checking</p><script>try{const x=parent.sessionStorage.getItem('algo_trading_api_token');document.getElementById('isolation').textContent='TOKEN_ACCESS:'+x}catch(e){document.getElementById('isolation').textContent='ISOLATED'}</script>`});
    }
    thirdPartyRequests++;return route.abort();
  });
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const url = new URL(route.request().url());
    const market = url.searchParams.get('market') || 'IN';
    const regime = { market, status: 'UNKNOWN', index_symbol: '', last_close: 0, sma50: 0, sma200: 0, allows_entries: false, detail: 'Offline fixture regime' };
    if (url.pathname === '/api/plan') return route.fulfill({ json: { market, regime, signals: [], shadow_signals: [], candidate_opportunities: [], pre_breakout_watchlist: [], data_warnings: [], universe_size: 0, passed_filters: 0 } });
    if (url.pathname === '/api/regime') return route.fulfill({ json: regime });
    if (url.pathname === '/api/quotes') return route.fulfill({ json: {} });
    if (url.pathname === '/api/value-radar') return route.fulfill({ json: { ideas: [], summary: {} } });
    if (url.pathname.includes('/bars/')) return route.fulfill({ json: { symbol: 'SPY', market: 'US', provider: 'fixture', feed_status: 'DELAYED', market_open: false, bars: Array.from({length: 65}, (_,i) => ({ time: new Date(Date.UTC(2026, 9, 21 + i)).toISOString().slice(0, 10), open: 110 + i, high: 112 + i, low: 108 + i, close: 111 + i, volume: 10000 })), history: { source: 'fixture', price_basis: 'raw', status: 'READY', has_more: false } } });
    if (url.pathname === '/api/stream') return route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"CONNECTED"}\n\n' });
    return route.fulfill({ json: [] });
  });
  await page.route(url => url.pathname === '/' && ['127.0.0.1', 'localhost'].includes(url.hostname), async route => {
    const response = await route.fetch();
    await route.fulfill({ response, headers: { ...response.headers(), 'content-security-policy': csp } });
  });
  await page.goto('/');
  await expect(page.getByRole('heading', { name: /Indian sector quotes/ })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Quotes Table' })).toBeVisible();
  await page.getByRole('button', { name: 'External heatmap' }).click();
  const heatmap = page.getByRole('link', { name: 'Open TradingView heatmap' });
  await expect(heatmap).toHaveAttribute('href', 'https://www.tradingview.com/heatmap/stock/');
  await expect(heatmap).toHaveAttribute('target', '_blank');
  await expect(heatmap).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(heatmap).toHaveAttribute('referrerpolicy', 'no-referrer');
  await expect(page.getByRole('link', { name: 'Native heatmap' })).toHaveAttribute('href', '/heatmap');
  const embedded=page.getByTitle('BSE Sensex interactive stock heatmap');
  await expect(embedded).toBeVisible();
  await expect(embedded).toHaveAttribute('sandbox','allow-scripts allow-popups allow-popups-to-escape-sandbox');
  await expect(embedded).toHaveAttribute('referrerpolicy','no-referrer');
  await expect(page.frameLocator('iframe[title="BSE Sensex interactive stock heatmap"]').getByText('ISOLATED',{exact:true})).toBeVisible();
  expect(widgetFrames).toBeGreaterThan(0);
  expect(await page.evaluate(()=>sessionStorage.getItem('algo_trading_api_token'))).toBe('offline-fixture-token');
  await expect(page.locator('script[src*="tradingview.com"]')).toHaveCount(0);

  await page.locator('header').getByRole('button', { name: 'United States', exact: true }).click();
  await page.getByTestId('market-pulse-SPY').click();
  const chart = page.getByRole('dialog');
  await expect(chart).toBeVisible();
  await expect(chart.getByTestId('chart-ready')).toBeVisible();
  await expect(chart.getByRole('link', { name: 'Open in TradingView' })).toHaveAttribute('href', 'https://www.tradingview.com/chart/?symbol=SPY');
  await expect(chart.getByRole('link', { name: 'Open in TradingView' })).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(chart.getByRole('button', { name: 'External TV reference' })).toHaveCount(0);
  await expect(chart.getByRole('button', { name: 'TradingView reference' })).toHaveCount(0);
  await chart.getByRole('button',{name:'Tools & data +'}).click();
  await expect(chart.getByRole('button', { name: 'Zoom range 1Y' })).toBeVisible();
  await expect(chart.locator('iframe')).toHaveCount(0);
  await expect(page.locator('script[src*="tradingview.com"]')).toHaveCount(0);
  expect(thirdPartyRequests).toBe(0);

  const blocked = await page.evaluate(() => new Promise<boolean>(resolve => {
    const timeout = window.setTimeout(() => resolve(false), 3000);
    document.addEventListener('securitypolicyviolation', event => {
      if (event.blockedURI.includes('s3.tradingview.com')) { window.clearTimeout(timeout); resolve(true); }
    }, { once: true });
    const script = document.createElement('script');
    script.src = 'https://s3.tradingview.com/offline-csp-probe.js';
    document.head.append(script);
  }));
  expect(blocked).toBe(true);
  expect(thirdPartyRequests).toBe(0);
});
