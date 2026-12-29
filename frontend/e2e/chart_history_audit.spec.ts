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

test('audit trade card fills the viewport immediately, preserves exact overlays/details and native fullscreen', async ({ page },testInfo) => {
  test.setTimeout(90000);await page.setViewportSize({width:1280,height:590});
  const calls: URL[] = [];
  let genericBars = 0;
  const recorded = {
    id: 91, source: 'paper', strategy_id: 'S01', symbol: 'MAXHEALTH', side: 'SELL', qty: 10,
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
  await page.getByRole('main').getByText('MAXHEALTH', { exact: true }).click();
  const modal = page.getByRole('dialog');
  await expect(modal.getByTestId('chart-ready')).toBeVisible({ timeout: 15000 });
  const chart=modal.getByTestId('chart-ready'),details=modal.getByTestId('trade-recorded-details'),detailsToggle=modal.getByRole('button',{name:'Recorded trade details',exact:true});
  async function viewport(width:number,height:number,label:string){
    await page.setViewportSize({width,height});
    await expect.poll(async()=>{const r=await modal.boundingBox();return r&&Math.abs(r.x)<=1&&Math.abs(r.y)<=1&&Math.abs(r.width-width)<=1&&Math.abs(r.height-height)<=1;}).toBeTruthy();
    await expect.poll(async()=>(await chart.boundingBox())?.height).toBeGreaterThan(height*.52);
    const bounds=(await chart.boundingBox())!,axis=(await chart.locator('tr').last().boundingBox())!,zone=(await modal.getByTestId('chart-timezone').boundingBox())!;
    expect(bounds.y+bounds.height).toBeLessThanOrEqual(height+1);expect(axis.y+axis.height).toBeLessThanOrEqual(height+1);expect(zone.y+zone.height).toBeLessThanOrEqual(height+1);
    expect(await modal.evaluate(el=>getComputedStyle(el).borderRadius==='0px'&&el.scrollWidth<=el.clientWidth+1&&el.scrollHeight<=el.clientHeight+1)).toBeTruthy();
    expect(await modal.locator('.chart-dialog-region').evaluate(el=>el.scrollHeight<=el.clientHeight+1)).toBeTruthy();
    await modal.screenshot({path:testInfo.outputPath('trade-'+label+'-'+width+'x'+height+'.png')});
  }
  expect(await page.evaluate(()=>document.fullscreenElement)).toBeNull();
  await expect(details).toBeHidden();await expect(detailsToggle).toHaveAttribute('aria-expanded','false');
  await viewport(1280,590,'browser');await viewport(844,390,'landscape');await viewport(390,844,'portrait');
  for(const name of ['Close (Esc)','Maximize chart']){
    const target=(await modal.getByRole('button',{name,exact:true}).boundingBox())!;
    expect(target.width).toBeGreaterThanOrEqual(44);expect(target.height).toBeGreaterThanOrEqual(44);
  }
  await detailsToggle.click();await expect(details).toBeVisible();await expect(detailsToggle).toHaveAttribute('aria-expanded','true');
  await expect(details.getByText('Fixture time-exit')).toBeVisible();
  expect(await details.evaluate(el=>el.scrollHeight>el.clientHeight&&el.clientHeight>0)).toBeTruthy();
  await details.getByText('Exit',{exact:true}).scrollIntoViewIfNeeded();
  await expect(details.getByText('Exit',{exact:true})).toBeVisible();
  await expect(modal.getByText('No price target recorded',{exact:true})).toBeVisible();
  await expect(modal.getByText('Saved stop',{exact:true})).toBeVisible();
  await expect(modal.getByText('₹116.00',{exact:true})).toBeVisible();
  const position = await page.evaluate(() => (window as any).__chartDebug?.position);
  expect(position.target_price).toBeNull();
  expect(position.entry_price).toBe(121);
  expect(position.exit_price).toBe(124);
  await detailsToggle.click();await expect(details).toBeHidden();
  await viewport(1280,590,'details-collapsed');
  await modal.getByRole('button',{name:'Tools & data +'}).click();
  await modal.getByRole('button',{name:'Load older candles'}).click();
  await expect(modal.getByTestId('chart-history-coverage')).toContainText('2023-01-02');
  expect(calls.some(url => url.searchParams.get('history_before') === '2025-01-02')).toBeTruthy();
  expect(genericBars).toBe(0);
  await expect(modal.getByRole('button',{name:'Focus trade'})).toBeVisible();
  const expandedTools=modal.getByRole('button',{name:/Tools & data/});await expect(expandedTools).toHaveAttribute('aria-expanded','true');await expandedTools.click();
  await page.evaluate(()=>{(window as any).__auditNativeFullscreen=HTMLElement.prototype.requestFullscreen;HTMLElement.prototype.requestFullscreen=function(){return Promise.reject(new Error('fixture fallback'));};});
  await modal.getByRole('button',{name:'Maximize chart'}).click();await expect(modal).toHaveAttribute('data-fullscreen','true');
  expect(await page.evaluate(()=>document.fullscreenElement)).toBeNull();await viewport(1280,590,'fallback');
  await page.keyboard.press('Escape');await expect(modal).toHaveAttribute('data-fullscreen','false');
  await page.evaluate(()=>{HTMLElement.prototype.requestFullscreen=(window as any).__auditNativeFullscreen;});
  await modal.getByRole('button',{name:'Maximize chart'}).click();
  await expect.poll(()=>page.evaluate(()=>document.fullscreenElement?.getAttribute('role'))).toBe('dialog');
  const native=await page.evaluate(()=>({width:innerWidth,height:innerHeight}));
  await viewport(native.width,native.height,'native');
  await modal.getByRole('button',{name:'Exit Fullscreen'}).click();
  await expect.poll(()=>page.evaluate(()=>document.fullscreenElement)).toBeNull();
  await viewport(1280,590,'native-exited');
  await page.getByTitle('Close (Esc)').click();await expect(modal).toHaveCount(0);
  expect(await page.evaluate(()=>document.documentElement.style.overflow)).toBe('');
});
