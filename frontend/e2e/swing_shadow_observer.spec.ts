import {expect,test,type Page} from '@playwright/test';

const study={id:'shadow-study-fixture',name:'Shadow observer fixture',status:'ACTIVE',capital:20000,is_test:false,start_date:'2026-12-28',risk_pct:.5,max_positions:5,kill_switch_triggered:false};
const detail={study,strategies:[{strategy_id:'S01',holding_days:7,config_hash:'fixture'}],holdings:[],daily:[],recent_trades:[],tomorrow_orders:[],staleness:{is_stale:false,status:'DONE'},last_evaluation_id:'fixture',last_evaluated_at:'2026-12-28T12:00:00Z',data_through_date:'2026-12-28'};
const common={study_id:study.id,observation_only:true,durable:false,automated:false,candidate_validation:'NOT_EVALUATED',risk_validation:'NOT_EVALUATED'};
const observation={price:102,source:'UPSTOX_LTPC_DISPLAY',price_kind:'LAST_TRADED_PRICE_NOT_EXECUTABLE',instrument_key:'NSE_EQ|INE002A01018',exchange_ts:'2026-12-29T04:21:00Z',provider_ts:'2026-12-29T04:21:00Z',received_ts:'2026-12-29T04:21:00Z',observed_at:'2026-12-29T04:21:01Z',entry_relation:'AT_OR_ABOVE_ENTRY_REFERENCE',stop_relation:'ABOVE_STOP_REFERENCE'};
const target={strategy_id:'S01',kind:'PENDING_SETUP',recorded_paper_state:'PENDING',reference_entry:100,stop_price:95,qty:2};
async function fixture(page:Page,enabled:boolean){
  const requests:string[]=[],marketRequests:string[]=[]; let sessionStatus="NOT_STARTED";
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),r=>{
    const path=new URL(r.request().url()).pathname;
    requests.push(r.request().method()+' '+path);
    if(/quote-stream|chart-stream|bars/.test(path))marketRequests.push(r.request().url());
    switch(path){
      case '/api/lab/study':return r.fulfill({json:[study]});
      case '/api/lab/study/shadow-study-fixture/paper':return r.fulfill({json:detail});
      case '/api/lab/strategies':return r.fulfill({json:[{id:'S01',name:'Fixture strategy'}]});
      case '/api/lab/swing-shadow/session/start': sessionStatus='RUNNING'; return r.fulfill({json:{...common,enabled:true,status:sessionStatus,records:[],slots_total:375,attempted:1,observed_windows:0,unavailable_windows:1,missed_windows:45}});
      case '/api/lab/swing-shadow/session/stop': sessionStatus='STOPPED'; return r.fulfill({json:{...common,enabled:true,status:sessionStatus,records:[]}});
      case '/api/lab/swing-shadow/session/status': return r.fulfill({json:{...common,enabled:true,status:sessionStatus,records:[]}});
      case '/api/lab/swing-shadow/scope':return r.fulfill({json:{...common,enabled:true,status:'READY',records:[],symbols:['FIXTURE'],symbol_cap:8,target_cap:24,target_count:2,excluded_count:0,session_date:'2026-12-29'}});
      case '/api/lab/swing-shadow/status':return r.fulfill({json:{...common,enabled,status:enabled?'NO_SAMPLE':'DISABLED',records:[]}});
      case '/api/lab/swing-shadow/sample':return r.fulfill({json:{...common,enabled:true,status:'SAMPLE_FINISHED',session_date:'2026-12-29',data_through_date:'2026-12-28',started_at:'2026-12-29T04:21:00Z',finished_at:'2026-12-29T04:21:20Z',coverage:'PARTIAL_TARGET_SAMPLE',target_count:2,observed_target_count:1,excluded_count:0,records:[
          {...target,target_id:'observed-fixture',symbol:'OBSERVED_FIXTURE',state:'PRICE_OBSERVED',reason:null,sample_count:1,last:observation},
          {...target,target_id:'missing-fixture',symbol:'MISSING_FIXTURE',state:'NO_OBSERVATION',reason:'NO_FRESH_POST_START_QUOTE',sample_count:0,last:null},
        ]}});
      case '/api/lab/paper-watchlist':return r.fulfill({json:{server_time:'2026-12-29T04:21:00Z',session_date:'2026-12-29',storage_available:true,setups:[]}});
      case '/api/lab/monitor':return r.fulfill({json:{paper_only:true,session_date:'2026-12-29',server_time:'2026-12-29T04:21:00Z',config:{paper_enabled:false},readiness:{},timing:{},counts:{},coverage:{},strategies:[],activity:[]}});
      case '/api/stream':return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
      default:return r.fulfill({json:[]});
    }
  });
  return {requests,marketRequests};
}

