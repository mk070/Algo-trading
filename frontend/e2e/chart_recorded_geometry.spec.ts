import {expect,test} from '@playwright/test';
import {recordedPositionGeometry,recordedPositionPrimitive} from '../src/components/chartTradeOverlay';
const bars=['2026-12-28','2026-12-29','2026-12-30'].map(time=>({time,open:850,high:870,low:825,close:831,volume:100}));
const marks=[{date:'2026-12-29',type:'BUY',price:855.91,label:'Entry',color:'#34d399'},{date:'2026-12-29',type:'SELL',price:830.13,label:'Stop hit',color:'#fb7185'}];
const position={entry_date:'2026-12-29',entry_price:855.91,stop_price:830.96,target_price:null,exit_date:'2026-12-29',exit_price:830.13,status:'CLOSED',exit_reason:'STOP_HIT',side:'SELL'};
test('same-candle stop gap retains actual entry, saved stop and actual exit; no fake target or short inferred from closing SELL',()=>{
  const g=recordedPositionGeometry(bars,marks,position)!;expect(g).toMatchObject({direction:'LONG',entry:855.91,stop:830.96,target:null,exit:830.13,entryTime:'2026-12-29',endTime:'2026-12-29',closed:true,status:'STOP HIT'});
  const chart:any={paneSize:()=>({height:400}),timeScale:()=>({timeToIndex:()=>1})};const series:any={priceToCoordinate:(p:number)=>900-p};
  const primitive=recordedPositionPrimitive(chart,series,g);expect(primitive.priceAxisViews!().map(v=>v.text())).toEqual(['855.91','830.96','830.13']);
  expect(primitive.autoscaleInfo!(0 as any,2 as any)?.priceRange).toEqual({minValue:830.13,maxValue:855.91});
  expect(recordedPositionGeometry(bars.slice(0,1),marks,position)).toBeNull();
});
test('short zones are ordered around entry using explicit side, missing or invalid targets remain absent',()=>{
  const short={...position,direction:'SHORT',stop_price:880,target_price:810};const sm=marks.map(m=>({...m,type:m.type==='BUY'?'SELL':'BUY'}));
  expect(recordedPositionGeometry(bars,sm,short)).toMatchObject({direction:'SHORT',stop:880,target:810});
  expect(recordedPositionGeometry(bars,sm,{...short,target_price:900})).toMatchObject({target:null});
  expect(recordedPositionGeometry(bars,marks,{...position,exit_date:'2026-12-31'})).toBeNull();
});
test('open recorded position is bounded by persisted range not later retrospective bars, raw option entry remains long premium',()=>{
  const ts=1798515900,optionBars=[ts,ts+900,ts+1800].map(time=>({time,open:100,high:110,low:90,close:105,volume:100}));
  const date=new Date(ts*1000).toISOString();const optionMarkers=[{date,time:ts,type:'BUY',price:102,label:'Recorded simulated entry',color:'#34d399'}];
  const open={entry_date:date,entry_price:102,stop_price:90,target_price:null,status:'OPEN'};
  const seg=[{startTime:ts,endTime:ts+900,price:102,type:'ENTRY',color:'#34d399'}];
  expect(recordedPositionGeometry(optionBars,optionMarkers,open,seg)).toMatchObject({direction:'LONG',entryTime:ts,endTime:ts+900,stop:90,target:null,exit:null});
  expect(recordedPositionGeometry(optionBars,optionMarkers,open)).toMatchObject({endTime:ts});
});

test('recorded trade card shows a truthful same-candle shaded stop and all exact native price badges on mobile and desktop',async({page},info)=>{
  test.setTimeout(120000);await page.setViewportSize({width:390,height:844});
  await page.addInitScript(()=>{
    sessionStorage.setItem('algo_trading_api_token','fixture-owner');
    const qa={risk:0,reward:0,texts:[] as string[]};(window as any).__tradeCanvasQA=qa;
    const p=CanvasRenderingContext2D.prototype,fill=p.fillRect,text=p.fillText;
    p.fillRect=function(x,y,w,h){if(w>0&&h>0){if(this.fillStyle==='rgba(244, 63, 94, 0.23)')qa.risk++;if(this.fillStyle==='rgba(16, 185, 129, 0.23)')qa.reward++;}return fill.call(this,x,y,w,h);};
    p.fillText=function(t,x,y,maxWidth?){qa.texts.push(t);if(qa.texts.length>3000)qa.texts.splice(0,1500);return maxWidth===undefined?text.call(this,t,x,y):text.call(this,t,x,y,maxWidth);};
  });
  let writes=0,generic=0;
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  const record={...position,id:91,source:'paper',strategy_id:'S05',symbol:'HDFCBANK',qty:4,signal_date:'2026-12-28',exec_date:position.exit_date,fill_price:position.exit_price,net_pnl:-105,gross_pnl:-103.12,reason_text:'Fixture stop hit',trade_key:'fixture-stop',data_through_date:'2026-12-30'};
  await page.route(url=>url.pathname.startsWith('/api/'),r=>{
    const p=new URL(r.request().url()).pathname;if(r.request().method()!=='GET'){writes++;return r.abort();}
    if(p==='/api/lab/trades/paper')return r.fulfill({json:{total:1,items:[record]}});
    if(p==='/api/lab/trades/backtest')return r.fulfill({json:{total:0,items:[]}});
    if(p==='/api/lab/trade/paper/91/chart')return r.fulfill({json:{symbol:'HDFCBANK',timeframe:'1D',bars,markers:marks,segments:[{startDate:position.entry_date,endDate:position.exit_date,price:position.stop_price,type:'STOP',color:'#f43f5e'}],trade_info:record,history:{source:'persisted_research',price_basis:'raw_research',has_more:false,status:'READY'}}});
    if(p.startsWith('/api/bars/')){generic++;return r.abort();}if(p.endsWith('/plan'))return r.fulfill({status:503,json:{detail:'No plan'}});if(p.endsWith('/quotes'))return r.fulfill({json:{}});
    if(p.endsWith('/stream'))return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"status","status":"MARKET_CLOSED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/strategy-lab');await page.getByRole('button',{name:/Trade Cards/i}).click();await page.getByRole('main').getByText('HDFCBANK',{exact:true}).click();const modal=page.getByRole('dialog');
  await expect(modal.getByTestId('chart-ready')).toBeVisible();
  await expect.poll(()=>page.evaluate(()=> (window as any).__tradeCanvasQA.risk)).toBeGreaterThan(0);
  const canvas=await page.evaluate(()=> (window as any).__tradeCanvasQA);expect(canvas.reward).toBe(0);expect(canvas.texts).toEqual(expect.arrayContaining(['855.91','830.96','830.13','LONG · STOP HIT']));
  await modal.screenshot({path:info.outputPath('recorded-stop-portrait.png')});
  await page.setViewportSize({width:1280,height:720});await expect.poll(async()=> (await modal.boundingBox())?.width).toBe(1280);await modal.screenshot({path:info.outputPath('recorded-stop-desktop.png')});
  expect(await page.evaluate(()=>Object.keys(localStorage).filter(k=>k.startsWith('algo_chart_drawings_v1:')))).toEqual([]);
  expect(writes).toBe(0);expect(generic).toBe(0);
});
