import { expect, test, type Page } from '@playwright/test';

// Explicit test-only recorded-state fixtures. Every API is intercepted; no provider,
// account mutation, market evaluation or external request can be made.
const day='2026-12-28', now='2026-12-28T04:22:00Z';
const contract={instrument_key:'NSE_FO|1234',option_type:'CE',strike:25000,expiry:'2027-01-12',lot_size:65};
const config={paper_enabled:true,provider_configured:true,telegram_enabled:true,telegram_configured:true,alerts_enabled:true};
const ready={status:'READY',reason:'Recorded evaluation evidence only',calendar_open:true,calendar_verified:true,run_allowed:true};
const counts={recorded_attempts:3,completed_evaluations:2,verified_observations:1,signals:1,rejected:1,pending:0,cancelled:1,expired:null,expired_or_cutoff:1,entries:0,exits:0,unresolved:0,no_signal_latest:1};
const fno={storage_available:true,session_date:day,server_time:now,config,readiness:ready,paper_only:true,timing:{last_observation_at:'2026-12-28T04:02:00Z',last_attempt_at:'2026-12-28T04:17:00Z',last_evaluation_at:'2026-12-28T04:16:00Z',next_intended_run_at:'2026-12-28T04:32:00Z'},counts,
  coverage:{attempt_audit_complete:false,reason:'Only recorded calls; historical attempts are not reconstructed.'},
  strategies:[{strategy_id:'RULE_FIXTURE',name:'Fixture rule',enabled:true,revision:1,pnl_scope:'PAPER_ACCOUNT_LIFETIME',balance_as_of_at:'2026-12-28T04:02:00Z',status:'NO_SIGNAL',reason:'No completed-candle trigger',cash:null,equity:null,realized_pnl:null,counts}],
  activity:[{at:'2026-12-28T04:17:00Z',kind:'ATTEMPT',status:'FAILED',reason:'Scheduler request failed; outcome not recorded'},
    {at:'2026-12-28T04:02:00Z',kind:'OBSERVATION',status:'STORED',slot_index:0},
    {at:'2026-12-28T04:01:00Z',kind:'EVENT',event_id:'stored-cancel',event_type:'CANCEL',strategy_id:'RULE_FIXTURE',contract,quantity:65,reason:'Expired pending signal; no fill'},
    {at:'2026-12-28T04:00:00Z',kind:'STRATEGY_RESULT',status:'NO_SIGNAL',strategy_id:'RULE_FIXTURE',reason:'No completed-candle trigger'}]};
const status={status:'READY',enabled:true,provider_configured:true,telegram_enabled:true,telegram_configured:true,alerts_enabled:true,calendar_open:true,calendar_verified:true,run_allowed:true,session_date:day,settings:{virtual_capital_per_strategy:20000,max_premium_risk:2000},accounts:[],candidates:[],recent_events:[]};
const chartFixture={symbol:'FIXTURE',timeframe:'15m',bars:[],markers:[],segments:[],trade_info:{entry_date:day,entry_price:20,exit_date:null,exit_price:null,stop_price:null,target_price:null},history:{status:'DATA_UNAVAILABLE',source:'fixture',note:'No test candles',has_more:false,next_before:null}};
async function setup(page:Page,mode:'fno'|'swing',monitor:(day:string|null)=>any){
  const calls:string[]=[];
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),async r=>{
    const u=new URL(r.request().url());calls.push(`${r.request().method()} ${u.pathname}${u.search}`);
    if(u.pathname===(mode==='fno'?'/api/fno/monitor':'/api/lab/monitor')){const body=monitor(u.searchParams.get('day'));return body?.failure?r.fulfill({status:503,json:{detail:body.failure}}):r.fulfill({json:body});}
    if(u.pathname==='/api/fno/status')return r.fulfill({json:status});
    if(u.pathname==='/api/lab/study')return r.fulfill({json:[]});
    if(u.pathname.endsWith('/chart'))return r.fulfill({json:chartFixture});
    if(u.pathname==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });return calls;
}
const cell=(panel:ReturnType<Page['getByTestId']>,name:string)=>panel.getByText(name,{exact:true}).locator('..');

