import { expect, test } from '@playwright/test';
test('F&O comparison is read-only and missing quotes never display zero profit', async ({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),async r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==='/api/fno/backtest/report' && r.request().method()==='POST'){
      return r.fulfill({json:{status:'READY',reason:'Directional evidence only',start_date:'2026-12-11',end_date:'2026-12-24',source:'TEST FIXTURE',archive_samples:0,virtual_capital:20000,fee_model_date:'2026-12-26',evaluated_sessions:['2026-12-23','2026-12-24'],missing_sessions:[],warmup_sessions:[],strategies:[{strategy_id:'test',name:'TEST RULE',kind:'CURRENT_RULE',revision:1,enabled:true,trigger_count:2,directional_hits:1,directional_hit_rate:50,closed_sample_count:0,unresolved_sample_count:0,closed_sample_net_pnl:null,closed_sample_fees:null,closed_sample_win_rate:null,closed_sample_expectancy:null,closed_sample_two_tick_stress_net:null,mean_signed_points:0,directional_halves:[{count:1,mean_points:-1},{count:1,mean_points:1}],execution_diagnostic:'NO_CLOSED_SAMPLES',trial_counts:{NO_ENTRY_QUOTE:1,ONE_ATM_LOT_EXCEEDS_FULL_PREMIUM_RISK_OR_CASH_CAP:1},premium_risk_cap:2000,min_rejected_capital:13801.31,events:[{session:'2026-12-23',trigger_at:'2026-12-23T10:15:00+05:30',direction:'BEARISH',underlying_close:100,points_after_30m:-1,sampled_option:{status:'ONE_ATM_LOT_EXCEEDS_FULL_PREMIUM_RISK_OR_CASH_CAP'}},{session:'2026-12-24',trigger_at:'2026-12-24T10:15:00+05:30',direction:'BULLISH',underlying_close:100,points_after_30m:1,sampled_option:{status:'NO_ENTRY_QUOTE'}}]}]}});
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
  await expect(page.getByText('Mean net per closed sample')).toContainText('—');
  await expect(page.getByText('Net with 2 extra ticks per side')).toContainText('—');
  await expect(page.getByText('Mean signed index points per signal')).toContainText('0');
  await expect(page.getByText('First half -1 (1 signals)')).toBeVisible();
  await expect(page.getByText('Second half 1 (1 signals)')).toBeVisible();
  await expect(page.getByText('no closed samples',{exact:true})).toBeVisible();
  await expect(page.getByText('Lowest rejected lot including costs')).toContainText('13,801.31');
  await expect(page.getByText('Lowest rejected lot including costs')).toContainText('2,000');
  await page.getByRole('button',{name:'View trigger and sampled trade evidence'}).click();
  await expect(page.getByText('Option evidence: no entry quote',{exact:false})).toBeVisible();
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
  await page.goto('/backtests?tool=custom');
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
    if(path === '/api/fno/lab/strategies') return route.fulfill({json:{strategies:[],templates:[], research_candidates:[{strategy_id:'ORB_RETEST_V1',name:'Opening-range retest',kind:'RESEARCH_ONLY'},{strategy_id:'EMA_RECLAIM_V1',name:'EMA reclaim',kind:'RESEARCH_ONLY'},{strategy_id:'FAILED_ORB_V1',name:'Failed opening-range breakout',kind:'RESEARCH_ONLY'},{strategy_id:'TREND_ORB_V1',name:'Morning breakout with trend and extension filters',kind:'RESEARCH_ONLY'},{strategy_id:'REGIME_ORB_V1',name:'Opening range by regime (continuation or reversal)',kind:'RESEARCH_ONLY'}]}});
    if(path === '/api/stream') return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    expect(route.request().method()).toBe('GET');
    return route.fulfill({json:[]});
  });
  await page.goto('/strategy-lab?market=fno');
  const candidates = page.getByRole('region',{name:'Strategy Master research'});
  await expect(candidates.getByText('Research only',{exact:true})).toHaveCount(5);
  await expect(candidates.getByText('Morning breakout with trend and extension filters')).toBeVisible();
  await expect(candidates.getByText('Opening range by regime (continuation or reversal)')).toBeVisible();
  await expect(candidates.getByRole('button',{name:'Activate strategy'})).toHaveCount(0);
  await candidates.getByRole('link',{name:'Compare all F&O strategies'}).click();
  await expect(page.getByRole('tab',{name:'F&O backtest'})).toHaveAttribute('aria-selected','true');
  await expect(page.getByRole('button',{name:'Run comparison'})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
});


