import { expect, test } from '@playwright/test';

const fixture = {
  symbol:'RELIANCE',market:'IN',report_kind:'INDIA_FUNDAMENTAL_EVIDENCE_V1',company:'Reliance Industries Limited',
  status:'PARTIAL',stored_snapshot:null,
  filing:{
    company:'Reliance Industries Limited', basis:'Consolidated, unaudited', period_end:'2026-09-30',comparison_period_end:'2025-09-30',
    published_on:'2026-10-30',reviewed_on:'2026-12-30',source_url:'https://www.ril.com/sites/default/files/2026-10/SE_30102026_Results.pdf',
    source_location:'PDF pp. 10–11',source:'Issuer filing / earnings release',freshness:'DATED',
    metrics:[{label:'Revenue from operations (excludes GST)',value:332861,unit:'INR crore',previous:258898}],
  },
  unavailable:['Current P/E / P/B','Verified current promoter ownership and pledge'], source_policy:'Read only',
};
test('watchlist shows dated issuer evidence and honest unavailable metrics on mobile', async ({page}) => {
  test.setTimeout(120000);
  await page.setViewportSize({width:390,height:844});
  let reads=0;
  await page.addInitScript(()=>{sessionStorage.setItem('algo_trading_workspace_locked','1');sessionStorage.setItem('algo_trading_api_token','fundamentals-fixture-owner');});
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==='/api/watchlists')return r.fulfill({json:[{id:1,name:'Fixture',market:'IN',is_default:true,items_count:2}]});
    if(p==='/api/watchlists/1/items')return r.fulfill({json:{watchlist:{id:1,market:'IN'},items:[
      {id:1,symbol:'RELIANCE',exchange:'NSE',source:'fixture',last_price:null,freshness:'UNAVAILABLE',is_realtime:false,filter_category:'NO_SETUP'},
      {id:2,symbol:'UNKNOWN',exchange:'NSE',source:'fixture',last_price:null,freshness:'UNAVAILABLE',is_realtime:false,filter_category:'NO_SETUP'}
    ]}});
    if(p==='/api/fundamentals/RELIANCE'){expect(r.request().method()).toBe('GET');reads++;return r.fulfill({json:fixture});}
    if(p==='/api/fundamentals/UNKNOWN'){expect(r.request().method()).toBe('GET');reads++;return r.fulfill({json:{...fixture,symbol:'UNKNOWN',company:'UNKNOWN',status:'NOT_AVAILABLE',filing:null}});}
    if(p==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/watchlist',{waitUntil:'domcontentloaded'});
  const row=page.getByRole('row').filter({hasText:'RELIANCE'});
  await expect(row).toBeVisible();
  expect(reads).toBe(0);
  await row.getByTitle('Fundamental Analysis').click();
  const evidence=page.getByRole('region',{name:'Fundamental evidence for RELIANCE'});
  await expect(evidence.getByText('₹3,32,861 Cr')).toBeVisible();
  await expect(evidence.getByText('Quarter ended 2026-09-30 · released 2026-10-30')).toBeVisible();
  await expect(evidence.getByRole('link',{name:'Open issuer source'})).toHaveAttribute('href',fixture.filing.source_url);
  await expect(evidence.getByText('Current P/E / P/B',{exact:true})).toBeVisible();
  await expect(evidence.getByText('STRONG BUY')).toHaveCount(0);
  await expect(evidence.getByText('Partial evidence',{exact:true})).toBeVisible();
  expect(reads).toBe(1);
  await evidence.getByRole('button',{name:'Reload saved fundamental evidence'}).click();
  await expect(evidence.getByText('₹3,32,861 Cr')).toBeVisible();
  expect(reads).toBe(2);
  await page.getByRole('row').filter({hasText:'UNKNOWN'}).getByTitle('Fundamental Analysis').click();
  const unknown=page.getByRole('region',{name:'Fundamental evidence for UNKNOWN'});
  await expect(unknown.getByText('No fundamental evidence recorded')).toBeVisible();
  await expect(unknown.getByText('₹3,32,861 Cr')).toHaveCount(0);
  expect(reads).toBe(3);
  // Fundamentals specifically are a GET; other existing quote service requests
  // (subscriptions etc.) are unrelated and may use POST.
  expect(await unknown.getByRole('link',{name:'Open issuer source'}).count()).toBe(0);
});