test('mobile F&O audit separates attempts, completions and one observed archive slot; no fake running',async({page},testInfo)=>{
  await page.setViewportSize({width:320,height:844});
  const calls=await setup(page,'fno',()=>fno);
  await page.goto('/fno-signals');
  const panel=page.getByTestId('fno-activity-monitor');
  await expect(panel.getByText('Paper engine ON',{exact:true})).toBeVisible();
  await expect(panel.getByText('Telegram ON',{exact:true})).toBeVisible();
  await expect(panel.getByText('Ready to evaluate',{exact:true})).toBeVisible();
  await expect(panel.getByText('Ready to evaluate',{exact:true})).not.toHaveText('Running');
  await expect(cell(panel,'Recorded attempts')).toContainText('3');
  await expect(cell(panel,'Completed evaluations')).toContainText('2');
  await expect(cell(panel,'Verified observations')).toContainText('1');
  const pipeline=panel.getByLabel('F&O opportunity pipeline');
  await expect(pipeline.getByText('1 verified windows',{exact:true})).toBeVisible();
  await expect(pipeline.getByText('Not separately counted',{exact:true})).toHaveCount(2);
  await expect(pipeline.getByText('07 · Simulated entry').locator('..')).toContainText('0');
  await expect(cell(panel,'Paper entries')).toContainText('0');
  await expect(cell(panel,'Next intended run')).toContainText('10:02 IST');
  await expect(cell(panel,'Last evaluation result')).toContainText('09:46 IST');
  await expect(panel.getByText('Not a count of all daily no-signal checks.',{exact:false})).toBeVisible();
  await panel.screenshot({path:testInfo.outputPath('fno-status-mobile.png')});
  await expect(panel.getByTestId('activity-timeline')).toBeVisible();
  await expect(panel.getByText('Evaluation attempt · Failed',{exact:true})).toBeVisible();
  await expect(panel.getByText('Archived quote observation',{exact:true})).toBeVisible();
  await expect(panel.getByText('Cancelled signal',{exact:true})).toBeVisible();
  await expect(panel.getByText('Expired pending signal; no fill',{exact:true})).toBeVisible();
  await expect(panel.getByText('Simulated fill',{exact:false})).toHaveCount(0);
  await panel.getByText('Fixture rule',{exact:true}).first().click();
  await expect(panel.getByText('No completed-candle trigger',{exact:true}).first()).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
});

test('F&O selecting a date clears current counts, and failed refresh labels last saved records as stale',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  let fail=false;
  const calls=await setup(page,'fno',selected=>fail?{failure:'Fixture scheduler audit unavailable'}:selected?{...fno,session_date:selected,counts:{recorded_attempts:null,completed_evaluations:null,verified_observations:0,signals:null,entries:0,exits:0},strategies:[],activity:[],timing:{next_intended_run_at:fno.timing.next_intended_run_at},coverage:{attempt_audit_complete:false,reason:'Historical audit unavailable'}}:fno);
  await page.goto('/fno-signals'); const panel=page.getByTestId('fno-activity-monitor');
  await expect(panel.getByText('Paper engine ON',{exact:true})).toBeVisible();
  await panel.getByLabel('F&O activity date').fill('2026-12-24');
  await expect(panel.getByText('Viewing 24 Dec 2026.',{exact:false})).toBeVisible();
  await expect(cell(panel,'Recorded attempts')).toContainText('—');
  await expect(cell(panel,'Verified observations')).toContainText('0');
  await expect(panel.getByText('No recorded activity for 24 Dec 2026.',{exact:false})).toBeVisible();
  expect(calls).toContain('GET /api/fno/monitor?day=2026-12-24');
  await panel.getByRole('button',{name:'Today',exact:true}).click();
  await expect(cell(panel,'Recorded attempts')).toContainText('3');
  fail=true; await panel.getByRole('button',{name:'Refresh F&O activity'}).click();
  await expect(panel.getByText('Activity refresh unavailable',{exact:true})).toBeVisible();
  await expect(panel.getByText('Last saved read only',{exact:true})).toBeVisible();
  await expect(panel.getByText('Paper engine unknown',{exact:true})).toBeVisible();
  await expect(cell(panel,'Recorded attempts')).toContainText('3');
  expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
});

