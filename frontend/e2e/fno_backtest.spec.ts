import { expect, test } from '@playwright/test';
test('F&O comparison is read-only and missing quotes never display zero profit', async ({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),async r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==='/api/fno/backtest'){
      expect(r.request().method()).toBe('GET');
      return r.fulfill({json:{status:'READY',reason:'Directional evidence only',start_date:'2026-12-11',end_date:'2026-12-24',source:'TEST FIXTURE',archive_samples:0,virtual_capital:20000,fee_model_date:'2026-12-26',evaluated_sessions:['2026-12-24'],missing_sessions:[],warmup_sessions:[],strategies:[{strategy_id:'test',name:'TEST RULE',kind:'CURRENT_RULE',revision:1,enabled:true,trigger_count:1,directional_hits:1,directional_hit_rate:100,closed_sample_count:0,unresolved_sample_count:0,closed_sample_net_pnl:null,closed_sample_fees:null,closed_sample_win_rate:null,events:[{session:'2026-12-24',trigger_at:'2026-12-24T10:15:00+05:30',direction:'BULLISH',underlying_close:100,points_after_30m:1,sampled_option:{status:'NO_ENTRY_QUOTE'}}]}]}});
    }
    if(p==='/api/stream') return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/backtests');
  await page.getByRole('button',{name:'F&O backtest'}).click();
  await expect(page.getByText('No demo results.',{exact:false})).toBeVisible();
  await page.getByRole('button',{name:'Run comparison'}).click();
  await expect(page.getByText('TEST RULE')).toBeVisible();
  await expect(page.getByText('Closed sample net P&L')).toContainText('—');
  await expect(page.getByText('Option profitability not established',{exact:false})).toBeVisible();
  await page.getByRole('button',{name:'View trigger and sampled trade evidence'}).click();
  await expect(page.getByText('no entry quote',{exact:false})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBeTruthy();
});