test('disabled observer never starts a sample or quote subscription',async({page})=>{
  const {requests:calls,marketRequests}=await fixture(page,false);
  await page.goto('/paper-trading');
  const panel=page.getByTestId('swing-shadow-observer');
  await expect(panel.getByText('Development observer disabled',{exact:true})).toBeVisible();
  await expect(panel.getByRole('button',{name:/Capture bounded/})).toHaveCount(0);
  await expect(panel.getByText(/No observation sample initiated/)).toBeVisible();
  expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
  expect(marketRequests.filter(c=>/OBSERVED_FIXTURE|MISSING_FIXTURE/.test(c))).toEqual([]);
});

for(const width of [390,1280]){
  test('explicit shadow price sample is separate from candidate and paper fills at '+width+'px',async({page})=>{
    await page.setViewportSize({width,height:844});
    const {requests:calls,marketRequests}=await fixture(page,true);
    await page.goto('/paper-trading');
    const panel=page.getByTestId('swing-shadow-observer');
    await expect(panel.getByText('No shadow sample recorded',{exact:true})).toBeVisible();
    expect(calls.filter(c=>c.startsWith('POST '))).toEqual([]);
    await panel.getByRole('button',{name:'Capture bounded 20s price sample'}).click();
    await expect(panel.getByText('Bounded shadow sample finished',{exact:true})).toBeVisible();
    await expect(panel.getByText(/Observed last-traded price/)).toContainText('102.00');
    await expect(panel.getByText(/At or above entry reference/)).toBeVisible();
    await expect(panel.getByText('Observation unverified',{exact:true})).toBeVisible();
    await expect(panel.getByText(/Do not infer no signal or no fill/)).toBeVisible();
    await expect(panel.getByText(/Candidate and risk not evaluated. No paper outcome changed./)).toHaveCount(2);
    await expect(panel.getByText(/Memory only; lost on restart/)).toBeVisible();
    expect(calls.filter(c=>c.startsWith('POST '))).toEqual(['POST /api/lab/swing-shadow/sample']);
    expect(marketRequests.filter(c=>/OBSERVED_FIXTURE|MISSING_FIXTURE/.test(c))).toEqual([]);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  });
}

test('local shadow session explicitly starts and stops without chart subscription',async({page})=>{
  const {requests,marketRequests}=await fixture(page,true);
  await page.goto('/paper-trading');
  const panel=page.getByLabel('Local shadow session');
  await expect(panel.getByText('Not started',{exact:true})).toBeVisible();
  expect(requests.filter(c=>c.startsWith('POST '))).toEqual([]);
  await panel.getByRole('button',{name:'Start local shadow session'}).click();
  await expect(panel.getByText('Running',{exact:true})).toBeVisible();
  await expect(panel.getByText(/Missed 45/)).toBeVisible();
  await panel.getByRole('button',{name:'Stop local shadow session'}).click();
  await expect(panel.getByText('Stopped',{exact:true})).toBeVisible();
  expect(requests.filter(c=>c.startsWith('POST '))).toEqual(['POST /api/lab/swing-shadow/session/start','POST /api/lab/swing-shadow/session/stop']);
  expect(marketRequests.filter(c=>/OBSERVED_FIXTURE|MISSING_FIXTURE/.test(c))).toEqual([]);
});

test('scope preview reads only bounded persisted symbols; no auto launch or quote demand',async({page})=>{
  const {requests,marketRequests}=await fixture(page,true);
  await page.goto('/paper-trading');const panel=page.getByLabel('Local watch scope');
  await expect(panel.getByRole('button',{name:'Review eligible scope'})).toBeVisible();
  expect(requests.filter(c=>c.includes('/swing-shadow/scope'))).toEqual([]);
  await panel.getByRole('button',{name:'Review eligible scope'}).click();
  await expect(panel.getByText(/1\/8 symbols · 2\/24 target rows/)).toContainText('FIXTURE');
  expect(requests.filter(c=>c.includes('/swing-shadow/scope'))).toEqual(['GET /api/lab/swing-shadow/scope']);
  expect(requests.filter(c=>c.startsWith('POST '))).toEqual([]);
  expect(marketRequests.filter(c=>/FIXTURE/.test(c))).toEqual([]);
});