test('only recorded F&O events with an exact identity expose chart actions',async({page})=>{
  const calls=await setup(page,'fno',()=>({...fno,activity:[{kind:'ATTEMPT',status:'READY',at:now,contract},{kind:'EVENT',event_type:'SIGNAL',at:now,contract},{kind:'EVENT',event_type:'ENTRY',event_id:'recorded-entry-fixture',at:now,contract,quantity:65,price:20.5},{kind:'EVENT',event_type:'EXIT',at:now,contract,net_pnl:14}]}));
  await page.goto('/fno-signals'); const panel=page.getByTestId('fno-activity-monitor');
  await expect(panel.getByText('Paper engine ON',{exact:true})).toBeVisible();
  await expect(panel.getByTestId('activity-timeline')).toBeVisible();
  const charts=panel.getByRole('button',{name:/View .*chart for/});await expect(charts).toHaveCount(1);
  await expect(panel.getByText('Simulated fill',{exact:false})).toBeVisible();
  await charts.click(); await expect.poll(()=>calls.some(x=>x==='GET /api/fno/events/recorded-entry-fixture/chart')).toBeTruthy();
  expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
});

test('Swing mobile daily monitor never fabricates intraday observation count or missing historical BUY ledger',async({page},testInfo)=>{
  await page.setViewportSize({width:390,height:844});
  const swingCounts={recorded_attempts:null,recorded_evaluations:1,completed_evaluations:1,verified_observations:null,signals:null,rejected:null,pending:1,cancelled:null,expired:null,entries:null,open_entries_on_selected_day:1,exits:1,unresolved:null,no_signal_latest:null};
  const calls=await setup(page,'swing',()=>({...fno,config:{...config,provider_configured:undefined},counts:swingCounts,source_data_through_date:'2026-12-24',readiness:{...ready,daily_session_finalized:false,reason:'TODAY_DAILY_SESSION_NOT_FINALIZED'},timing:{last_observation_at:'2026-12-24T12:00:00Z',last_attempt_at:null,next_intended_run_at:'2026-12-28T11:45:00Z'},coverage:{attempt_audit_complete:false,reason:'No recorded scheduler job audit for prior calls'},strategies:[{study_id:'study-1',strategy_id:'S01',name:'Fixture swing rule',enabled:true,status:'DATA_UNAVAILABLE',reason:'Daily data not verified',realized_pnl:null,counts:swingCounts,holdings:[{id:42,symbol:'HOLDING_FIXTURE'}]}],studies:[{study_id:'study-1',name:'Fixture study',status:'ACTIVE'}],job_telemetry:{available:false,reason:'No earlier dedicated workflow job records'},activity:[{kind:'EVENT',event_type:'EXIT',trade_id:1,study_id:'study-1',strategy_id:'S01',symbol:'EXIT_FIXTURE',session_date:day,at:'2026-12-28T11:45:00Z',persisted_at:'2026-12-28T11:45:00Z',net_pnl:-10,price:100,quantity:1},{kind:'EVENT',event_type:'OPEN_HOLDING',holding_id:42,study_id:'study-1',strategy_id:'S01',symbol:'HOLDING_FIXTURE',session_date:day,at:null,price:90,quantity:1}]}));
  await page.goto('/paper-trading');const panel=page.getByTestId('swing-activity-monitor');
  await expect(panel.getByText('Paper engine ON',{exact:true})).toBeVisible();
  await expect(cell(panel,'Recorded attempts')).toContainText('—');
  await expect(cell(panel,'Completed evaluations')).toContainText('1');
  await expect(panel.getByText('Verified observations',{exact:true})).toHaveCount(0);
  const pipeline=panel.getByLabel('Swing opportunity pipeline');
  await expect(pipeline.getByText('Not evaluated prospectively',{exact:true})).toHaveCount(2);
  await expect(pipeline.getByText('1 open holdings',{exact:true})).toBeVisible();
  await expect(pipeline.getByText('Use shadow scope',{exact:true})).toBeVisible();
  await expect(panel.getByText('Waiting for daily finalization',{exact:true})).toBeVisible();
  await expect(panel.getByText('Daily data through',{exact:true}).locator('..')).toContainText('24 Dec 2026');
  await expect(cell(panel,'Paper entries')).toContainText('—');
  await expect(panel.getByText('Complete historical entry ledger is unavailable.',{exact:false})).toBeVisible();
  await panel.screenshot({path:testInfo.outputPath('swing-status-mobile.png')});
  await expect(panel.getByTestId('activity-timeline')).toBeVisible();
  await expect(panel.getByText('Execution date only',{exact:true})).toBeVisible();
  await expect(panel.getByText(/Recorded 28 Dec,? 17:15 IST/)).toBeVisible();
  await panel.getByRole('button',{name:'View Paper exit chart for EXIT_FIXTURE'}).click();
  await expect.poll(()=>calls.some(c=>c.startsWith('GET /api/lab/trade/paper/1/chart?'))).toBeTruthy();
  await page.keyboard.press('Escape');
  await panel.getByRole('button',{name:'View Open paper holding chart for HOLDING_FIXTURE'}).click();
  await expect.poll(()=>calls.some(c=>c.startsWith('GET /api/lab/trade/holding/42/chart?'))).toBeTruthy();
  await page.keyboard.press('Escape');
  expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
});

