import { expect, test } from '@playwright/test';
test('Value Radar distinguishes instrument inventory from absent fundamentals and no rejection', async ({page}) => {
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  let radarCalls=0;
  await page.route(url=>url.pathname.startsWith('/api/'), async route=>{
    const url=new URL(route.request().url());
    if (url.pathname==='/api/value-radar') {
      radarCalls++;
      return route.fulfill({json:{market:'IN',ideas:[],summary:{inventory_count:2745,total_scanned:2745,
        evaluated_valuation:0,with_fundamentals:0,no_fundamentals:2745,status:'NOT_EVALUATED',
        latest_snapshot_as_of:null,excluded_valuation:null,excluded_quality:null,excluded_growth:null,excluded_stabilizing:null},
        explanation:'Fixture missing fundamentals'}});
    }
    if(url.pathname==='/api/plan') return route.fulfill({json:{market:'IN',session_date:'2026-12-24',regime:{market:'IN',status:'UNKNOWN',index_symbol:'',last_close:null,sma50:null,sma200:null,detail:'fixture'},signals:[],universe_size:2745,passed_filters:0}});
    if(url.pathname==='/api/market/quote-stream')return route.fulfill({status:200,contentType:'text/event-stream',body:'data: {"type":"status","status":"MARKET_CLOSED","market":"IN"}\n\n'});
    if(url.pathname==='/api/quotes')return route.fulfill({json:{}});
    return route.fulfill({json:[]});
  });
  await page.goto('/');
  await expect(page.getByText('No stored fundamental data.',{exact:false})).toBeVisible();
  await expect(page.getByText('Instrument inventory:',{exact:false})).toContainText('2745');
  await expect(page.getByText('Valuation rejection:',{exact:false})).toContainText('Not evaluated');
  await expect(page.getByText('Snapshot as of:',{exact:false})).toContainText('Unavailable');
  expect(radarCalls).toBe(1);
  await page.getByRole('button',{name:'Refresh fundamentals coverage'}).click();
  await expect.poll(()=>radarCalls).toBe(2);
});
