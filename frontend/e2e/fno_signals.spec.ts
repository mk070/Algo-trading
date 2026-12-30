import { expect, test } from '@playwright/test';

const empty = {
  status: 'MARKET_CLOSED', market_state: 'MARKET_CLOSED', calendar_open: false,
  session_date: '2026-12-26', provider_configured: true, enabled: true,
  run_allowed: false, initialized: false, candidates: [], accounts: [], recent_events: [],
  settings: { virtual_capital_per_strategy: 20000, max_premium_risk: 2000 },
};
const contract = {
  instrument_key: 'FIXTURE_OPTION_KEY', expiry: '2027-01-14', strike: 25000,
  option_type: 'CE', lot_size: 75, tick_size: .05, bid: 19.95, ask: 20,
  bid_size: 150, ask_size: 225, volume: 1000, oi: 4000,
  quote_timestamp: '2026-12-28T04:02:00Z',
};
const observed = {
  ...empty, status: 'READY', market_state: 'OPEN', calendar_open: true, provider_market_open: true,
  run_allowed: true, initialized: true, source: 'upstox', candles_source: 'upstox', spot: 24990,
  secondary: { source: 'angelone', status: 'UNAVAILABLE', reason: 'Fixture secondary check unavailable', as_of: '2026-12-28T04:02:00Z' },
  as_of: '2026-12-28T04:02:00Z', snapshot_age_seconds: 7, session_date: '2026-12-28',
  accounts: [{ strategy_id: 'FIXTURE_BREAKOUT', strategy_name: 'Fixture breakout', initial_capital: 20000, cash: 18450, equity: 19950, realized_pnl: 0 }],
  candidates: [{ strategy_id: 'FIXTURE_BREAKOUT', status: 'SIGNAL', reason: 'Fixture completed-candle assessment', contract,
    quantity: 75, estimated_entry: 20, estimated_cost: 80, total_risk: 1580, signal_timestamp: '2026-12-28T04:00:00Z' }],
  recent_events: [{ event_id: 'fixture-1', strategy_id: 'FIXTURE_BREAKOUT', event_type: 'ENTRY',
    observed_at: '2026-12-28T04:01:00Z', contract, quantity: 75, price: 20.25, fees: 35, reason: 'Observed fixture ask' }],
};

test.beforeEach(async ({ page }) => {
  // No requests to market data, production or other external destinations.
  await page.route(url => !['localhost', '127.0.0.1'].includes(url.hostname), route => route.abort());
});

test('closed F&O dashboard does not fabricate paper balances or call evaluation', async ({ page }) => {
  let posts = 0;
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    if (route.request().method() === 'POST') posts++;
    if (new URL(route.request().url()).pathname === '/api/fno/status') return route.fulfill({ json: empty });
    return route.fulfill({ json: [] });
  });
  await page.goto('/fno-signals');
  await expect(page.getByRole('heading', { name: 'F&O paper signals' })).toBeVisible();
  await expect(page.getByText('No paper account state initialized yet.', { exact: false })).toBeVisible();
  await expect(page.getByText('No recorded paper activity yet.', { exact: false })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Evaluate paper signals' })).toBeDisabled();
  await expect(page.getByText('MARKET CLOSED', { exact: true }).first()).toBeVisible();
  expect(posts).toBe(0);
});

