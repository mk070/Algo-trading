import { expect, test, type Page } from '@playwright/test';

// Explicit synthetic UI fixtures: no provider requests or actual paper trades.
const day='2026-12-28', serverTime='2026-12-28T12:00:00Z', older='2026-12-24';
const base={order_key:'fixture-pending',study_id:'study-fixture',study_name:'Fixture study',strategy_id:'S01',symbol:'WAIT_FIXTURE',signal_date:day,next_session:'2026-12-29',planned_entry:100,stop_price:95,research_qty:10,practical_qty:10,risk_qty:10,estimated_stop_risk:50,planned_target:{kind:'REFERENCE_2R',price:110,fixed_model_target:false},model_exit_rule:'Model exit: stop or time exit (7 sessions)',initial_capital:20000,data_through_date:day,created_at:serverTime,planned_exit_date:'2027-01-07',signal_reason:'Fixture signal',status:'PENDING',fill:null,exit:null,outcome:null};
const rows=[
  base,
  {...base,order_key:'fixture-filled',symbol:'FILLED_FIXTURE',signal_date:older,next_session:day,status:'FILLED',fill_target:{kind:'REFERENCE_2R',price:111,fixed_model_target:false},fill_model_exit_rule:'Model exit: stop or time exit (7 sessions)',fill:{entry_date:day,entry_price:101,stop_price:96,qty:9,recorded_at:serverTime,trade_key:'fixture-trade'},outcome:{session_date:day,reason:'Observed daily open',recorded_at:serverTime}},
  {...base,order_key:'fixture-skipped',symbol:'SKIPPED_FIXTURE',signal_date:older,next_session:day,status:'SKIPPED',outcome:{session_date:day,status:'SKIPPED',reason:'Gap exceeded allowed entry limit',recorded_at:serverTime}},
  {...base,order_key:'fixture-exited',symbol:'EXITED_FIXTURE',signal_date:'2026-12-22',next_session:'2026-12-23',status:'EXITED',fill:{entry_date:'2026-12-23',entry_price:101,qty:9,recorded_at:'2026-12-23T12:00:00Z'},exit:{exit_date:older,exit_price:99,net_pnl:-20,reason:'Observed stop exit',trade_id:17,recorded_at:'2026-12-24T12:00:00Z'}},
  {...base,order_key:'fixture-unresolved',symbol:'UNRESOLVED_FIXTURE',signal_date:older,next_session:day,planned_entry:null,stop_price:null,practical_qty:null,risk_qty:null,estimated_stop_risk:null,planned_target:{kind:'UNAVAILABLE',price:null,fixed_model_target:false},status:'UNRESOLVED',outcome:{session_date:day,status:'UNRESOLVED',reason:'Missing daily observation'}},
  {...base,order_key:'fixture-cancelled',symbol:'CANCELLED_FIXTURE',signal_date:older,next_session:day,status:'CANCELLED',outcome:{session_date:day,status:'CANCELLED',reason:'Recorded cancellation',recorded_at:serverTime}}
];
const statusRows=[
  {...base,order_key:'date-future',symbol:'FUTURE_FIXTURE',next_session:'2026-12-30'},
  {...base,order_key:'date-today',symbol:'TODAY_FIXTURE',next_session:'2026-12-29'},
  {...base,order_key:'date-overdue',symbol:'OVERDUE_FIXTURE',signal_date:older,next_session:'2026-12-28'},
  {...base,order_key:'date-missing',symbol:'MISSING_FIXTURE',next_session:null},
  {...base,order_key:'date-invalid',symbol:'INVALID_FIXTURE',next_session:'2026-02-31'},
  {...base,order_key:'date-impossible',symbol:'IMPOSSIBLE_FIXTURE',next_session:day},
];
const monitor={paper_only:true,session_date:day,server_time:serverTime,storage_available:true,config:{paper_enabled:false},readiness:{status:'NOT_READY',reason:'LAB_PAPER_DISABLED'},timing:{},counts:{},coverage:{attempt_audit_complete:false},strategies:[],activity:[]};
const study={id:'study-fixture',name:'Fixture study',status:'ACTIVE',capital:20000,is_test:false,start_date:day,risk_pct:.5,max_positions:5};
async function setup(page:Page,variation:'rows'|'empty'|'unavailable'|'invalid'|'session-statuses'='rows'){
  const calls:string[]=[];
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),async r=>{
    const u=new URL(r.request().url());
    calls.push(r.request().method()+' '+u.pathname+u.search);
    switch(u.pathname){
      case '/api/lab/paper-watchlist':
        if(variation==='unavailable')return r.fulfill({status:503,json:{detail:'Fixture unavailable'}});
        if(variation==='session-statuses')return r.fulfill({json:{server_time:'2026-12-29T04:21:00Z',session_date:'2026-12-29',source_data_through_date:day,storage_available:true,coverage:{history_complete:false},setups:statusRows}});
        return r.fulfill({json:{server_time:serverTime,session_date:day,source_data_through_date:day,storage_available:true,coverage:{history_complete:false,reason:'Limited recorded history'},setups:variation==='empty'?[]:variation==='invalid'?[{...base,status:'SYNTHETIC'}]:rows}});
      case '/api/lab/monitor':return r.fulfill({json:{...monitor,session_date:u.searchParams.get('day')||day}});
      case '/api/lab/study':return r.fulfill({json:[study]});
      case '/api/lab/study/study-fixture/paper':return r.fulfill({json:{study,strategies:[{strategy_id:'S01',holding_days:7,config_hash:'fixture'}],holdings:[],daily:[],recent_trades:[],tomorrow_orders:[],staleness:{is_stale:false,status:'DONE'},last_evaluation_id:'fixture',last_evaluated_at:serverTime,data_through_date:day}});
      case '/api/lab/strategies':return r.fulfill({json:[{id:'S01',name:'Fixture Swing rule'}]});
      case '/api/stream':return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
      default:return r.fulfill({json:[]});
    }
  });
  return calls;
}

