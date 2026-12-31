import { expect, test } from '@playwright/test';

const strategy = { id: 'S01', name: 'Fixture Swing Strategy', description: 'Mocked strategy for frontend smoke test', enabled: true, parameters: {}, config_hash: 'test', min_history_bars: 70 };

// Every API request is intercepted: these tests never call a broker, DB, or deployed backend.
test('authorizing a protected workspace remounts the initial Strategy Lab loaders', async ({ page }) => {
  const authenticatedRequests: string[] = [];
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (request.headers()['authorization'] !== 'Bearer local-fixture-token') {
      return route.fulfill({ status: 401, json: { detail: 'Fixture auth required' } });
    }
    authenticatedRequests.push(url.pathname);
    if (url.pathname === '/api/lab/strategies') return route.fulfill({ json: [strategy] });
    if (url.pathname === '/api/stream') return route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"CONNECTED"}\n\n' });
    return route.fulfill({ json: [] });
  });
  await page.goto('/strategy-lab');
  await expect(page.getByRole('heading', { name: 'Private workspace access' })).toBeVisible();
  await page.getByLabel('API token').fill('local-fixture-token');
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await expect(page.getByText(strategy.name)).toBeVisible();
  expect(authenticatedRequests).toContain('/api/lab/strategies');
  expect(authenticatedRequests).not.toContain('/api/lab/runs');
  await expect(page.getByRole('link', {name:'Open Swing backtests'})).toBeVisible();
});

test('backtest polling continues past the first refresh and reports completion', async ({ page }) => {
  let submitted = false;
  let polls = 0;
  let registryReads = 0;
  let resultReads = 0;
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname === '/api/lab/strategies') { registryReads++; return route.fulfill({ json: [strategy] }); }
    if (url.pathname === '/api/lab/results') { resultReads++; return route.fulfill({ json: [] }); }
    if (url.pathname === '/api/lab/run' && request.method() === 'POST') {
      submitted = true;
      return route.fulfill({ json: { run_id: 'fixture-1', status: 'PENDING' } });
    }
    if (url.pathname === '/api/lab/runs') {
      if (!submitted) return route.fulfill({ json: [] });
      polls += 1;
      return route.fulfill({ json: [{ id: 'fixture-1', strategy_id: 'S01', holding_days: 7, capital: 20000, data_window:'latest', status: polls >= 3 ? 'DONE' : 'RUNNING', progress_pct: polls * 20, submitted_at: '2026-12-26T00:00:00Z', completed_at: null, error_message: null }] });
    }
    if (url.pathname === '/api/stream') return route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"CONNECTED"}\n\n' });
    return route.fulfill({ json: [] });
  });
  await page.goto('/backtests?tool=custom');
  await page.getByTestId('run-S01-7').click();
  await expect(page.getByRole('button', {name:'Backtests running'})).toBeDisabled();
  expect(registryReads).toBe(1); expect(resultReads).toBe(1);
  await expect(page.getByTestId('run-status-S01-7')).toHaveText('DONE', { timeout: 15000 });
  await expect(page.getByTestId('run-S01-7')).toBeEnabled();
  expect(polls).toBeGreaterThanOrEqual(3);
  expect(registryReads).toBe(2); expect(resultReads).toBe(2);
});