test('full lot premium and actual paper fills are clearly separated from estimates', async ({ page }) => {
  let posts = 0;
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const url = new URL(route.request().url());
    if (url.pathname === '/api/fno/run') {
      posts++;
      expect(route.request().method()).toBe('POST');
      return route.fulfill({ json: { ...observed, status: 'NO_ELIGIBLE_CONTRACT', reason: 'No contract within premium risk budget' } });
    }
    if (url.pathname === '/api/fno/status') return route.fulfill({ json: posts ? { ...observed,
      status: 'NO_ELIGIBLE_CONTRACT', candidates: [{ strategy_id: 'FIXTURE_BREAKOUT', status: 'NO_ELIGIBLE_CONTRACT', reason: 'No affordable complete lot' }] } : observed });
    return route.fulfill({ json: [] });
  });
  await page.goto('/fno-signals');
  const candidate = page.getByTestId('fno-candidate-FIXTURE_BREAKOUT');
  const account = page.getByTestId('fno-account-FIXTURE_BREAKOUT');
  const provenance = page.getByTestId('fno-provenance');
  await expect(page.getByTestId('fno-candles-source')).toHaveText('Upstox');
  await expect(provenance.getByText('UNAVAILABLE', { exact: true })).toBeVisible();
  await expect(page.getByLabel('F&O market and provider status').getByText('READY', { exact: true })).toBeVisible();
  await expect(candidate.getByText('₹1,500.00', { exact: true })).toBeVisible();
  await expect(candidate.getByText('75 units', { exact: true }).first()).toBeVisible();
  await expect(candidate.getByText('₹1,580.00', { exact: true })).toBeVisible();
  await expect(account.getByText('₹20,000.00', { exact: true })).toBeVisible();
  await expect(page.getByTestId('fno-event-history').getByText('Simulated fill', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Evaluate paper signals' })).toBeEnabled();
  await page.getByRole('button', { name: 'Evaluate paper signals' }).click();
  await candidate.getByRole('button',{name:'Why this candidate: FIXTURE_BREAKOUT'}).click();
  await expect(page.getByRole('dialog',{name:'Why this candidate: FIXTURE_BREAKOUT'})).toContainText('No affordable complete lot');
  await page.keyboard.press('Escape');
  await expect(candidate.getByText('₹1,500.00', { exact: true })).toHaveCount(0);
  expect(posts).toBe(1);
});

test('private F&O 401 unlocks through owner token without fetching real data', async ({ page }) => {
  let authorized = 0;
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const url = new URL(route.request().url());
    if (url.pathname === '/api/fno/status') {
      if (route.request().headers()['authorization'] !== 'Bearer fixture-owner-token') {
        return route.fulfill({ status: 401, json: { detail: 'Private F&O requires authorization' } });
      }
      authorized++;
      return route.fulfill({ json: empty });
    }
    return route.fulfill({ json: [] });
  });
  await page.goto('/fno-signals');
  await expect(page.getByRole('heading', { name: 'Private workspace access' })).toBeVisible();
  await page.getByLabel('API token').fill('fixture-owner-token');
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await expect(page.getByText('No paper account state initialized yet.', { exact: false })).toBeVisible();
  expect(authorized).toBeGreaterThan(0);
});


test('Angel One candle fallback and historical cross-check remain diagnostics only', async ({ page }) => {
  let posts = 0;
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const url = new URL(route.request().url());
    if (route.request().method() === 'POST') posts++;
    if (url.pathname === '/api/fno/status') return route.fulfill({ json: { ...observed,
      candles_source: 'angelone', secondary: { source: 'angelone', status: 'VERIFIED', reason: 'Fixture prior cross-check',
        as_of: '2026-12-28T03:57:00Z', compared_quotes: 2, max_mid_difference_pct: 0.5, historical_observation: true },
      candidates: [], recent_events: [], accounts: [], initialized: false } });
    return route.fulfill({ json: [] });
  });
  await page.goto('/fno-signals');
  const provenance = page.getByTestId('fno-provenance');
  await expect(page.getByTestId('fno-candles-source')).toHaveText('Angel One');
  await expect(page.getByLabel('F&O market and provider status').getByText('Upstox', { exact: true })).toBeVisible();
  await expect(provenance.getByText('VERIFIED', { exact: true })).toBeVisible();
  await expect(provenance.getByText('Prior check only', { exact: false })).toBeVisible();
  await expect(provenance.getByText('Compared 2 contemporaneous quote(s)', { exact: false })).toBeVisible();
  await expect(page.getByText('No recorded paper activity yet.', { exact: false })).toBeVisible();
  expect(posts).toBe(0);
});



