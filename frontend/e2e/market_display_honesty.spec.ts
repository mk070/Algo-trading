import { expect, test } from '@playwright/test';
const stamp='2026-12-24T09:30:00Z';
const today=new Date('2026-12-28T05:00:00Z');

test('native heatmap keeps missing changes separate, labels old refresh, and switches market safely', async ({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.clock.setFixedTime(today);
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  let fail=false;
  await page.route(url=>url.pathname.startsWith('/api/'), async r=>{
    const path=new URL(r.request().url());
    if(path.pathname==='/api/heatmap'){
      const market=path.searchParams.get('market');
      if(market==='IN'&&fail)return r.fulfill({status:503,json:{detail:'Fixture offline'}});
      const name=market==='IN'?'INDIAONLY':'USONLY';
      return r.fulfill({json:{market,timestamp:stamp,total_stocks:2,advancing:1,declining:0,unchanged:0,unavailable:1,known_changes:1,fresh_changes:0,sectors:[{name:'Tech',count:2,known_changes:1,average_change_pct:2,stocks:[{symbol:name,name:'Known',sector:'Tech',price:100,change_pct:2,change:2,volume:10,freshness:'DELAYED',is_realtime:false,quote_source:'upstox',exchange_ts:stamp},{symbol:'MISSING',name:'Missing',sector:'Tech',price:null,change_pct:null,change:null,volume:null,freshness:'UNAVAILABLE',is_realtime:false}]}]}});
    }
    if(path.pathname==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/heatmap');
  const breadth=page.getByRole('region',{name:'Market breadth'});
  await expect(breadth).toContainText('1 Advancing (100%)');await expect(breadth).toContainText('1 Unavailable');await expect(breadth).toContainText('0 fresh realtime');
  const missing=page.locator('article').filter({has:page.getByRole('button',{name:'Open chart MISSING'})});
  await expect(missing).toContainText('Unavailable');await expect(missing).not.toContainText('0.00%');
  const known=page.locator('article').filter({has:page.getByRole('button',{name:'Open chart INDIAONLY'})});
  await expect(known).toContainText('DELAYED');await expect(known).toContainText('upstox');
  fail=true;await page.getByRole('button',{name:'Refresh heatmap'}).click();
  await expect(page.getByRole('alert')).toContainText('previous snapshot');await expect(known).toContainText('Previous snapshot');
  await page.getByRole('button',{name:'United States',exact:true}).last().click();
  await expect(page.getByRole('button',{name:'Open chart USONLY'})).toBeVisible();await expect(page.getByRole('button',{name:'Open chart INDIAONLY'})).toHaveCount(0);
  await expect(page.getByText('LIVE REALTIME DATA')).toHaveCount(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
});

test('watchlist missing day move is not zero and failed refresh is visible', async ({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  let fail=false;
  await page.route(url=>url.pathname.startsWith('/api/'),r=>{
    const p=new URL(r.request().url());
    if(p.pathname==='/api/watchlists')return r.fulfill({json:[{id:1,name:'Fixture',market:'IN',is_default:true,items_count:1}]});
    if(p.pathname==='/api/watchlists/1/items')return fail?r.fulfill({status:503,json:{detail:'Fixture offline'}}):r.fulfill({json:{watchlist:{id:1,market:'IN'},items:[{id:1,symbol:'BLOCKEDSTOCK',exchange:'NSE',source:'fixture',last_price:null,day_change_pct:null,day_volume:null,freshness:'UNAVAILABLE',is_realtime:false,setup:'VCP',state:'BLOCKED',filter_category:'BLOCKED',trigger:null,stop:null,first_failing_check:'Risk gate rejected',signal_freshness:'RECENT_SCAN'}]}});
    if(p.pathname==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/watchlist');const row=page.getByRole('row').filter({hasText:'BLOCKEDSTOCK'});
  await expect(row).toContainText('BLOCKED');await expect(row).toContainText('Unavailable');await expect(row).not.toContainText('0.00%');
  fail=true;await page.getByRole('button',{name:'Refresh',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('Showing previous snapshot');await expect(row).toContainText('PREVIOUS SNAPSHOT');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
});
