import { expect, test } from '@playwright/test';
test('ranking counts distinguish strategies and holding variants; filters and sorting do not mutate paper', async ({page})=>{
  await page.addInitScript(()=>{sessionStorage.setItem('algo_trading_workspace_locked','1'); sessionStorage.setItem('algo_trading_api_token','fixture-rank-owner')});
  const variants = [
    {strategy_id:'S01',holding_days:4,rank:1,sample_ok:true,total_trades:150,win_rate:0.45,median_net_expectancy:0.3},
    {strategy_id:'S01',holding_days:7,rank:null,sample_ok:true,total_trades:200,win_rate:0.6,median_net_expectancy:0.2},
    {strategy_id:'S02',holding_days:4,rank:null,sample_ok:false,total_trades:10,win_rate:0},
    {strategy_id:'S03',holding_days:7,rank:2,sample_ok:true,total_trades:110,win_rate:0.4,median_net_expectancy:0.1},
  ];
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),r=>{
    if(r.request().method()!=='GET') throw Error('Unexpected mutation');
    const p=new URL(r.request().url()).pathname;
    if(p==='/api/lab/rank')return r.fulfill({json:{ranked:variants,disclaimer:'Saved fixture rankings'}});
    if(p==='/api/lab/strategies')return r.fulfill({json:[{id:'S01',name:'Fixture pullback'},{id:'S02',name:'Fixture breakout'},{id:'S03',name:'Fixture control'}]});
    if(p==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/strategy-lab?tab=rank');
  await expect(page.getByText('Showing 4 combinations · 3 strategies')).toBeVisible();
  await page.getByLabel('Filter strategy').selectOption('S01');
  await expect(page.getByText('Showing 2 combinations · 1 strategies')).toBeVisible();
  await page.getByLabel('Sort rankings').selectOption('win');
  await expect(page.locator('tbody tr').first()).toContainText('60.0%');
  await page.getByLabel('Filter holding sessions').selectOption('4');
  await expect(page.getByText('Showing 1 combinations · 1 strategies')).toBeVisible();
  await page.getByLabel('Filter strategy').selectOption('all');
  await page.getByLabel('Filter holding sessions').selectOption('all');
  await page.getByLabel('Filter evidence').selectOption('ranked');
  await expect(page.getByText('Showing 2 combinations · 2 strategies')).toBeVisible();
  await page.getByLabel('Filter evidence').selectOption('insufficient');
  await expect(page.locator('tbody tr')).toContainText('0.0%');
  await expect(page.getByLabel('Study calendar days')).toHaveValue('7');
  await page.getByRole('button',{name:'14d',exact:true}).click();
  await expect(page.getByLabel('Study calendar days')).toHaveValue('14');
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBeTruthy();
});