test('F&O strategy configuration is separate from signal monitoring; create, edit, activate and replay saved rule', async ({ page }) => {
  let strategies = [{ strategy_id:'FIXTURE_BREAKOUT', name:'Breakout fixture', template:'TREND_BREAKOUT', enabled:true, revision:1,
    parameters:{lookback_bars:20, ema_period:50}, initial_capital:20000 }];
  const templates = [{ id:'TREND_BREAKOUT', name:'Trend breakout', description:'Fixture rules', parameters:[
    {key:'lookback_bars', label:'Lookback bars', min:5, max:40, default:20},
    {key:'ema_period', label:'EMA period', min:20, max:60, default:50}
  ]}];
  let replayed = '', runCount = 0;
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const url = new URL(route.request().url());
    const method = route.request().method();
    if(url.pathname === '/api/fno/lab/strategies' && method === 'GET') return route.fulfill({json:{strategies,templates,max_strategies:6}});
    if(url.pathname === '/api/fno/lab/strategies' && method === 'POST') {
      const payload = route.request().postDataJSON();
      expect(payload).toEqual({name:'My variant',template:'TREND_BREAKOUT',parameters:{lookback_bars:15,ema_period:50}});
      const created = {strategy_id:'NEW_FIXTURE',name:payload.name,template:payload.template,enabled:false,revision:1,parameters:payload.parameters,initial_capital:20000};
      strategies = [...strategies,created];
      return route.fulfill({json:created});
    }
    if(url.pathname === '/api/fno/lab/strategies/NEW_FIXTURE' && method === 'PATCH') {
      const payload = route.request().postDataJSON();
      expect(payload).toEqual({name:'Updated variant',parameters:{lookback_bars:15,ema_period:40}});
      strategies = strategies.map(s => s.strategy_id === 'NEW_FIXTURE' ? {...s, ...payload, revision:2} : s);
      return route.fulfill({json:strategies[1]});
    }
    if(url.pathname.startsWith('/api/fno/strategies/') && method === 'PUT') {
      const id = url.pathname.split('/').pop();
      const payload = route.request().postDataJSON();
      strategies = strategies.map(s => s.strategy_id === id ? {...s,enabled:payload.enabled} : s);
      return route.fulfill({json:{strategy_id:id,enabled:payload.enabled}});
    }
    if(url.pathname === '/api/fno/status') return route.fulfill({json:observed});
    if(url.pathname === '/api/fno/run') { runCount++; return route.fulfill({status:500,json:{detail:'Unexpected evaluation'}}); }
    if(url.pathname === '/api/fno/history') {
      replayed = url.searchParams.get('strategy_id') || '';
      return route.fulfill({json:{status:'READY',reason:'Fixture historical bars only',session_date:'2026-12-24',source:'upstox',candles:[{timestamp:'2026-12-24T04:00:00Z',close:25000}],strategies:[]}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto('/strategy-lab?market=fno');
  await expect(page.getByRole('button',{name:'F&O',exact:true})).toHaveAttribute('aria-pressed','true');
  await expect(page.getByRole('heading',{name:'F&O strategy management'})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Independent virtual accounts'})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Evaluate paper signals'})).toHaveCount(0);
  await expect(page.getByTestId('fno-lab-strategy-FIXTURE_BREAKOUT').getByRole('button',{name:'Edit strategy'})).toBeDisabled();
  await page.getByRole('button',{name:'Add strategy'}).click();
  await page.getByLabel('Strategy name').fill('My variant');
  await page.getByLabel('Lookback bars').fill('15');
  await page.getByRole('button',{name:'Create paused strategy'}).click();
  const variant = page.getByTestId('fno-lab-strategy-NEW_FIXTURE');
  await expect(variant.getByText('Paused',{exact:true})).toBeVisible();
  await variant.getByRole('button',{name:'Edit strategy'}).click();
  await page.getByLabel('Strategy name').fill('Updated variant');
  await page.getByLabel('EMA period').fill('40');
  await page.getByRole('button',{name:'Save configuration'}).click();
  await expect(variant.getByRole('heading',{name:'Updated variant'})).toBeVisible();
  await expect(variant.getByText('Revision 2',{exact:false})).toBeVisible();
  await variant.getByRole('button',{name:'Activate strategy'}).click();
  await variant.getByRole('button',{name:'Confirm activation'}).click();
  await expect(variant.getByText('Active',{exact:true})).toBeVisible();
  await expect(variant.getByRole('button',{name:'Edit strategy'})).toBeDisabled();
  await variant.getByRole('button',{name:'Select for replay'}).click();
  await page.getByRole('button',{name:'Replay latest session'}).click();
  await expect(page.getByText('Fixture historical bars only',{exact:false})).toBeVisible();
  expect(replayed).toBe('NEW_FIXTURE');
  await variant.getByRole('button',{name:'Pause strategy'}).click();
  await variant.getByRole('button',{name:'Confirm pause'}).click();
  await expect(variant.getByText('Paused',{exact:true})).toBeVisible();
  await page.getByRole('link',{name:'View paper signals'}).click();
  await expect(page.getByRole('heading',{name:'F&O paper signals'})).toBeVisible();
  await expect(page.getByRole('button',{name:'Add strategy'})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Pause strategy'})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Replay latest session'})).toHaveCount(0);
  await page.getByRole('link',{name:'Manage strategies in Strategy Lab'}).click();
  await expect(page.getByRole('heading',{name:'F&O strategy management'})).toBeVisible();
  await page.getByRole('button',{name:'Swing',exact:true}).click();
  await expect(page.getByRole('button',{name:'Swing',exact:true})).toHaveAttribute('aria-pressed','true');
  expect(runCount).toBe(0);
});

