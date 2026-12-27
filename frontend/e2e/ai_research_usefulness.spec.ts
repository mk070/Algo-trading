import { expect, test } from '@playwright/test';

test('mobile cached AI news remains readable with exhausted quota; no external research call', async ({page}) => {
  await page.setViewportSize({width:360,height:800});
  let postCount=0;
  await page.route(url => !['localhost','127.0.0.1'].includes(url.hostname), route => route.abort());
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const req=route.request(); const path=new URL(req.url()).pathname;
    if(req.method()==='POST') postCount++;
    if(path==='/api/news') return route.fulfill({json:[{id:41,symbol:'TEST',source:'nse_rss',title:'Fixture earnings disclosure',severity:'AMBER',materiality:'MEDIUM',published_at:'2026-12-24T04:00:00Z'}]});
    if(path==='/api/ai/status') return route.fulfill({json:{ai_agents_enabled:true,gemini_enabled:true,provider_status:{gemini_configured:true},quota:{daily_limit:20,used_today:20,quota_exhausted:true}}});
    if(path==='/api/ai/news/41') return route.fulfill({json:{status:'OK',generated_at:'2026-12-24T04:01:00Z',analysis:{summary:'Cached headline research fixture',materiality:'MEDIUM',sentiment:'NEUTRAL',requires_follow_up:true,key_facts:['Fixture earnings disclosure'],evidence:[{source_title:'Fixture source',source_url:'javascript:alert(1)',verification_status:'UNVERIFIED'}]}}});
    if(path==='/api/stream') return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return route.fulfill({json:{}});
  });
  await page.goto('/news');
  await page.getByRole('button',{name:'AI Event Analysis'}).click();
  await expect(page.getByText('Cached headline research fixture')).toBeVisible();
  await expect(page.getByText('Cached research only; new requests are unavailable.')).toBeVisible();
  await expect(page.getByText('Headline-level classification only', {exact:false})).toBeVisible();
  await expect(page.getByRole('button',{name:'Refresh',exact:true})).toBeDisabled();
  await expect(page.locator('a[href^="javascript:"]')).toHaveCount(0);
  expect(postCount).toBe(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
});
