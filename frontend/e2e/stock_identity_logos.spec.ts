import { expect, test, type Page } from '@playwright/test';

async function setup(page: Page, brokenLogo = false) {
  const logoRequests: string[] = [];
  const external: string[] = [];
  await page.route(url => !['localhost', '127.0.0.1'].includes(url.hostname), async route => {
    external.push(route.request().url()); await route.abort();
  });
  await page.route('**/stock-logos/*.svg', async route => {
    const pathname = new URL(route.request().url()).pathname;
    logoRequests.push(pathname);
    if (brokenLogo && pathname.includes('hdfcbank')) return route.abort();
    await route.continue();
  });
  const rows = [
    { symbol: 'HDFCBANK', exchange: 'NSE' }, { symbol: 'BSE:TCS', exchange: 'BSE' },
    { symbol: 'RELIANCE', exchange: 'NSE' }, { symbol: 'NSE:SBIN.BO', exchange: 'NSE' },
    { symbol: 'INDUSINDBK', exchange: 'NSE' },
  ];
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/watchlists') return route.fulfill({json:[{id:1, name:'Logo fixture', market:'IN', is_default:true, items_count:rows.length}]});
    if (path === '/api/watchlists/1/items') return route.fulfill({json:{watchlist:{id:1,market:'IN'}, items:rows.map((row,i)=>({id:i+1,...row,source:'fixture',last_price:null,day_change_pct:null,day_volume:null,freshness:'UNAVAILABLE',is_realtime:false,setup:'NONE',state:'WATCHING',filter_category:'NO_SETUP'}))}});
    if (path === '/api/search') return route.fulfill({json:[{symbol:'TCS',name:'Tata Consultancy Services',sector:'IT',market:'IN',exchange:'NSE'},{symbol:'BSE:INFY',name:'BSE Infosys',sector:'IT',market:'IN',exchange:'BSE'},{symbol:'OTHER',name:'Unknown issuer',sector:'Other',market:'IN'}]});
    if (path === '/api/stream') return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    if (path === '/api/heatmap') return route.fulfill({json:{market:'IN',timestamp:'2026-12-30T05:00:00Z',total_stocks:2,advancing:2,declining:0,unchanged:0,unavailable:0,known_changes:2,fresh_changes:0,sectors:[{name:'Financial',count:2,known_changes:2,average_change_pct:2,stocks:['TCS','RELIANCE'].map(symbol=>({symbol,name:symbol,sector:'Financial',price:100,change_pct:2,change:2,volume:10,freshness:'DELAYED',is_realtime:false}))}]}});
    return route.fulfill({json:[]});
  });
  return { logoRequests, external };
}

test('mobile watchlist uses qualified local asset, honest fallback, no artwork tracking', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const {logoRequests,external} = await setup(page);
  await page.goto('/watchlist');
  const watch = page.getByRole('table');
  const hdfc = watch.locator('[data-stock-logo-symbol="HDFCBANK"]');
  const indus = watch.locator('[data-stock-logo-symbol="INDUSINDBK"]');
  await expect(hdfc).toHaveAttribute('data-stock-logo','asset');
  await expect(indus).toHaveAttribute('data-stock-logo','asset');
  const bse = watch.locator('[data-stock-logo-symbol="TCS"]');
  await expect(bse).toHaveAttribute('data-stock-logo','fallback');
  await expect(bse.locator('img')).toHaveCount(0);
  await expect(watch.locator('[data-stock-logo-symbol="RELIANCE"]')).toHaveAttribute('data-stock-logo','fallback');
  await expect(watch.locator('[data-stock-logo-symbol="SBIN"]')).toHaveAttribute('data-stock-logo','fallback');
  await expect(bse).toHaveAttribute('title', /issuer logo unavailable/);
  expect(await hdfc.locator('img').evaluate((image:HTMLImageElement) => image.complete && image.naturalWidth > 0)).toBe(true);
  expect(logoRequests).toContain('/stock-logos/nse-hdfcbank-03813e8a.svg');
  await expect(watch.locator('[data-stock-logo-symbol="SBIN"] img')).toHaveCount(0);
  expect(external.filter(url=>/logo|wikimedia/i.test(url))).toEqual([]);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
});