test('strategy editor handles backend rejection without phantom strategy', async ({ page }) => {
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const path = new URL(route.request().url()).pathname;
    if(path === '/api/fno/lab/strategies' && route.request().method() === 'POST') return route.fulfill({status:409,json:{detail:'Fixture registry limit'}});
    if(path === '/api/fno/lab/strategies') return route.fulfill({json:{strategies:[],max_strategies:6,templates:[{id:'OPENING_RANGE',name:'Opening range',description:'Fixture rules',parameters:[{key:'opening_bars',label:'Opening bars',min:1,max:4,default:2}]}]}});
    return route.fulfill({json:[]});
  });
  await page.goto('/strategy-lab?market=fno');
  await page.getByRole('button',{name:'Add strategy'}).click();
  await page.getByLabel('Strategy name').fill('Rejected fixture');
  await page.getByRole('button',{name:'Create paused strategy'}).click();
  await expect(page.getByRole('alert')).toContainText('Fixture registry limit');
  await expect(page.getByLabel('Strategy name')).toHaveValue('Rejected fixture');
  await expect(page.getByText('No saved strategies yet.',{exact:false})).toBeVisible();
});

test('strategy count and unresolved paper observations disable configuration controls', async ({ page }) => {
  const entries = Array.from({length:6}, (_,i) => ({strategy_id:'LOCK_'+i,name:'Variant '+i,template:'OPENING_RANGE',enabled:i===0,parameters:{opening_bars:2},revision:1,has_open_position:i===0,has_pending_signal:i===1}));
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    if(new URL(route.request().url()).pathname === '/api/fno/lab/strategies') return route.fulfill({json:{strategies:entries,max_strategies:6,templates:[{id:'OPENING_RANGE',name:'Opening range',description:'Fixture',parameters:[{key:'opening_bars',label:'Opening bars',min:1,max:4,default:2}]}]}});
    return route.fulfill({json:[]});
  });
  await page.goto('/strategy-lab?market=fno');
  await expect(page.getByRole('button',{name:'Add strategy'})).toBeDisabled();
  await expect(page.getByText('Strategy limit reached.',{exact:false})).toBeVisible();
  await expect(page.getByTestId('fno-lab-strategy-LOCK_0').getByRole('button',{name:'Pause strategy'})).toBeDisabled();
  await expect(page.getByTestId('fno-lab-strategy-LOCK_1').getByRole('button',{name:'Edit strategy'})).toBeDisabled();
});