test('first unavailable audit never displays invented zeros or healthy state',async({page})=>{
  await setup(page,'fno',()=>({failure:'Fixture database unavailable'}));
  await page.goto('/fno-signals');const panel=page.getByTestId('fno-activity-monitor');
  await expect(panel.getByText('Activity record unavailable',{exact:true})).toBeVisible();
  await expect(panel.getByText('Paper engine ON',{exact:true})).toHaveCount(0);
  await expect(panel.getByText('Recorded attempts',{exact:true})).toHaveCount(0);
  await expect(panel.getByText('Ready to evaluate',{exact:true})).toHaveCount(0);
});


test('HTTP-200 storage failure is not presented as ready and truncated history is labeled',async({page})=>{
  await setup(page,'fno',()=>({...fno,storage_available:false,counts:{recorded_attempts:null,completed_evaluations:null,verified_observations:null},strategies:[],activity:[],coverage:{attempt_audit_complete:false,activity_truncated:true,reason:'Storage unavailable; counts unknown'}}));
  await page.goto('/fno-signals');const panel=page.getByTestId('fno-activity-monitor');
  await expect(panel.getByText('Storage unavailable',{exact:true})).toBeVisible();
  await expect(panel.getByText('Ready to evaluate',{exact:true})).toHaveCount(0);
  await expect(cell(panel,'Verified observations')).toContainText('—');
  await expect(panel.getByTestId('activity-timeline')).toBeVisible();
  await expect(panel.getByText('Bounded audit:',{exact:false})).toBeVisible();
});

for (const mode of ['fno','swing'] as const) {
  test(`disabled ${mode} monitor distinguishes development runtime and shared study evidence`,async({page})=>{
    await page.setViewportSize({width:390,height:844});
    let enabled=false;
    const calls=await setup(page,mode,()=>({...fno,config:{...config,paper_enabled:enabled},readiness:{...ready,status:'NOT_READY'},counts:{...counts,recorded_attempts:null}}));
    await page.goto(mode==='fno'?'/fno-signals':'/paper-trading');
    const panel=page.getByTestId(mode+'-activity-monitor');
    await expect(panel.getByText('Paper engine OFF',{exact:true})).toBeVisible();
    const note=panel.getByTestId('development-runtime-note');
    if(process.env.PAPER_MONITOR_PRODUCTION_PREVIEW==='1') {
      await expect(note).toHaveCount(0);
    } else {
      await expect(note).toContainText('Development runtime: paper execution is OFF.');
      await expect(note).toContainText('shared database');
      await expect(note).toContainText('not a local run');
    }
    await expect(cell(panel,'Recorded attempts')).toContainText(/(?:\u2014|-)/);
    enabled=true;
    await panel.getByRole('button',{name:`Refresh ${mode==='fno'?'F&O':'Swing'} activity`}).click();
    await expect(panel.getByText('Paper engine ON',{exact:true})).toBeVisible();
    await expect(note).toHaveCount(0);
    expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
  });
}