test('local image failure switches to equal footprint symbol badge and native heatmap inherits mapping', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await setup(page,true);
  await page.goto('/watchlist');
  const hdfc = page.getByRole('table').locator('[data-stock-logo-symbol="HDFCBANK"]');
  await expect(hdfc).toHaveAttribute('data-stock-logo','fallback');
  await expect(hdfc.locator('img')).toHaveCount(0);
  expect(await hdfc.evaluate(el => (el as HTMLElement).offsetWidth)).toBe(28);
  await page.goto('/heatmap');
  const tcs=page.getByRole('button',{name:'Open chart TCS',exact:true});
  await expect(tcs.locator('[data-stock-logo]')).toHaveAttribute('data-stock-logo','asset');
  await expect(page.getByRole('button',{name:'Open chart RELIANCE',exact:true}).locator('[data-stock-logo]')).toHaveAttribute('data-stock-logo','fallback');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
});


test('search presents the same verified identity badges without guessing exchange', async ({page}) => {
  test.setTimeout(180000);
  await page.setViewportSize({width:390,height:844});
  await setup(page);
  await page.goto('/');
  await page.locator('header').getByRole('button',{name:'Search stocks',exact:true}).click();
  const modal=page.getByRole('dialog',{name:'Instrument search'});
  await modal.getByRole('searchbox',{name:'Search symbol or company name'}).fill('test');
  await expect(modal.getByRole('button',{name:'Open TCS chart'}).locator('[data-stock-logo]')).toHaveAttribute('data-stock-logo','asset',{timeout:30000});
  await expect(modal.getByRole('button',{name:'Open BSE:INFY chart'}).locator('[data-stock-logo]')).toHaveAttribute('data-stock-logo','fallback');
  await expect(modal.getByRole('button',{name:'Open OTHER chart'}).locator('[data-stock-logo]')).toHaveAttribute('data-stock-logo','fallback');
});

test('configured CDN requests only exact qualified listings and preserves fallback footprint', async ({ page }) => {
  test.skip(!process.env.VITE_LOGO_DEV_PUBLISHABLE_KEY, 'Run with an offline fixture key to exercise CDN integration');
  await page.setViewportSize({ width: 390, height: 844 });
  await setup(page);
  const requests: string[] = [];
  await page.route('https://img.logo.dev/**', async route => {
    const url = new URL(route.request().url());
    requests.push(decodeURIComponent(url.pathname));
    expect(url.searchParams.get('fallback')).toBe('404');
    expect(url.searchParams.get('token')).toBe(process.env.VITE_LOGO_DEV_PUBLISHABLE_KEY);
    expect([...url.searchParams.keys()].sort()).toEqual(['fallback','format','size','token']);
    if (url.pathname === '/ticker/RELIANCE.NS') {
      return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64" fill="#157d6a"/></svg>' });
    }
    return route.fulfill({ status: 404, body: '' });
  });
  await page.goto('/watchlist');
  const table = page.getByRole('table');
  const reliance = table.locator('[data-stock-logo-symbol="RELIANCE"]');
  const bse = table.locator('[data-stock-logo-symbol="TCS"]');
  await expect(reliance).toHaveAttribute('data-stock-logo-provider', 'logo.dev');
  await expect(table.locator('[data-stock-logo-symbol="HDFCBANK"]')).toHaveAttribute('data-stock-logo-provider', 'local');
  await expect.poll(() => requests.includes('/ticker/TCS.BO')).toBe(true);
  await expect(bse).toHaveAttribute('data-stock-logo', 'fallback');
  await expect(bse.locator('img')).toHaveCount(0);
  await expect(table.locator('[data-stock-logo-symbol="SBIN"]')).toHaveAttribute('data-stock-logo', 'fallback');
  expect(requests).not.toContain('/ticker/SBIN.NS');
  expect(requests).not.toContain('/ticker/HDFCBANK.NS');
  expect(await bse.evaluate(el => (el as HTMLElement).offsetWidth)).toBe(28);
  await expect(page.getByRole('link', { name: 'Logos provided by Logo.dev' })).toHaveAttribute('href','https://www.logo.dev');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
});