test('F&O open paper position and events open exact option chart; expired history stays unavailable', async ({page}) => {
  const calls:{method:string;path:string;query:string}[] = [];
  await page.addInitScript(()=>{const written:string[]=[];(window as any).__optionBadgeQA=written;
    const original=CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText=function(t,x,y,maxWidth?){written.push(t);if(written.length>3000)written.splice(0,1500);return maxWidth===undefined?original.call(this,t,x,y):original.call(this,t,x,y,maxWidth);};});
  const position = {signal_key:'fixture-position',contract,quantity:75,entry_price:20.25,entered_at:'2026-12-28T04:01:00Z',planned_exit_at:'2026-12-28T04:31:00Z',status:'OPEN'};
  const expiredContract = {...contract,instrument_key:'FIXTURE_EXPIRED',expiry:'2026-12-24'};
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const req=route.request();
    const url=new URL(req.url());
    calls.push({method:req.method(),path:url.pathname,query:url.search});
    if(url.pathname === '/api/fno/status') return route.fulfill({json:{
      ...observed,
      accounts:[{...observed.accounts[0],open_position:position}],
      recent_events:[...observed.recent_events,{event_id:'fixture-expired',strategy_id:'FIXTURE_BREAKOUT',event_type:'EXIT',
        observed_at:'2026-12-24T04:31:00Z',contract:expiredContract,quantity:75,price:23.25,net_pnl:100,reason:'Recorded time exit'}],
    }});
    if(url.pathname === '/api/fno/positions/FIXTURE_BREAKOUT/chart') {
      expect(url.searchParams.get('signal_key')).toBe('fixture-position');
      return route.fulfill({json:{
        symbol:'NIFTY 25000 CE',timeframe:'15m',
        bars:[{time:1798430400,open:20,high:21,low:19,close:20.25,volume:75},
          {time:1798431300,open:20.25,high:22,low:20,close:21,volume:150}],
        markers:[{date:'2026-12-28T04:01:00Z',time:1798430400,price:20.25,type:'BUY',label:'Recorded entry',color:'#34d399'}],
        segments:[{startTime:1798430400,endTime:1798431300,price:20.25,type:'ENTRY',color:'#34d399'}],trade_info:{entry_date:position.entered_at,entry_price:20.25,exit_date:null,exit_price:null,
          stop_price:18.5,target_price:null,planned_exit_date:position.planned_exit_at},
        history:{status:'READY',source:'upstox_option',price_basis:'raw_option',has_more:false,next_before:null}
      }});
    }
    if(url.pathname === '/api/fno/events/fixture-expired/chart') return route.fulfill({json:{
      symbol:'NIFTY 25000 CE',timeframe:'15m',bars:[],markers:[],segments:[],
      trade_info:{entry_price:20.25,entry_date:'2026-12-24T04:01:00Z',exit_price:23.25,exit_date:'2026-12-24T04:31:00Z',target_price:null},
      history:{status:'DATA_UNAVAILABLE',source:'upstox_option',price_basis:'raw_option',note:'Contract expired; free expired option candles are unavailable. Recorded paper execution retained.',has_more:false,next_before:null}
    }});
    return route.fulfill({json:[]});
  });
  await page.goto('/fno-signals');
  await page.getByRole('button',{name:'View open option position chart for Fixture breakout'}).click();
  await expect(page.getByText('TRADE VIEW')).toBeVisible();
  await expect.poll(() => calls.filter(c=>c.path==='/api/fno/positions/FIXTURE_BREAKOUT/chart').length).toBeGreaterThan(0);
  await expect(page.locator('[data-testid="chart-ready"]')).toBeVisible();
  await expect.poll(()=>page.evaluate(()=> (window as any).__optionBadgeQA)).toEqual(expect.arrayContaining(['20.25','18.50','LONG · Open · recorded']));
  await page.keyboard.press('Escape');
  await expect(page.getByText('TRADE VIEW')).toHaveCount(0);
  await page.getByRole('button',{name:/View EXIT option event chart for FIXTURE_BREAKOUT/}).click();
  await expect(page.getByText('TRADE VIEW')).toBeVisible();
  await expect.poll(() => calls.filter(c=>c.path==='/api/fno/events/fixture-expired/chart').length).toBeGreaterThan(0);
  await page.getByRole('button',{name:'Recorded trade details',exact:true}).click();
  await expect(page.getByTestId('trade-recorded-details').getByText('Contract expired; free expired option candles are unavailable. Recorded paper execution retained.',{exact:false})).toBeVisible();
  await expect(page.getByText('No verified candles for this recorded trade.')).toBeVisible();
  await expect(page.getByRole('link',{name:'Open in TradingView'})).toHaveCount(0);
  expect(calls.filter(c=>c.path.startsWith('/api/bars/'))).toEqual([]);
  expect(calls.filter(c=>c.method!=='GET')).toEqual([]);
});