test('seven F&O research draft editors are independent of paper slots and compare on the same evidence', async ({page})=>{
  await page.setViewportSize({width:390,height:844});
  const spec={key:'opening_bars',label:'Opening range bars',min:1,max:4,default:2,step:1};
  const researchSpec={key:'breakout_atr',label:'Breakout ATR',min:.05,max:.5,default:.1,step:.05};
  const configured=[{strategy_id:'C1',name:'Current One',template:'OPENING',enabled:true,revision:1,parameters:{opening_bars:2}},{strategy_id:'C2',name:'Current Two',template:'OPENING',enabled:true,revision:2,parameters:{opening_bars:2}}];
  const candidates=[{strategy_id:'R1',name:'Retest'},{strategy_id:'R2',name:'Reclaim'},{strategy_id:'R3',name:'Failed break'},{strategy_id:'R4',name:'Morning trend ORB'},{strategy_id:'R5',name:'Regime ORB'}].map(s=>({...s,kind:'RESEARCH_ONLY',revision:1,parameters:{breakout_atr:.1},parameter_specs:[researchSpec]}));
  let request:any;
  await page.route(u=>!['localhost','127.0.0.1'].includes(u.hostname),r=>r.abort());
  await page.route(u=>u.pathname.startsWith('/api/'),async r=>{
    const path=new URL(r.request().url()).pathname;
    if(path==='/api/fno/lab/strategies')return r.fulfill({json:{strategies:configured,templates:[{id:'OPENING',name:'Opening',parameters:[spec]}],max_strategies:2,research_candidates:candidates}});
    if(path==='/api/fno/backtest/report' && r.request().method()==='POST'){
      request=r.request().postDataJSON();
      const stats={trigger_count:3,directional_hits:1,directional_hit_rate:33.3,closed_sample_count:0,unresolved_sample_count:0,closed_sample_net_pnl:null,closed_sample_fees:null,closed_sample_win_rate:null,events:[]};
      return r.fulfill({json:{status:'READY',reason:'Directional evidence only',start_date:'2026-12-11',end_date:'2026-12-24',source:'TEST FIXTURE',archive_samples:0,virtual_capital:20000,fee_model_date:'2026-12-26',evaluated_sessions:['2026-12-24'],missing_sessions:[],warmup_sessions:[],strategies:[{...candidates[0],...stats},{strategy_id:'DRAFT_FIXTURE',name:'Retest - research draft',kind:'RESEARCH_DRAFT',baseline_id:'R1',baseline_revision:1,baseline_parameters:{breakout_atr:.1},parameters:{breakout_atr:.2},draft_fingerprint:'abcdef123456',...stats}]}});
    }
    if(path==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    expect(r.request().method()).toBe('GET');return r.fulfill({json:[]});
  });
  await page.goto('/strategy-lab?market=fno');
  const buttons=page.getByRole('button',{name:'Fine-tune',exact:true});await expect(buttons).toHaveCount(7);
  for(let i=0;i<7;i++)await expect(buttons.nth(i)).toBeEnabled();
  await buttons.first().click();const config=page.getByRole('form',{name:'Fine-tune Current One'});await expect(config.getByRole('button',{name:'Compare draft'})).toBeDisabled();await config.getByLabel('Opening range bars').fill('3');await expect(config.getByRole('button',{name:'Compare draft'})).toBeEnabled();await config.getByRole('button',{name:'Cancel'}).click();
  await buttons.nth(2).click();const draft=page.getByRole('form',{name:'Fine-tune Retest'});await draft.getByLabel('Breakout ATR').fill('0.8');await expect(draft.getByRole('button',{name:'Compare draft'})).toBeDisabled();await draft.getByLabel('Breakout ATR').fill('0.2');await draft.getByRole('button',{name:'Reset baseline'}).click();await expect(draft.getByLabel('Breakout ATR')).toHaveValue('0.1');await draft.getByLabel('Breakout ATR').fill('0.2');await draft.getByRole('button',{name:'Compare draft'}).click();
  await expect(page.getByRole('heading',{name:'Compare Retest draft'})).toBeVisible();expect(request).toBeUndefined();await page.getByRole('button',{name:'Run draft comparison'}).click();await expect(page.getByText('Research draft · not activated')).toBeVisible();expect(request).toEqual({strategy_id:'R1',baseline_revision:1,parameters:{breakout_atr:.2},days:14});await expect(page.getByText('Draft version: abcdef123456')).toBeVisible();await expect(page.getByText('Baseline directional hits:',{exact:false})).toBeVisible();
  await page.getByRole('tab',{name:'Swing strategies'}).click();await page.getByRole('tab',{name:'F&O backtest'}).click();await expect(page.getByText('Retest - research draft',{exact:true})).toBeVisible();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
});


test('saved private F&O aggregate loads after page reload without a provider comparison',async({page})=>{
  await page.setViewportSize({width:390,height:844});let reports=0;let providerRuns=0;
  await page.route(u=>u.pathname.startsWith('/api/'),r=>{const path=new URL(r.request().url()).pathname;
    if(path==='/api/fno/backtest/report'&&r.request().method()==='GET'){reports++;return r.fulfill({json:{status:'READY',saved_summary_only:true,report_days:90,completed_at:'2026-12-27T07:00:00Z',reason:'Directional evidence only',start_date:'2026-09-26',end_date:'2026-12-24',source:'fixture',archive_samples:0,virtual_capital:20000,fee_model_date:'2026-12-26',evaluated_sessions:['2026-12-24'],missing_sessions:[],warmup_sessions:[],strategies:[{strategy_id:'saved',name:'Saved baseline',kind:'CURRENT_RULE',enabled:true,trigger_count:1,directional_hits:1,directional_hit_rate:100,closed_sample_count:0,unresolved_sample_count:0,closed_sample_net_pnl:null,closed_sample_fees:null,closed_sample_win_rate:null,events:[]}]}});}
    if(path==='/api/fno/backtest/report'||path==='/api/fno/backtest'||path==='/api/fno/backtest/research')providerRuns++;
    if(path==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});return r.fulfill({json:[]});});
  await page.goto('/backtests?market=fno');await expect(page.getByText('Saved private comparison summary.',{exact:false})).toBeVisible();await expect(page.getByRole('heading',{name:'Saved baseline'})).toBeVisible();await expect(page.getByRole('button',{name:'View trigger and sampled trade evidence'})).toHaveCount(0);
  await page.reload();await expect(page.getByRole('heading',{name:'Saved baseline'})).toBeVisible();expect(reports).toBe(2);expect(providerRuns).toBe(0);expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
});