for(const width of [320,390,1280]){
  test('automatic paper watchlist shows recorded setup lifecycle at '+width+'px',async({page})=>{
    await page.setViewportSize({width,height:844});
    const calls=await setup(page);
    await page.goto('/paper-trading');
    const watchlist=page.getByTestId('swing-paper-watchlist');
    await expect(watchlist.getByRole('heading',{name:'Automatic paper watchlist'})).toBeVisible();
    await expect(watchlist.getByText(/Separate from your manual watchlist/)).toBeVisible();
    await expect(watchlist.getByRole('button',{name:'Waiting (1)'})).toBeVisible();
    const pending=watchlist.getByTestId('paper-setup-fixture-pending');
    await expect(pending.getByText('Fixture Swing rule',{exact:true})).toBeVisible();
    await expect(pending.getByText('Waiting for next session',{exact:true})).toBeVisible();
    await expect(pending.getByText('Planned session 29 Dec 2026',{exact:true})).toContainText('29 Dec 2026');
    await expect(pending.getByText('Est. stop risk',{exact:true}).locator('..')).toContainText('50.00');
    await expect(pending.getByText(/No recorded paper buy/)).toBeVisible();
    await expect(pending.getByText('2R reference target',{exact:true}).locator('..')).toContainText('110.00');
    await expect(pending.getByText(/2R reference, not model exit. No fixed target/)).toBeVisible();
    await expect(pending.getByText(/Model exit: stop or time exit/)).toBeVisible();
    const filled=watchlist.getByTestId('paper-setup-fixture-filled');
    await expect(filled.getByText('Paper entry recorded',{exact:true})).toBeVisible();
    await expect(filled.getByText(/101.00.*9 units/)).toBeVisible();
    await expect(filled.getByText('Fill 2R reference target',{exact:true}).locator('..')).toContainText('111.00');
    await expect(watchlist.getByTestId('paper-setup-fixture-unresolved').getByText('Target',{exact:true}).locator('..')).toContainText('Unavailable');
    await expect(filled.getByText(/exact exchange execution time not recorded/)).toBeVisible();
    const skipped=watchlist.getByTestId('paper-setup-fixture-skipped');
    await expect(skipped.getByText('Gap exceeded allowed entry limit',{exact:true})).toHaveCount(0);
    const previousHeight=(await skipped.boundingBox())!.height;
    await skipped.getByRole('button',{name:'Setup reasons for SKIPPED_FIXTURE'}).click();
    await expect(page.getByRole('dialog',{name:'Setup reasons for SKIPPED_FIXTURE'})).toContainText('Gap exceeded allowed entry limit');
    expect((await skipped.boundingBox())!.height).toBe(previousHeight);
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog',{name:'Setup reasons for SKIPPED_FIXTURE'})).toHaveCount(0);
    await expect(watchlist.getByTestId('paper-setup-fixture-unresolved').getByText(/do not assume a fill/)).toBeVisible();
    await expect(watchlist.getByTestId('paper-setup-fixture-exited').getByText(/Net paper P&L/)).toContainText('20.00');
    await expect(page.getByText('Next-session recorded signals',{exact:true})).toHaveCount(0);
    await watchlist.getByRole('button',{name:'Waiting (1)'}).click();
    await expect(watchlist.locator('article')).toHaveCount(1);
    await watchlist.getByRole('button',{name:'All (6)'}).click();
    await watchlist.getByRole('button',{name:'View recorded activity for EXITED_FIXTURE, 2026-12-24'}).click();
    await expect(page.getByLabel('Swing activity date')).toHaveValue(older);
    await expect.poll(()=>calls.includes('GET /api/lab/monitor?day='+older)).toBeTruthy();
    expect(calls.filter(c=>c==='GET /api/lab/paper-watchlist')).toHaveLength(1);
    expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  });
}