test('Historical rule replay lists completed NSE dates, explains storage failure, and shows no-trigger checks', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const requested: string[]=[];
  let paperCalls=0;
  await page.route(url=>url.pathname.startsWith('/api/'),async r=>{
    const u=new URL(r.request().url());
    if(u.pathname==='/api/fno/lab/strategies') return r.fulfill({json:{strategies:[{strategy_id:'FIXTURE_REPLAY',name:'Fixture opening rule',template:'OPENING_RANGE',enabled:true,revision:1,parameters:{opening_bars:2}}],templates:[],max_strategies:6}});
    if(u.pathname==='/api/fno/history/sessions') return r.fulfill({json:{status:'READY',reason:'Completed regular sessions',latest_completed_session:'2026-12-24',sessions:['2026-12-24','2026-12-23']}});
    if(u.pathname==='/api/fno/history'){
      expect(u.searchParams.get('strategy_id')).toBe('FIXTURE_REPLAY');
      const day=u.searchParams.get('day') || 'latest'; requested.push(day);
      if(day==='latest') return r.fulfill({status:503,json:{detail:'Strategy storage is busy (database connection pool timeout). Retry replay shortly; no historical provider request was made.'}});
      expect(day).toBe('2026-12-23');
      return r.fulfill({json:{status:'READY',reason:'Verified historical checks only',session_date:day,source:'upstox',verified_session_bars:25,expected_session_bars:25,required_warmup_bars:0,candles:[{timestamp:day+'T04:00:00Z',close:25000}],strategies:[{strategy_id:'FIXTURE_REPLAY',name:'Fixture opening rule',revision:1,parameters:{opening_bars:2},evaluation_status:'READY',evaluations:[{at:day+'T04:15:00Z',underlying_close:25000,direction:null,reason:'WAITING_FOR_COMPLETED_POST_OPENING_RANGE_BAR'},{at:day+'T05:00:00Z',underlying_close:25000,direction:null,reason:'NO_FRESH_OPENING_RANGE_BREAKOUT'}]}]}});
    }
    if(u.pathname==='/api/fno/run' || (u.pathname.startsWith('/api/fno/strategies/')&&r.request().method()!=='GET')) paperCalls++;
    if(u.pathname==='/api/stream') return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/strategy-lab?market=fno');
  await expect(page.getByRole('option',{name:'Latest completed (2026-12-24)'})).toHaveCount(1);
  expect(requested).toEqual([]);
  await page.getByRole('button',{name:'Replay latest session'}).click();
  await expect(page.getByRole('alert')).toContainText('database connection pool timeout');
  await page.getByLabel('Replay session',{exact:true}).selectOption('2026-12-23');
  await expect(page.getByRole('alert')).toHaveCount(0);
  await page.getByRole('button',{name:'Replay selected session'}).click();
  await expect(page.getByText('Replay ready',{exact:true})).toBeVisible();
  await expect(page.getByText('Verified completed candles: 25 / 25')).toBeVisible();
  await expect(page.getByText('2 historical checks · 0 technical triggers')).toBeVisible();
  await page.getByText('View all 2 completed-candle checks').click();
  await expect(page.getByText('no fresh opening range breakout',{exact:true})).toBeVisible();
  expect(requested).toEqual(['latest','2026-12-23']);
  expect(paperCalls).toBe(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
});
