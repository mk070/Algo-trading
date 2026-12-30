import { expect, test, type Page } from '@playwright/test';

async function mockWorkspace(page: Page) {
  let planFailure = false;
  let radarFailure = false;
  let meeting: (() => void) | null = null;
  await page.route(url => !['localhost', '127.0.0.1'].includes(url.hostname), route => route.abort());
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const url = new URL(route.request().url());
    const market = url.searchParams.get('market') || 'IN';
    const regime = { market, status: 'UNKNOWN', index_symbol: '', last_close: 0, sma50: 0, sma200: 0, allows_entries: false, detail: market + ' fixture regime' };
    if (url.pathname === '/api/plan') {
      if (market === 'US') await new Promise<void>(resolve => { meeting = resolve; setTimeout(resolve, 1500); });
      if (planFailure) return route.fulfill({ status: 503, json: { detail: 'Unavailable' } });
      return route.fulfill({ json: { market, regime, session_date: '2026-12-24', latest_completed_session:'2026-12-24',scan_freshness:'RECENT_SCAN', signals: [], shadow_signals: [], candidate_opportunities: [], pre_breakout_watchlist: [], data_warnings: [], universe_size: market === 'IN' ? 66 : 0, passed_filters: 0 } });
    }
    if (url.pathname === '/api/regime') return route.fulfill({ json: regime });
    if (url.pathname === '/api/value-radar') return radarFailure ? route.fulfill({ status: 503, json: { detail: 'Unavailable' } }) : route.fulfill({ json: { ideas: [], summary: {}, explanation: 'No stored fixtures met criteria.' } });
    if (url.pathname === '/api/stream') return route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"CONNECTED"}\n\n' });
    if (url.pathname === '/api/quotes') return route.fulfill({ json: {} });
    if (url.pathname.includes('/fno/')) return route.fulfill({ status: 503, json: { detail: 'Fixture unavailable' } });
    return route.fulfill({ json: [] });
  });
  return { setFailure(value: boolean) { planFailure = radarFailure = value; }, release() { meeting?.(); } };
}

async function noDocumentOverflow(page: Page) {
  const widths = await page.evaluate(() => ({ viewport: document.documentElement.clientWidth, document: document.documentElement.scrollWidth }));
  expect(widths.document).toBeLessThanOrEqual(widths.viewport + 1);
}

for (const width of [360,390]) {
  test(`mobile ${width}px workflow navigation is usable, closes and preserves route identity`, async ({ page }) => {
    await page.setViewportSize({ width, height: 780 });
    await mockWorkspace(page);
    await page.goto('/');
    await expect(page.getByRole('heading',{name:'Trading workspace'})).toBeVisible();
    await noDocumentOverflow(page);
    const menu = page.getByRole('button',{name:'Toggle Navigation Drawer'});
    await expect(menu).toBeVisible();
    expect((await menu.boundingBox())!.width).toBeGreaterThanOrEqual(44);
    await menu.click();
    let drawer = page.getByRole('dialog',{name:'Trading navigation'});
    await expect(drawer).toBeVisible();
    await expect(drawer.getByRole('button',{name:'Close navigation menu'})).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(drawer).toHaveCount(0);
    await expect(menu).toBeFocused();
    await menu.click();
    drawer = page.getByRole('dialog',{name:'Trading navigation'});
    await drawer.getByRole('link',{name:'F&O strategies', exact:true}).click();
    await expect(page).toHaveURL(/\/strategy-lab\?market=fno/);
    await expect(drawer).toHaveCount(0);
    await expect(page.getByRole('button',{name:'F&O',exact:true})).toHaveAttribute('aria-pressed','true');
    await expect(page.getByText('India-only | Paper mode', {exact:true})).toBeVisible();
    await noDocumentOverflow(page);
    await menu.click();
    await expect(drawer.getByRole('link',{name:'F&O strategies',exact:true})).toHaveAttribute('aria-current','page');
    await expect(drawer.getByRole('link',{name:'Swing strategies',exact:true})).not.toHaveAttribute('aria-current','page');
    await drawer.getByRole('link',{name:'F&O paper signals', exact:true}).click();
    await expect(page.getByRole('heading',{name:'F&O paper signals'})).toBeVisible();
    await noDocumentOverflow(page);
    await page.getByRole('button',{name:'F&O strategies',exact:true}).click();
    await expect(page).toHaveURL(/\/strategy-lab\?market=fno/);
    await noDocumentOverflow(page);
  });
}

test('desktop workspace buttons retain distinct swing/F&O query state and keyboard accessibility', async ({ page }) => {
  await page.setViewportSize({width:1440,height:1000});
  await mockWorkspace(page);
  await page.goto('/strategy-lab?tab=paper');
  const navigation = page.getByRole('navigation',{name:'Trading workflows'});
  await expect(navigation.getByRole('link',{name:'Swing strategies',exact:true})).toHaveAttribute('aria-current','page');
  await navigation.getByRole('link',{name:'F&O strategies',exact:true}).click();
  await expect(page).toHaveURL(/market=fno/);
  const swingTab = page.getByRole('button',{name:'Swing strategies',exact:true});
  await swingTab.focus();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/tab=paper/);
  await expect(page.getByRole('button',{name:'Paper performance',exact:true})).toHaveAttribute('aria-pressed','true');
  await page.getByRole('button',{name:'F&O strategies',exact:true}).click();
  await expect(page).toHaveURL(/market=fno/);
  await expect(page.getByRole('button',{name:'Close F&O strategies workspace'})).toBeVisible();
  await expect(page.getByRole('button',{name:'United States',exact:true})).toBeVisible();
  await noDocumentOverflow(page);
});

test('dashboard shows unavailable not zero/empty and clears previous market while new plan is loading', async ({ page }) => {
  const mock = await mockWorkspace(page);
  await page.goto('/');
  await expect(page.getByText('IN fixture regime',{exact:true})).toBeVisible();
  mock.setFailure(true);
  await page.locator('header').getByRole('button',{name:'United States',exact:true}).click();
  await expect(page.getByText('IN fixture regime',{exact:true})).toHaveCount(0);
  mock.release();
  await expect(page.getByText('Trade plan unavailable. Market coverage could not be verified.')).toBeVisible();
  await expect(page.getByText('Value Radar unavailable.',{exact:false})).toBeVisible();
  await expect(page.getByText('No Actionable Breakout Triggers Today',{exact:true})).toHaveCount(0);
  mock.setFailure(false);
  await page.getByRole('button',{name:'Retry trade plan'}).click();
  await expect(page.getByText('US fixture regime',{exact:true})).toBeVisible();
  await expect(page.getByText('No Actionable Breakout Triggers Today',{exact:true})).toBeVisible();
});
