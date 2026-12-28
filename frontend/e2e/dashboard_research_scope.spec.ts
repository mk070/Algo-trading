import {expect,test} from '@playwright/test';

test('historical operational universe and private broad research remain distinct on mobile',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.addInitScript(()=>sessionStorage.setItem('algo_trading_api_token','fixture-private-token'));
  const base={market:'IN',trigger:0,entry_zone_high:0,stop:0,target1:0,qty:0,score:0,reasons:[],news_coverage:{status:'WAIT'}};
  const candidates=Array.from({length:73},(_,i)=>({...base,id:i+1,symbol:'STOCK'+i,setup:i<60?'MONITORING':'PULLBACK',state:i<60?'NO_SETUP':'BLOCKED'}));
  const regime={market:'IN',status:'WEAK',index_symbol:'NIFTY',last_close:23810.85,sma50:24000,sma200:24017.32,allows_entries:false,detail:'Old regime observation'};
  const funnel=['ALL','TREND','SETUPS','FUNDAMENTALS','NEWS','RISK','PASS'].map(key=>({key,label:key==='ALL'?'Scanned':key,count:0,denominator:key==='ALL'?70:1}));
  let available=true; let requests=0;
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),r=>{
    const p=new URL(r.request().url()).pathname;
    if(p==='/api/scan/run')throw new Error('No scanner should be invoked');
    if(p==='/api/universe/local-research-summary'){
      requests++;
      expect(r.request().headers()['authorization']).toBe('Bearer fixture-private-token');
      if(!available)return r.fulfill({json:{status:'UNAVAILABLE',reason:'Private source not verified'}});
      return r.fulfill({json:{status:'AVAILABLE',scope:'LOCAL_PRIVATE_RESEARCH_ONLY',as_of:'2026-12-24',coverage_state:'PARTIAL',
          eligible:2467,attempted:2467,qualified:737,excluded:1715,unavailable:15,unattempted:0,trade_ready:false,hosted_sync_ready:false,
          deep:{status:'AVAILABLE',coverage_state:'DERIVED_RESEARCH_TERMINAL',verified_long_histories:533,research_members:737,
          incomplete_history:194,corporate_action_review:7,terminal_exclusions:3}}});
    }
    if(p==='/api/plan')return r.fulfill({json:{market:'IN',regime,session_date:'2026-11-06',latest_completed_session:'2026-12-24',
          scan_freshness:'HISTORICAL',signals:[],shadow_signals:[],candidate_opportunities:candidates,pre_breakout_watchlist:[],
          data_warnings:['Old weak market warning'],universe_size:70,passed_filters:0,funnel}});
    if(p==='/api/regime')return r.fulfill({json:regime});
    if(p==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    if(p==='/api/quotes')return r.fulfill({json:{}});
    return r.fulfill({json:p.includes('value-radar')?{ideas:[],summary:{}}:[]});
  });
  await page.goto('/');
  const card=page.getByRole('region',{name:'Private NSE research coverage'});
  await expect(card.getByText('2,467',{exact:true})).toHaveCount(2);
  await expect(card.getByText('737',{exact:true})).toBeVisible();
  await expect(card.getByText('1,715',{exact:true})).toBeVisible();
  await expect(card.getByText('15',{exact:true})).toBeVisible();
  await expect(card.getByText('533',{exact:true})).toBeVisible();
  await expect(card.getByText('source and ancestor remain PARTIAL',{exact:false})).toBeVisible();
  await expect(page.getByText('Planned operational universe',{exact:true}).locator('..')).toContainText('70');
  await expect(page.getByText('Recorded candidates (includes watchlists)',{exact:true}).locator('..')).toContainText('73');
  await expect(page.getByText('Passed operational filters',{exact:true}).locator('..')).toContainText('0');
  await expect(page.getByRole('region',{name:'Operational research funnel'}).getByText('Not evaluated',{exact:true})).toHaveCount(6);
  await expect(page.getByText('No current ranked trade plan.',{exact:false})).toBeVisible();
  const radar=page.getByRole('region',{name:'Candidate Opportunity Radar'});
  await expect(radar.getByRole('button',{name:'No setup (60)'})).toBeVisible();
  await expect(radar.getByRole('button',{name:'Blocked (13)'})).toBeVisible();
  await expect(radar.getByRole('button',{name:'Ready (0)'})).toHaveCount(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  expect(requests).toBeGreaterThan(0);
  available=false; await page.reload();
  await expect(card.getByText('Private source not verified')).toBeVisible();
  await expect(card.getByText('2,467',{exact:true})).toHaveCount(0);
});