test('mobile Swing fine-tune submits only changed effective research parameters and shows separate results', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  let payload:any;
  await page.route(u=>u.pathname.startsWith('/api/'), route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==='/api/lab/strategies')return route.fulfill({json:[{...strategy,parameters:{ema_len:20},parameter_specs:[{key:'ema_len',label:'EMA period',min:5,max:60,step:1,integer:true,default:20}]}]});
    if(path==='/api/lab/run'){payload=route.request().postDataJSON();return route.fulfill({json:{run_id:'variant1',data_window:'variant'}});}
    if(path==='/api/lab/runs')return route.fulfill({json:payload?[{id:'variant1',strategy_id:'S01',holding_days:7,capital:20000,data_window:'variant',status:'DONE',progress_pct:100,submitted_at:'2026-12-27',error_message:null}]:[]});
    if(path==='/api/lab/results')return route.fulfill({json:payload?[{id:1,run_id:'variant1',strategy_id:'S01',holding_days:7,capital:20000,data_window:'variant',total_trades:30,sample_ok:false,sample_min_trades:100,total_pnl:-50,parameter_snapshot:{ema_len:25},data_start_date:'2025-01-01',data_end_date:'2026-12-24',universe_symbols:67}]:[]});
    if(path==='/api/stream')return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    expect(route.request().method()).toBe('GET');return route.fulfill({json:[]});
  });
  await page.goto('/strategy-lab');await page.getByRole('button',{name:'Fine-tune',exact:true}).click();
  const form=page.getByRole('form',{name:'Fine-tune '+strategy.name});
  await expect(form.getByRole('button',{name:'Run research backtest'})).toBeDisabled();
  await form.getByLabel('EMA period').fill('100');await expect(form.getByRole('button',{name:'Run research backtest'})).toBeDisabled();
  await form.getByLabel('EMA period').fill('25');await form.getByRole('button',{name:'Reset defaults'}).click();await expect(form.getByLabel('EMA period')).toHaveValue('20');
  await form.getByLabel('EMA period').fill('25');await form.getByRole('button',{name:'Run research backtest'}).click();
  await expect(page).toHaveURL(/variant=variant1/);expect(payload.parameter_overrides).toEqual({ema_len:25});expect(payload.capital).toBe(20000);
  const results=page.getByRole('region',{name:'Fine-tuned research runs'});await expect(results.getByText('30/100 trades',{exact:false})).toBeVisible();
  await expect(results.getByText('Not comparable')).toBeVisible();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
});


test('older exact research link outside the recent run list fetches only its saved result', async ({page}) => {
  let statusReads=0, resultReads=0;
  const run={id:'old-variant',strategy_id:'S01',holding_days:7,capital:20000,data_window:'variant',status:'DONE',progress_pct:100,submitted_at:'2025-12-27',error_message:null};
  const result={id:1,run_id:run.id,strategy_id:'S01',holding_days:7,capital:20000,data_window:'variant',total_trades:25,sample_ok:false,sample_min_trades:100,total_pnl:-80,parameter_snapshot:{ema_len:25},data_start_date:'2025-01-01',data_end_date:'2025-12-24',universe_symbols:67};
  await page.route(u=>u.pathname.startsWith('/api/'), route=>{
    const u=new URL(route.request().url());
    if(u.pathname==='/api/lab/strategies')return route.fulfill({json:[strategy]});
    if(u.pathname==='/api/lab/runs')return route.fulfill({json:[]});
    if(u.pathname==='/api/lab/runs/old-variant'){statusReads++;return route.fulfill({json:run});}
    if(u.pathname==='/api/lab/results'){if(u.searchParams.get('run_id')===run.id){resultReads++;return route.fulfill({json:[result]});}return route.fulfill({json:[]});}
    if(u.pathname==='/api/lab/runs/missing')return route.fulfill({status:404,json:{detail:'Run not found'}});
    if(u.pathname==='/api/stream')return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return route.fulfill({json:[]});
  });
  await page.goto('/backtests?variant=old-variant');
  await expect(page.getByRole('region',{name:'Fine-tuned research runs'}).getByText('25/100 trades',{exact:false})).toBeVisible();
  expect(statusReads).toBe(1);expect(resultReads).toBe(1);
  await page.goto('/backtests?variant=missing');
  await expect(page.getByRole('alert').filter({hasText:'Selected research draft was not found.'})).toBeVisible();
});