const morning='2026-12-28T10:05:02+05:30', afternoon='2026-12-28T12:50:42+05:30';
const blockedReason='ONE_ATM_LOT_EXCEEDS_FULL_PREMIUM_RISK_OR_CASH_CAP';
for(const width of [320,390,1280]) {
  test(`known two observations and blocked ORB are visible at ${width}px without inventing 10:04 run or past strategy results`,async({page})=>{
    await page.setViewportSize({width,height:844});
    const actualShape={...fno,config:{...config,paper_enabled:false,telegram_enabled:false},
      timing:{last_attempt_at:null,last_observation_at:afternoon,last_evaluation_at:afternoon,next_intended_run_at:'2026-12-28T13:17:00+05:30'},
      counts:{...counts,recorded_attempts:null,completed_evaluations:null,verified_observations:2,signals:0,rejected:1,entries:0,exits:0,no_signal_latest:1},
      coverage:{attempt_audit_complete:false,latest_state_without_attempt_audit:true},
      strategies:[
        {strategy_id:'EMA',name:'15m 20-bar breakout / EMA50',enabled:true,status:'NO_SIGNAL',reason:'NO_20BAR_BREAKOUT_ALIGNED_WITH_EMA50'},
        {strategy_id:'ORB',name:'30m opening-range breakout',enabled:true,status:'REJECTED',reason:blockedReason,latest_candidate:{status:'REJECTED',reason:blockedReason,total_risk:13801.31,quantity:65,signal_timestamp:'2026-12-28T12:45:00+05:30'}}
      ],
      activity:[
        {kind:'OBSERVATION',at:afternoon,slot_index:13,status:'VERIFIED'},
        {kind:'LATEST_STATE',at:afternoon,status:'READY'},
        {kind:'LATEST_STATE',at:afternoon,status:'NO_SIGNAL',strategy_id:'EMA',reason:'NO_20BAR_BREAKOUT_ALIGNED_WITH_EMA50'},
        {kind:'LATEST_STATE',at:afternoon,status:'REJECTED',strategy_id:'ORB',reason:blockedReason},
        {kind:'EVENT',event_id:'fixture-rejected',event_type:'REJECTED',at:afternoon,status:'REJECTED',strategy_id:'ORB',reason:blockedReason,contract,quantity:65,total_risk:13801.31},
        {kind:'OBSERVATION',at:morning,slot_index:2,status:'VERIFIED'}
      ]};
    const calls=await setup(page,'fno',()=>actualShape);
    await page.goto('/fno-signals');
    const panel=page.getByTestId('fno-activity-monitor'), timeline=panel.getByTestId('activity-timeline');
    await expect(panel.getByText('Run attempts not yet recorded.',{exact:true})).toBeVisible();
    await expect(cell(panel,'Verified observations')).toContainText('2');
    await expect(cell(panel,'Eligible signals')).toContainText('0');
    await expect(cell(panel,'Blocked setups')).toContainText('1');
    await expect(timeline.getByText('Archived quote observation',{exact:true})).toHaveCount(2);
    await expect(timeline.getByText(/10:05 IST/)).toBeVisible();
    await expect(timeline.getByText(/12:50 IST/)).toHaveCount(2);
    await expect(timeline.getByText('Blocked setup',{exact:true})).toBeVisible();
    await expect(timeline.getByText(/Estimated lot exposure.*13,801.31.*not traded/)).toBeVisible();
    await expect(timeline.getByText(/65 units/)).toBeVisible();
    await expect(panel.getByText(/10:04 IST/)).toHaveCount(0);
    await expect(timeline.getByText('Latest saved state',{exact:true})).toHaveCount(0);
    const rule=panel.getByTestId('monitor-strategy-ORB');
    await expect(rule.getByText('Entry blocked',{exact:true})).toBeVisible();
    await expect(rule.getByTestId('strategy-outcome-time')).toContainText('12:50 IST');
    await expect(rule.getByText(/One whole lot exceeds/)).toBeVisible();
    await expect(rule.getByText(/Estimated lot exposure.*65 units/)).toBeVisible();
    await rule.getByText('30m opening-range breakout',{exact:true}).click();
    await expect(rule.getByText(/Technical candle closed.*12:45 IST.*not an entry time/)).toBeVisible();
    await timeline.getByRole('button',{name:'See all 6 records'}).click();
    await expect(timeline.getByText('Latest saved state',{exact:true})).toHaveCount(3);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
    expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
  });
}

