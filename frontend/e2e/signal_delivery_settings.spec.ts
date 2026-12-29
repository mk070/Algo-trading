import { expect, test } from '@playwright/test';

test('paper preference persists, live stays locked, mobile controls remain accessible', async ({page}) => {
  let enabled = true;
  const mutations: unknown[] = [];
  await page.addInitScript(() => {
    sessionStorage.setItem('algo_trading_workspace_locked', '1');
    sessionStorage.setItem('algo_trading_api_token', 'fixture-signal-owner');
  });
  await page.route(url => !['localhost','127.0.0.1'].includes(url.hostname), route => route.abort());
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (req.headers().authorization !== 'Bearer fixture-signal-owner') return route.fulfill({status:401,json:{detail:'Fixture owner required'}});
    if(path === '/api/settings/signal-delivery'){
      if(req.method()==='PUT'){
        const body = req.postDataJSON();
        mutations.push(body);
        enabled=body.paper_alerts;
      }
      return route.fulfill({json:{paper_alerts:enabled,swing_effective:enabled,fno_effective:enabled,swing_monitoring_enabled:true,fno_monitoring_enabled:true,live_signals:false,live_locked:true,live_reason:'not verified'}});
    }
    if(req.method()!=='GET') throw new Error('Unexpected mutation: '+path);
    if(path==='/api/stream') return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return route.fulfill({json:{}});
  });
  await page.goto('/settings');
  const paper = page.getByRole('switch',{name:'Paper Telegram alerts'});
  const live = page.getByRole('switch',{name:'Real-money signals'});
  await expect(paper).toHaveAttribute('aria-checked','true');
  await expect(live).toBeDisabled();
  await expect(live).toHaveAttribute('aria-checked','false');
  await paper.click();
  await expect(paper).toHaveAttribute('aria-checked','false');
  await page.reload();
  await expect(paper).toHaveAttribute('aria-checked','false');
  await paper.click();
  await expect(paper).toHaveAttribute('aria-checked','true');
  expect(mutations).toEqual([{paper_alerts:false},{paper_alerts:true}]);
  await page.setViewportSize({width:390,height:844});
  await expect(paper).toBeVisible();
  expect((await paper.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBeTruthy();
  await expect(live).toBeDisabled();
});
