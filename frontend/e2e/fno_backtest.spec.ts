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
  await page.getByRole('tab',{name:'F&O backtest'}).click();
  await expect(page.getByText('No demo results.',{exact:false})).toBeVisible();
  await page.getByRole('button',{name:'Run comparison'}).click();
  await expect(page.getByText('TEST RULE')).toBeVisible();
  await expect(page.getByText('Closed sample net P&L')).toContainText('—');
  await expect(page.getByText('Option profitability not established',{exact:false})).toBeVisible();
  await page.getByRole('button',{name:'View trigger and sampled trade evidence'}).click();
  await expect(page.getByText('no entry quote',{exact:false})).toBeVisible();
  await page.getByRole('tab',{name:'Swing strategies'}).click();
  await page.getByRole('tab',{name:'F&O backtest'}).click();
  await expect(page.getByText('TEST RULE')).toBeVisible();
  await expect(page.getByText('Last verified comparison:',{exact:false})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBeTruthy();
});


test('Swing latest dataset run uses the explicit research window and never shows frozen results as fresh', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  let payload:any;
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),async r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==='/api/lab/strategies') return r.fulfill({json:[{id:'S01',name:'TEST SWING',description:'Fixture',enabled:true,parameters:{},config_hash:'fixture',min_history_bars:70}]});
    if(p==='/api/lab/results') return r.fulfill({json:[{id:1,run_id:'frozen',strategy_id:'S01',holding_days:7,capital:20000,data_window:'frozen',total_trades:150,win_rate:.5,total_pnl:9999,total_costs:10,profit_factor:1.1,max_drawdown_pct:1,sample_ok:true,data_start_date:'2021-01-01',data_end_date:'2026-11-05',created_at:'2026-12-25'},{id:2,run_id:'latest',strategy_id:'S01',holding_days:7,capital:20000,data_window:'latest',total_trades:27,sample_min_trades:100,sample_shortfall:73,win_rate:.33,total_pnl:-750,total_costs:20,profit_factor:.5,max_drawdown_pct:4,sample_ok:false,data_start_date:'2025-05-05',data_end_date:'2026-12-24',universe_symbols:67,created_at:'2026-12-27'}]});
    if(p==='/api/lab/run-all'){payload=r.request().postDataJSON();return r.fulfill({json:{submitted:[],data_window:'latest'}});}
    if(p==='/api/stream') return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/backtests');
  await expect(page.getByRole('tablist',{name:'Backtest strategy type'}).getByRole('tab')).toHaveCount(2);
  await expect(page.getByRole('button',{name:'Legacy VCP / pullback'})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Swing scenario lab'})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Data coverage'})).toHaveCount(0);
  await expect(page.getByLabel('Research dataset')).toHaveValue('latest');
  await expect(page.getByText('TEST SWING')).toBeVisible();
  await expect(page.getByText('27 / 100 trades',{exact:false})).toBeVisible();
  await expect(page.getByText('73 more samples needed',{exact:false})).toBeVisible();
  await expect(page.getByText('2026-11-05',{exact:false})).toHaveCount(0);
  await page.getByRole('button',{name:'Run All'}).click();
  await expect.poll(()=>payload?.data_window).toBe('latest');
  expect(payload.capital).toBe(20000);
  await page.getByLabel('Research dataset').selectOption('frozen');
  await expect(page.getByText('2026-11-05',{exact:false})).toBeVisible();
  await expect(page.getByText('150 / 100 trades',{exact:false})).toBeVisible();
});


test('Strategy Master candidates are visible in the Lab and link to the F&O comparison without activation', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await page.route(url=>url.pathname.startsWith('/api/'), async route => {
    const path = new URL(route.request().url()).pathname;
    if(path === '/api/fno/lab/strategies') return route.fulfill({json:{strategies:[],templates:[], research_candidates:[{strategy_id:'ORB_RETEST_V1',name:'Opening-range retest',kind:'RESEARCH_ONLY'},{strategy_id:'EMA_RECLAIM_V1',name:'EMA reclaim',kind:'RESEARCH_ONLY'},{strategy_id:'FAILED_ORB_V1',name:'Failed opening-range breakout',kind:'RESEARCH_ONLY'}]}});
    if(path === '/api/stream') return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    expect(route.request().method()).toBe('GET');
    return route.fulfill({json:[]});
  });
  await page.goto('/strategy-lab?market=fno');
  const candidates = page.getByRole('region',{name:'Strategy Master research'});
  await expect(candidates.getByText('Research only',{exact:true})).toHaveCount(3);
  await expect(candidates.getByRole('button',{name:'Activate strategy'})).toHaveCount(0);
  await candidates.getByRole('link',{name:'Compare all F&O strategies'}).click();
  await expect(page.getByRole('tab',{name:'F&O backtest'})).toHaveAttribute('aria-selected','true');
  await expect(page.getByRole('button',{name:'Run comparison'})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
});
