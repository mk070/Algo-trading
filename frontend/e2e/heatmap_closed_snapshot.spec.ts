import { expect, test } from '@playwright/test';

test('closed NSE renders stored completed-session moves and bounds unavailable tiles; timeout is explicit', async ({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.clock.install({time:new Date('2026-12-27T10:00:00Z')});
  let hang=false;
  let release: (()=>void)|undefined;
  await page.route(u=>!['localhost','127.0.0.1'].includes(u.hostname),r=>r.abort());
  await page.route(u=>u.pathname.startsWith('/api/'),async r=>{
    const p=new URL(r.request().url());
    if(p.pathname==='/api/heatmap'){
      if(hang){await new Promise<void>(resolve=>{release=resolve});return r.abort().catch(()=>{});}
      const stored={symbol:'ACTUAL',name:'Actual stored close',sector:'General',price:110,change:10,change_pct:10,volume:500,freshness:'HISTORICAL',is_realtime:false,quote_source:'upstox',exchange_ts:null,data_session:'2026-12-24',observation_type:'DAILY_CLOSE'};
      const unavailable=Array.from({length:300},(_,i)=>({symbol:'MISSING'+i,name:'No observation',sector:'General',price:null,change:null,change_pct:null,volume:null,freshness:'UNAVAILABLE',is_realtime:false}));
      return r.fulfill({json:{market:'IN',timestamp:'2026-12-27T10:00:00Z',market_session_open:false,snapshot_session:'2026-12-24',snapshot_kind:'COMPLETED_SESSION_HISTORY',total_stocks:301,advancing:1,declining:0,unchanged:0,unavailable:300,known_changes:1,fresh_changes:0,sectors:[{name:'General',count:301,known_changes:1,average_change_pct:10,stocks:[stored,...unavailable]}]}});
    }
    if(p.pathname==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/heatmap');
  const breadth=page.getByRole('region',{name:'Market breadth'});
  await expect(breadth).toContainText('Completed session 2026-12-24');
  await expect(breadth).toContainText('Market closed');
  await expect(breadth).toContainText('1 of 301 monitored stocks');
  await expect(breadth).toContainText('0 fresh realtime');
  const actual=page.locator('article').filter({has:page.getByRole('button',{name:'Open chart ACTUAL'})});
  await expect(actual).toContainText('+10.00%');await expect(actual).toContainText('Completed-session close');
  await expect(actual).toContainText('upstox');await expect(actual).toContainText('2026-12-24');
  await expect(page.getByRole('heading',{name:'Unclassified',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'Open chart MISSING0',exact:true})).toHaveCount(0);
  await expect(page.getByText('Showing comparable day moves only. 300 unavailable moves are hidden.')).toBeVisible();
  await page.getByRole('textbox',{name:'Search stocks'}).fill('MISSING299');
  await expect(page.getByRole('button',{name:'Open chart MISSING299',exact:true})).toBeVisible();
  await page.getByRole('textbox',{name:'Search stocks'}).clear();
  await expect(page.getByRole('button',{name:'Open chart MISSING299',exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'Show unavailable (300)',exact:true}).click();
  const more=page.getByRole('button',{name:'Show more unavailable stocks (60 remaining)'});
  await expect(more).toBeVisible();await expect(page.getByRole('button',{name:'Open chart MISSING299',exact:true})).toHaveCount(0);
  await more.click();await expect(page.getByRole('button',{name:'Open chart MISSING299',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Hide unavailable',exact:true}).click();
  await expect(page.getByRole('button',{name:'Open chart MISSING299',exact:true})).toHaveCount(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  hang=true;
  await page.getByRole('button',{name:'Refresh heatmap'}).click();
  await expect(page.getByRole('button',{name:'Refresh heatmap'})).toBeDisabled();
  await page.clock.fastForward(16_000);
  release?.();
  await expect(page.getByRole('alert')).toContainText('timed out');
  await expect(actual).toContainText('Previous snapshot');
  await expect(page.getByRole('button',{name:'Refresh heatmap'})).toBeEnabled();
  hang=false;await page.getByRole('button',{name:'Retry',exact:true}).click();
  await expect(page.getByRole('alert')).toHaveCount(0);
  await expect(actual).toContainText('Completed-session close');
});


test('live NSE with zero comparable moves offers a readable empty state and optional reveal', async ({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.route(u=>!['localhost','127.0.0.1'].includes(u.hostname),r=>r.abort());
  await page.route(u=>u.pathname.startsWith('/api/'),r=>{
    const p=new URL(r.request().url());
    if(p.pathname==='/api/heatmap')return r.fulfill({json:{market:'IN',timestamp:'2026-12-28T05:00:00Z',market_session_open:true,snapshot_kind:'MARKET_QUOTES',total_stocks:1,advancing:0,declining:0,unchanged:0,known_changes:0,unavailable:1,fresh_changes:0,sectors:[{name:'General',count:1,known_changes:0,average_change_pct:null,stocks:[{symbol:'UNKNOWN',name:'Unknown move',sector:'General',price:100,change:null,change_pct:null,volume:null,freshness:'FRESH',is_realtime:true}]}]}});
    if(p.pathname==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/heatmap');
  await expect(page.getByText('No comparable day movements are available for these stocks.',{exact:false})).toBeVisible();
  await expect(page.getByRole('button',{name:'Open chart UNKNOWN'})).toHaveCount(0);
  await page.getByRole('button',{name:'Show unavailable (1)',exact:true}).click();
  const tile=page.locator('article').filter({has:page.getByRole('button',{name:'Open chart UNKNOWN'})});
  await expect(tile).toContainText('100.00');await expect(tile).toContainText('Unavailable');await expect(tile).not.toContainText('0.00%');
});
