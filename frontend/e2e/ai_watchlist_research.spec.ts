import { expect, test } from '@playwright/test';
test('watchlist AI research is explicit, cached, quota-aware and handles partial result', async ({page})=>{
  let posts=0;
  let saved=false;
  await page.addInitScript(()=>{sessionStorage.setItem('algo_trading_workspace_locked','1');sessionStorage.setItem('algo_trading_api_token','ai-fixture-owner');});
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==='/api/watchlists')return r.fulfill({json:[{id:1,name:'Fixture',market:'IN',is_default:true,items_count:1}]});
    if(p==='/api/watchlists/1/items')return r.fulfill({json:{watchlist:{id:1,market:'IN'},items:[{id:1,symbol:'AIFIXTURE',exchange:'NSE',source:'fixture',last_price:null,freshness:'UNAVAILABLE',is_realtime:false,filter_category:'NO_SETUP'}]}});
    if(p==='/api/ai/status')return r.fulfill({json:{ai_agents_enabled:true,gemini_enabled:true,provider_status:{gemini_configured:true},quota:{daily_limit:80,used_today:posts,quota_exhausted:false}}});
    if(p==='/api/ai/research/AIFIXTURE'){
      const filing={company:'Fixture issuer',basis:'Consolidated fixture',period_end:'2026-09-30',published_on:'2026-10-16',reviewed_on:'2026-12-31',source_url:'https://example.test/filing',source_location:'p1',freshness:'DATED',metrics:[{label:'Total income',value:123,previous:100,unit:'INR crore'}]};
      return r.fulfill({json:{...(saved?{status:'OK',final_status:'INSUFFICIENT_DATA',summary:'No independently supplied research evidence',evidence:[],what_would_change:[],requires_human_review:true,generated_at:'2026-12-29T10:00:00Z'}:{status:'NOT_ANALYZED'}),symbol:'AIFIXTURE',market:'IN',issuer_filing:filing}});
    }
    if(p==='/api/ai/research/AIFIXTURE/analyze'){
      expect(r.request().method()).toBe('POST');posts++;
      if(posts===1)return r.fulfill({json:{status:'PARTIAL_RESEARCH',agents_run:['technical_research']}});
      saved=true;return r.fulfill({json:{status:'OK',assessment_id:1,final_status:'INSUFFICIENT_DATA'}});
    }
    if(p==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/watchlist');
  const row=page.getByRole('row').filter({hasText:'AIFIXTURE'});
  await expect(row).toBeVisible();
  expect(posts).toBe(0);
  await row.click();
  await expect(page.getByText('Not yet analyzed')).toBeVisible();
  const filing=page.getByTestId('issuer-research-evidence');
  await expect(filing).toBeVisible();
  await filing.locator('summary').click();
  await expect(filing.getByText('Total income')).toBeVisible();
  await expect(filing.getByText('Year ago: 100')).toBeVisible();
  await expect(filing.getByRole('link',{name:'Original issuer filing'})).toHaveAttribute('href','https://example.test/filing');
  expect(posts).toBe(0);
  await page.getByRole('button',{name:'Run AI Research'}).click();
  await expect(page.getByText('Partial research · no verified assessment')).toBeVisible();
  await expect(page.getByText('1/80 quota used',{exact:false})).toBeVisible();
  await page.getByRole('button',{name:'Retry research'}).click();
  await expect(page.getByText('Insufficient Data',{exact:true})).toBeVisible();
  await expect(page.getByText('No independently supplied research evidence')).toBeVisible();
  expect(posts).toBe(2);
});
