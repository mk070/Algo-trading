import {expect,test,type Page} from '@playwright/test';

const ids=Array.from({length:10},(_,i)=>'S'+String(i+1).padStart(2,'0'));
const names=['VCP breakout','EMA pullback','Relative strength','Time exit','Momentum breakout','Volume expansion','Trend support','RS proxy','Range contraction','EMA cross'];
const registry=ids.map((id,i)=>({id,name:names[i],description:'Verified fixture rule '+id,enabled:true,min_history_bars:80+i,parameters:{ema:20},parameter_specs:[],config_hash:'fixture'}));
const settings={capital:20000,risk_pct:.5,max_positions:5,holding_days:7,years:3,base_slippage_pct:.1,stress_slippage_pct:.2,stress_fee_multiple:1.25};
const coverage={universe_symbols:533,qualified_symbols:510,source_scope:'Fixture approved local history',source_data_through_date:'2026-12-24',evaluation_start:'2023-12-26',evaluation_end:'2026-12-24',evaluation_sessions:730,warmup_sessions:252,coverage_validation:'METADATA_ONLY_UNTIL_RUN',incomplete_or_excluded_histories:23,unknown_current_qualification:0};
const availability={available:true,status:'AVAILABLE',strategy_ids:ids,coverage,settings,paper_only:true};
const metrics=(i:number)=>({win_pct:i===1?0:61.2+i,closed_trades:110+i,net_pnl:i===1?-1234.5:2000+i*100,profit_factor:i===1?.6:1.42,max_drawdown_pct:6.2,total_costs:121.22,natural_net_pnl:i===1?-1190:1900+i*110,natural_profit_factor:1.31,terminal_marks:2,mean_natural_r:.11});
const emptyMetrics={win_pct:null,closed_trades:null,net_pnl:null,profit_factor:null,max_drawdown_pct:null,total_costs:null,natural_net_pnl:null,natural_profit_factor:null,terminal_marks:null,mean_natural_r:null};
const rankOrder=['S05','S04','S03','S01','S02'];
const eligibleIds=['S05','S03','S01'];
const rows=(phase:'partial'|'complete'|'failed')=>ids.slice(0,5).map((id,i)=>{
  const done=phase==='complete'||i===0,rank=rankOrder.indexOf(id)+1;
  return {strategy_id:id,name:names[i],status:done?'COMPLETE':phase==='failed'?'FAILED':i===1?'RUNNING':'PENDING',
    ...(done?metrics(i):emptyMetrics),stress:done?{...metrics(i),net_pnl:i===1?-1450:1600+i*100}:null,
    qualification:phase==='complete'?(eligibleIds.includes(id)?'ELIGIBLE_HISTORICAL_SCREEN':'BLOCKED'):phase==='failed'?'BLOCKED':'PENDING',
    reasons:phase==='complete'?(eligibleIds.includes(id)?[]:['stress:after_cost_portfolio_pnl:FAIL']):phase==='failed'?['INCOMPLETE_COMPARISON_BATCH',...(!done?['Fixture run failed']:[])]:[],
    rank:phase==='complete'&&rank?rank:null};
});
const report=(phase:'partial'|'complete'|'failed')=>({comparison_id:'fixture-batch-a',status:phase==='partial'?'RUNNING':phase==='complete'?'COMPLETE':'FAILED',progress_pct:phase==='partial'?20:100,coverage:{...coverage,coverage_validation:'FULL_READ_ONLY_HASH_AND_CALENDAR',data_fingerprint:'0123456789abcdef9876543210'},settings,rows:rows(phase),top_three_eligible_ids:phase==='complete'?eligibleIds:[],paper_only:true,independent_validation:false,warning:'Fixture retrospective evidence only.',...(phase==='failed'?{error:'Fixture worker failure'}:{})});
async function fixture(page:Page,opts:{unavailable?:boolean;failed?:boolean;startError?:boolean}={}){
  let phase:'partial'|'complete'|'failed'='partial',statusFailure=false;
  const calls:{method:string;path:string;body?:unknown}[]=[];
  await page.addInitScript(()=>sessionStorage.setItem('algo_trading_api_token','fixture-comparison-owner'));
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),async r=>{
    const req=r.request(),path=new URL(req.url()).pathname,method=req.method();
    calls.push({method,path,body:method==='POST'?req.postDataJSON():undefined});
    if(path==='/api/lab/strategies')return r.fulfill({json:registry});
    if(path==='/api/lab/compare/availability')return r.fulfill({json:opts.unavailable?{available:false,status:'UNAVAILABLE',reason:'Private local dataset is unavailable on this server.',strategy_ids:[],paper_only:true}:availability});
    if(path==='/api/lab/compare'&&method==='POST'){
      expect(req.headers().authorization).toBe('Bearer fixture-comparison-owner');
      if(opts.startError)return r.fulfill({status:409,json:{detail:'Another private comparison is active.'}});
      return r.fulfill({status:202,json:{comparison_id:'fixture-batch-a',status:'PENDING'}});
    }
    if(path==='/api/lab/compare/fixture-batch-a'){
      if(statusFailure)return r.fulfill({status:503,json:{detail:'Fixture status temporarily unavailable'}});
      return r.fulfill({json:report(opts.failed?'failed':phase)});
    }
    if(path==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    if(method!=='GET'&&method!=='HEAD')return r.fulfill({status:403,json:{detail:'Unapproved fixture write'}});
    return r.fulfill({json:[]});
  });
  return {calls,setPhase:(p:typeof phase)=>{phase=p;},failStatus:(flag:boolean)=>{statusFailure=flag;}};
}
test('Strategy Master stays read-only; one selected batch shows partial state, retried status, eligible ranks and explicit local-only shortlist',async({page},info)=>{
  test.setTimeout(60000);await page.setViewportSize({width:1440,height:1000});const f=await fixture(page);
  await page.goto('/strategy-lab');await expect(page.getByRole('heading',{name:'Swing Strategy Master'})).toBeVisible();
  const catalog=page.getByRole('region',{name:'Swing strategy catalog'});await expect(catalog.getByRole('heading',{name:names[0],exact:true})).toBeVisible();
  await expect(catalog.getByRole('heading',{level:3})).toHaveCount(10);
  await catalog.getByLabel('Search strategies').fill('S03');await expect(catalog.getByRole('heading',{level:3})).toHaveCount(1);
  await catalog.getByLabel('Search strategies').clear();await page.screenshot({path:info.outputPath('strategy-master-desktop-fixture.png')});
  expect(f.calls.filter(c=>c.path.startsWith('/api/lab/compare'))).toEqual([]);
  await catalog.getByRole('link',{name:'Open Swing backtests'}).click();
  const batch=page.getByRole('region',{name:'Three-year Swing comparison'});
  await expect(batch.getByText('5 of 10 selected',{exact:false})).toBeVisible();
  await batch.getByRole('button',{name:'Select all (10)',exact:true}).click();await expect(batch.getByRole('button',{name:'Run comparison (10)'})).toBeEnabled();
  await batch.getByRole('button',{name:'Clear',exact:true}).click();await expect(batch.getByRole('button',{name:'Run comparison (0)'})).toBeDisabled();
  await batch.getByRole('button',{name:'Select 5',exact:true}).click();await page.screenshot({path:info.outputPath('batch-selection-desktop-fixture.png')});
  await batch.getByRole('button',{name:'Run comparison (5)'}).click();
  await expect(page.getByTestId('comparison-row-S01')).toContainText('110');
  await expect(page.getByTestId('comparison-row-S02')).toContainText('Result metrics pending.');
  await expect(batch.getByRole('region',{name:'Top three eligible strategies'})).toHaveCount(0);
  await expect(batch.getByRole('checkbox',{name:'Shortlist for paper review'})).toHaveCount(0);
  await expect(batch.getByRole('button',{name:'Run comparison (5)'})).toBeDisabled();
  f.failStatus(true);await expect(batch.getByRole('alert')).toContainText('Status unavailable');
  await expect(batch.getByRole('region',{name:'Top three eligible strategies'})).toHaveCount(0);
  f.failStatus(false);f.setPhase('complete');await batch.getByRole('button',{name:'Retry status'}).click();
  await expect(batch.getByRole('region',{name:'Top three eligible strategies'})).toBeVisible();
  const top=batch.getByRole('region',{name:'Top three eligible strategies'});
  await expect(top.getByRole('heading',{level:3})).toHaveText([names[4],names[2],names[0]]);
  const historical=batch.getByRole('region',{name:'Top three historical win ranks'});await expect(historical.getByRole('heading',{level:3})).toHaveText([names[4],names[3],names[2]]);await expect(historical.getByText('Blocked',{exact:true})).toBeVisible();await expect(page.getByTestId('comparison-row-S04')).toContainText('#2');
  await expect(page.getByTestId('comparison-row-S02')).toContainText('0.0%');
  await expect(page.getByTestId('comparison-row-S02')).toContainText('Blocked');
  await expect(page.getByTestId('comparison-row-S02').getByRole('checkbox')).toHaveCount(0);
  await page.getByTestId('comparison-row-S01').getByText('Evidence & cost stress').click();
  await expect(page.getByTestId('comparison-row-S01')).toContainText('Closed-only net');
  await expect(page.getByTestId('comparison-row-S01')).toContainText('Terminal marks');
  await expect(batch.getByText('Full read-only hash + calendar validated')).toBeVisible();
  await expect(batch.getByRole('checkbox',{name:'Shortlist for paper review',checked:true})).toHaveCount(0);
  await page.getByTestId('comparison-row-S05').getByRole('checkbox').check();
  await page.getByTestId('comparison-row-S01').getByRole('checkbox').check();
  await batch.getByRole('button',{name:'Save shortlist locally'}).click();
  await expect(batch.getByText('Shortlist saved on this device.',{exact:false})).toBeVisible();
  await page.screenshot({path:info.outputPath('batch-ranked-desktop-fixture.png'),fullPage:true});
  const writes=f.calls.filter(c=>!['GET','HEAD'].includes(c.method));
  expect(writes).toEqual([{method:'POST',path:'/api/lab/compare',body:{strategy_ids:ids.slice(0,5)}}]);
  await page.reload();await expect(top).toBeVisible();await expect(page.getByTestId('comparison-row-S05').getByRole('checkbox')).toBeChecked();await expect(page.getByTestId('comparison-row-S01').getByRole('checkbox')).toBeChecked();
  await page.setViewportSize({width:390,height:844});await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  await page.screenshot({path:info.outputPath('batch-ranked-mobile-fixture.png'),fullPage:true});
  expect(f.calls.filter(c=>!['GET','HEAD'].includes(c.method))).toEqual(writes);
});
test('unavailable private history never enables a batch or displays invented performance',async({page},info)=>{
  await page.setViewportSize({width:390,height:844});const f=await fixture(page,{unavailable:true});await page.goto('/backtests');
  const batch=page.getByRole('region',{name:'Three-year Swing comparison'});await expect(batch.getByText('Private local dataset is unavailable on this server.')).toBeVisible();
  await expect(batch.getByRole('button',{name:'Run comparison (0)'})).toBeDisabled();
  await expect(batch.getByRole('region',{name:'Comparison results'})).toHaveCount(0);
  expect(f.calls.filter(c=>!['GET','HEAD'].includes(c.method))).toEqual([]);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  await page.screenshot({path:info.outputPath('unavailable-mobile-fixture.png')});
});
test('a failed batch keeps only verified partial metrics, never ranks or permits shortlist',async({page})=>{
  const f=await fixture(page,{failed:true});await page.goto('/backtests');
  const batch=page.getByRole('region',{name:'Three-year Swing comparison'});
  await batch.getByRole('button',{name:'Run comparison (5)'}).click();
  await expect(batch.getByText('Comparison failed',{exact:true})).toBeVisible();
  await expect(batch.getByRole('alert')).toContainText('Fixture worker failure');
  await expect(page.getByTestId('comparison-row-S01')).toContainText('110');
  await expect(page.getByTestId('comparison-row-S02')).toContainText('Run failed; no result metrics.');
  await expect(batch.getByRole('region',{name:'Top three eligible strategies'})).toHaveCount(0);
  await expect(batch.getByRole('checkbox',{name:'Shortlist for paper review'})).toHaveCount(0);
  expect(f.calls.filter(c=>!['GET','HEAD'].includes(c.method))).toHaveLength(1);
});
test('submission rejection shows actual server error, no fake batch or second write',async({page})=>{
  const f=await fixture(page,{startError:true});await page.goto('/backtests');
  const batch=page.getByRole('region',{name:'Three-year Swing comparison'});
  await batch.getByRole('button',{name:'Run comparison (5)'}).click();
  await expect(batch.getByRole('alert')).toContainText('Another private comparison is active.');
  await expect(batch.getByRole('region',{name:'Comparison results'})).toHaveCount(0);
  expect(f.calls.filter(c=>!['GET','HEAD'].includes(c.method))).toHaveLength(1);
});