test('lock workspace removes token and stops protected loaders until owner unlocks again', async ({page}) => {
  await page.setViewportSize({width:320,height:800});
  let registryReads=0;
  await page.addInitScript(()=>{if(!sessionStorage.getItem('algo_trading_workspace_locked'))sessionStorage.setItem('algo_trading_api_token','lock-fixture');});
  await page.route(u=>u.pathname.startsWith('/api/'), async route=>{
    if(route.request().headers()['authorization']!=='Bearer lock-fixture')return route.fulfill({status:401,json:{detail:'Private workspace'}});
    if(new URL(route.request().url()).pathname==='/api/lab/strategies'){registryReads++;return route.fulfill({json:[strategy]});}
    if(new URL(route.request().url()).pathname==='/api/stream')return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return route.fulfill({json:[]});
  });
  await page.goto('/strategy-lab'); await expect(page.getByText(strategy.name)).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  const count=registryReads;
  await page.getByRole('button',{name:'More workspace actions'}).click();
  await page.getByRole('button',{name:'Lock workspace'}).click();
  await expect(page.getByRole('heading',{name:'Private workspace access'})).toBeVisible();
  expect(await page.evaluate(()=>sessionStorage.getItem('algo_trading_api_token'))).toBeNull();
  await expect(page.getByText(strategy.name)).not.toBeVisible(); expect(registryReads).toBe(count);
  await page.getByLabel('API token').fill('lock-fixture');await page.getByRole('button',{name:'Unlock workspace'}).click();
  await expect(page.getByText(strategy.name)).toBeVisible();expect(registryReads).toBeGreaterThan(count);
});

test('mobile Strategy Master shows executable stop and holding rules, gated historical evidence, and no ignored registry flags', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const rows=[
    {...strategy,id:'S02',name:'Donchian fixture',description:'Stop at channel low',config_hash:'9648f86efc756da085937d0a62d5a447',parameters:{donchian_len:20,vol_multiplier:1.5,stop_atr_mult:1.5,stop_at_channel_low:true,holding_days:[4,7,10,15]},parameter_specs:[{key:'stop_atr_mult',label:'Stop distance (ATR multiple)',min:0.5,max:4,step:0.1,integer:false,default:1.5}]},
    {...strategy,id:'S04',name:'RSI time-only fixture',config_hash:'269823709742f7d413fe29c2cd3c7167',parameters:{rsi_len:2,rsi_oversold:10,holding_days:[4,7]}},
    {...strategy,id:'S09',name:'Changed NR7 fixture',config_hash:'changed-parameters',parameters:{nr_bars:7,stop_atr_mult:2,holding_days:[4,7],entry_buffer_pct:0.1},parameter_specs:[{key:'stop_atr_mult',label:'Stop distance (ATR multiple)',min:0.5,max:4,step:0.1,integer:false,default:2}]},
  ];
  await page.route(u=>u.pathname.startsWith('/api/'), route=>{
    const path=new URL(route.request().url()).pathname;
    expect(route.request().method()).toBe('GET');
    if(path==='/api/lab/strategies')return route.fulfill({json:rows});
    if(path==='/api/stream')return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return route.fulfill({json:[]});
  });
  await page.goto('/strategy-lab');
  const don=page.locator('article').filter({has:page.getByRole('heading',{name:'Donchian fixture'})});
  const rsi=page.locator('article').filter({has:page.getByRole('heading',{name:'RSI time-only fixture'})});
  const nr7=page.locator('article').filter({has:page.getByRole('heading',{name:'Changed NR7 fixture'})});
  await expect(don.getByText(/1.5.*daily ATR14 below fill/)).toBeVisible();
  await expect(don.getByText('4 / 7 / 10 / 15',{exact:true})).toBeVisible();
  await expect(don.getByText('Gate failed',{exact:true})).toBeVisible();
  await expect(don.getByText('230 exits',{exact:true})).toBeVisible();
  await expect(rsi.getByText(/No price stop/)).toBeVisible();
  await expect(rsi.getByText('No executable trades',{exact:true})).toBeVisible();
  await expect(nr7.getByText('Gate failed',{exact:true})).toHaveCount(0);
  await don.getByText('Rule details and parameters',{exact:true}).click();
  await expect(don.getByText(/Close above prior 20-session high/)).toBeVisible();
  await expect(don.getByText(/stop at channel low/i)).toHaveCount(0);
  await nr7.getByText('Rule details and parameters',{exact:true}).click();
  await expect(nr7.getByText(/No intraday buy-stop trigger/)).toBeVisible();
  await page.getByText('Why stops may hit early',{exact:true}).click();
  await expect(page.getByText(/Wider stops reduce permitted quantity/)).toBeVisible();
  await expect(page.getByText(/0\/10 passed historical gates/)).toHaveCount(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
});
