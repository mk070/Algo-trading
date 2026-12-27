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
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname === '/api/lab/strategies') return route.fulfill({ json: [strategy] });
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
  await page.goto('/backtests');
  await page.getByTestId('run-S01-7').click();
  await expect(page.getByTestId('run-status-S01-7')).toHaveText('DONE', { timeout: 15000 });
  await expect(page.getByTestId('run-S01-7')).toBeEnabled();
  expect(polls).toBeGreaterThanOrEqual(3);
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