for(const variant of ['empty','unavailable','invalid'] as const){
  test('watchlist '+variant+' has explicit evidence state and no invented setup',async({page})=>{
    const calls=await setup(page,variant);
    await page.goto('/paper-trading');
    const watchlist=page.getByTestId('swing-paper-watchlist');
    if(variant==='empty'){
      await expect(watchlist.getByText(/No recorded automatic setups/)).toBeVisible();
      await expect(watchlist.getByText(/not proof that no strategy was evaluated/)).toBeVisible();
    }else{
      await expect(watchlist.getByText('Automatic watchlist records unavailable.')).toBeVisible();
      await expect(page.getByText('Next-session recorded signals',{exact:true})).toBeVisible();
    }
    await expect(watchlist.locator('article')).toHaveCount(0);
    expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
  });
}


test.describe('calendar-aware pending setups',()=>{
  test.use({timezoneId:'America/Los_Angeles'});
  test('IST server date distinguishes today, future, overdue and unknown without inferring an entry',async({page})=>{
    await page.clock.setFixedTime(new Date('2026-12-29T04:21:00Z'));
    await page.setViewportSize({width:390,height:844});
    const calls=await setup(page,'session-statuses');
    await page.goto('/paper-trading');
    const watchlist=page.getByTestId('swing-paper-watchlist');
    const card=(key:string)=>watchlist.getByTestId('paper-setup-date-'+key);
    await expect(watchlist.locator('article')).toHaveCount(6);
    await expect(card('future').getByText('Waiting for next session',{exact:true})).toBeVisible();
    await expect(card('today').getByText("Today's setup — Awaiting evaluation",{exact:true})).toBeVisible();
    await expect(card('today').getByText(/Planned for today.*after the planned session completes/)).toBeVisible();
    await expect(card('today').getByText(/No recorded paper buy/)).toBeVisible();
    await expect(card('overdue').getByText('Evaluation overdue / not verified',{exact:true})).toBeVisible();
    await expect(card('overdue').getByText(/Do not assume a fill or cancellation/)).toBeVisible();
    for(const key of ['missing','invalid','impossible']){
      await expect(card(key).getByText('Session not verified',{exact:true})).toBeVisible();
      await expect(card(key).getByText(/Outcome requires a completed-session evaluation/)).toBeVisible();
    }
    await expect(watchlist.getByText('Paper entry recorded',{exact:true})).toHaveCount(0);
    await expect(watchlist.getByText('Paper exit recorded',{exact:true})).toHaveCount(0);
    await expect(watchlist.getByRole('button',{name:'Waiting (6)'})).toBeVisible();
    expect(calls.filter(c=>c==='GET /api/lab/paper-watchlist')).toHaveLength(1);
    expect(calls.filter(c=>!c.startsWith('GET '))).toEqual([]);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  });
});