test('F&O full 24-window archive coverage shows gap, current window and future separately',async({page})=>{
  await page.setViewportSize({width:320,height:844});
  let fail=false;
  const start=Date.parse('2026-12-29T04:00:00Z');
  const slots=Array.from({length:24},(_,n)=>{
    const when=start+n*15*60_000;
    return {slot_index:n,window_start:new Date(when).toISOString(),window_end:new Date(when+15*60_000).toISOString(),
      intended_run_at:new Date(when+2*60_000).toISOString(),status:n===2?'VERIFIED':n===7?'AWAITING':n<7?'UNOBSERVED':'UPCOMING',
      observation_at:n===2?'2026-12-29T04:34:59Z':null};
  });
  const calls=await setup(page,'fno',()=>fail?{failure:'Fixture refresh unavailable'}:{
    ...fno,session_date:'2026-12-29',server_time:'2026-12-29T05:49:00Z',
    slot_coverage:{status:'AVAILABLE',expected:24,intended_due:8,verified:1,unobserved:6,awaiting:1,upcoming:16,slots}
  });
  await page.goto('/fno-signals');
  const panel=page.getByTestId('fno-activity-monitor'), coverage=page.getByTestId('fno-slot-coverage');
  await expect(coverage.getByText('1 / 24 verified',{exact:true})).toBeVisible();
  await expect(coverage.getByText('Intended checks due',{exact:false})).toContainText('8');
  await expect(coverage.getByText('No archive 6',{exact:true})).toBeVisible();
  await expect(coverage.getByTestId('fno-slot-0')).toHaveAttribute('aria-label','09:32 IST intended · No archived quote');
  await expect(coverage.getByTestId('fno-slot-2')).toHaveAttribute('aria-label','10:02 IST intended · Verified quote at 10:04 IST');
  await expect(coverage.getByTestId('fno-slot-7')).toHaveAttribute('aria-label','11:17 IST intended · Observation window open');
  await expect(coverage.getByTestId('fno-slot-23')).toHaveAttribute('aria-label','15:17 IST intended · Upcoming window');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  fail=true;
  await panel.getByRole('button',{name:'Refresh F&O activity'}).click();
  await expect(coverage.getByText('Last saved read; window statuses may be stale.',{exact:true})).toBeVisible();
  expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
});

test('risk polling evidence is separate from fifteen-minute archive counts',async({page})=>{
  await page.setViewportSize({width:375,height:812});
  const calls=await setup(page,'fno',()=>({...fno,risk_monitor:{enabled:true,mode:'AWAKE_BACKEND_BOUNDED_BOOK_POLLING',interval_seconds:10,always_on:false,durable_coverage:false,last_check:{status:'OBSERVED',checked_at:now,observed_positions:1,closed_positions:0}}}));
  await page.goto('/fno-signals');
  const panel=page.getByTestId('fno-activity-monitor');
  const risk=panel.getByLabel('Open position risk checks');
  await expect(risk.getByText('Experimental polling')).toBeVisible();
  await expect(risk.getByText('Nominal 10s while backend awake · not continuous stream')).toBeVisible();
  await expect(risk.getByText('1 observed positions',{exact:false})).toBeVisible();
  await expect(cell(panel,'Verified observations')).toContainText('1');
  expect(calls.some(c=>c.startsWith('POST'))).toBeFalsy();
});

test('continuous NIFTY watch reports last read only and never inflates 15m coverage',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  let fresh=true;
  const calls=await setup(page,'fno',()=>({...fno,continuous_observation:{enabled:true,status:fresh?'FRESH':'DISCONNECTED',quote:fresh?{price:25100,exchange_ts:now}:null,distinct_trade_timestamps:31,observed_gap_transitions:2,provisional_reference:fresh?{completed_bar_end:now,levels:[{strategy_id:'RULE_FIXTURE',strategy_revision:1,kind:'OPENING_RANGE',high:25020,low:24980,relation:'ABOVE'}]}:null}}));
  await page.goto('/fno-signals');
  const panel=page.getByTestId('fno-activity-monitor');
  const watch=panel.getByLabel('Continuous underlying observation');
  await expect(watch.getByText('At last read: Fresh',{exact:true})).toBeVisible();
  await expect(watch.getByText('Above Opening range',{exact:true})).toBeVisible();
  await expect(watch.getByText('31 distinct trade timestamps',{exact:false})).toBeVisible();
  await expect(watch.getByText('not confirmed signals',{exact:false})).toBeVisible();
  await expect(cell(panel,'Verified observations')).toContainText('1');
  fresh=false; await panel.getByRole('button',{name:'Refresh F&O activity'}).click();
  await expect(watch.getByText('At last read: Disconnected',{exact:true})).toBeVisible();
  await expect(watch.getByText('Above Opening range',{exact:true})).toHaveCount(0);
  expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
});
