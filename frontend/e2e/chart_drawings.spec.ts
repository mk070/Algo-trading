import {expect,test} from '@playwright/test';
import {createDrawing,drawingReducer,emptyHistory,validateDrawings,validTime,scopeKey,sameDrawings,parseDrawingExport} from '../src/components/chartDrawingModel';
import {drawingShape} from '../src/components/chartDrawingPrimitive';
import {drawingScope} from '../src/components/chartDrawingScope';
import {planningTimes,planningWhitespace} from '../src/components/chartFutureTimeline';
import {editedDrawingProperties,propertiesDraft,propertyFields,parsePropertyTime,propertyTimeText,DRAWING_COLORS} from '../src/components/chartDrawingProperties';
const source={source:'upstox',price_basis:'provider_reported_ohlc',status:'READY'};
const point={time:'2026-12-24',price:100};
test('drawing identities separate source/basis, exchange, timeframe and exact option contract',()=>{
  const bse=drawingScope('SENSEX','IN','1D',source,false)!;
  expect(bse.cloud?.instrument).toBe('IN:BSE:SENSEX');
  expect(scopeKey(bse.local)).toBe(scopeKey(drawingScope('^BSESN','IN','1D',source,false)!.local));
  expect(drawingScope('NSE:SENSEX','IN','1D',source,false)?.cloud).toBeNull();
  expect(drawingScope('UNKNOWN','IN','1D',source,false)?.cloud).toBeNull();
  expect(scopeKey(drawingScope('TCS.NS','IN','1D',source,false)!.local)).not.toBe(scopeKey(drawingScope('TCS.BO','IN','1D',source,false)!.local));
  expect(scopeKey(bse.local)).not.toBe(scopeKey(drawingScope('SENSEX','IN','15m',source,false)!.local));
  expect(scopeKey(bse.local)).not.toBe(scopeKey(drawingScope('SENSEX','IN','1D',{...source,source:'angelone'},false)!.local));
  const option={source:'upstox_option',price_basis:'raw_option',status:'READY'};
  expect(drawingScope('NIFTY 12345 CE','IN','15m',option,true)?.cloud).toBeNull();
  expect(drawingScope('NIFTY 12345 CE','IN','15m',option,true,'NSE_FO|12345')?.cloud?.instrument).toBe('IN:NSE_FO|12345');
  expect(drawingScope('SENSEX','IN','1D',null,false)).toBeNull();
});
test('model rejects invalid data, lock protects edits/deletes, undo and redo return exact anchors',()=>{
  expect(validTime('2026-02-30')).toBe(false);expect(validTime(1e15)).toBe(false);
  const d=createDrawing('hline',[point]);expect(validateDrawings([d])).not.toBeNull();
  expect(validateDrawings([d,d])).toBeNull();expect(validateDrawings([{...d,anchors:[{...point,price:NaN}]}])).toBeNull();
  let h=drawingReducer(emptyHistory(),{type:'add',drawing:d});
  h=drawingReducer(h,{type:'update',drawing:{...d,locked:true}});
  const locked=h.present[0];
  expect(drawingReducer(h,{type:'delete',id:d.id})).toBe(h);
  expect(drawingReducer(h,{type:'update',drawing:{...locked,anchors:[{...point,price:1}]}})).toBe(h);
  h=drawingReducer(h,{type:'update',drawing:{...locked,hidden:true}});
  expect(h.present[0].hidden).toBe(true);
  h=drawingReducer(h,{type:'undo'});expect(h.present[0].hidden).toBe(false);
  h=drawingReducer(h,{type:'redo'});expect(h.present[0].hidden).toBe(true);
});
test('canonical drawing JSON round-trips sorted server fields and rejects wrong scope, time and unsafe text',()=>{
  const d=createDrawing('hline',[point]),scope={instrument:'IN:NSE:RELIANCE',basis:'provider_reported_ohlc@upstox',scope:'1D'};
  const sorted={anchors:[{price:100,time:'2026-12-24'}],hidden:false,id:d.id,locked:false,style:{color:d.style.color,dash:d.style.dash,width:d.style.width},text:null,type:d.type};
  expect(sameDrawings([d],[sorted])).toBe(true);
  expect(parseDrawingExport({schema_version:1,scope,drawings:[sorted]},scope)).toEqual([d]);
  expect(parseDrawingExport({schema_version:1,scope:{...scope,instrument:'IN:BSE:RELIANCE'},drawings:[d]},scope)).toBeNull();
  expect(parseDrawingExport({schema_version:1,scope,drawings:[{...d,anchors:[{time:1766550000,price:100}]}]},scope)).toBeNull();
  expect(validateDrawings([{...d,raw_candles:[1,2]}])).toBeNull();
  expect(validateDrawings([{...d,type:'text',text:'unsafe\u0007'}])).toBeNull();
});
test('native shape projections use current chart coordinates, ray extends in direction, hidden and missing anchors disappear',()=>{
  const d=createDrawing('ray',[point,{time:'2026-12-28',price:120}]);
  const m={x:(t:string|number)=>t===point.time?20:40,y:(p:number)=>200-p,width:100,height:200};
  expect(drawingShape(d,m)?.lines[0]).toEqual({a:{x:20,y:100},b:{x:100,y:20}});
  expect(drawingShape({...d,hidden:true},m)).toBeNull();
  expect(drawingShape(d,{...m,x:()=>null})).toBeNull();
  const fib=drawingShape({...d,type:'fib'},m)!;expect(fib.lines.length).toBe(9);expect(fib.labels?.[0].text).toBe('0.0% 100.00');
});
import {visualPositionRatio,validVisualPosition} from '../src/components/chartDrawingModel';

test('long and short visual position validate price order and actual time span; render separate risk and reward regions',()=>{
  const anchors=[{time:'2026-12-21',price:100},{time:'2026-12-21',price:90},{time:'2026-12-24',price:120}];
  const long=createDrawing('long_position',anchors);
  expect(validVisualPosition(long.type,anchors)).toBe(true);expect(visualPositionRatio(long)).toBe(2);
  expect(validateDrawings([{...long,anchors:[anchors[0],anchors[2],anchors[1]]}])).toBeNull();
  expect(validateDrawings([{...long,anchors:[anchors[0],anchors[1],{...anchors[2],time:anchors[0].time}]}])).toBeNull();
  const short=createDrawing('short_position',[anchors[0],{...anchors[1],price:110},{...anchors[2],price:80}]);
  expect(visualPositionRatio(short)).toBe(2);
  const m={x:(t:string|number)=>t===anchors[0].time?20:80,y:(p:number)=>200-p,width:100,height:200};
  expect(drawingShape(long,m)?.zones).toEqual([{x:20,y:100,w:60,h:10,color:'#f43f5e'},{x:20,y:80,w:60,h:20,color:'#10b981'}]);
  expect(drawingShape(short,m)?.zones).toEqual([{x:20,y:90,w:60,h:10,color:'#f43f5e'},{x:20,y:100,w:60,h:20,color:'#10b981'}]);
});

import type { Page } from '@playwright/test';
const cloudScope={instrument:'IN:NSE:RELIANCE',basis:'provider_reported_ohlc@upstox',scope:'1D'};
const localKey=scopeKey(cloudScope);
const fixtureBars=Array.from({length:24},(_,i)=>({time:'2026-12-'+String(i+1).padStart(2,'0'),open:100+i,high:104+i,low:98+i,close:102+i,volume:1000,rsi14:40+i%20}));
const drawingTools=['Horizontal line','Vertical line','Trend line','Rectangle','Long position','Short position','Fibonacci'];
function cloudFixture(){return {reads:0,writes:0,otherWrites:0,document:{schema_version:1,scope:cloudScope,revision:0,drawings:[] as any[]}};}
async function openChart(page:Page,cloud=cloudFixture()){
  await page.addInitScript(()=>sessionStorage.setItem('algo_trading_api_token','fixture-owner'));
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),async r=>{
    const url=new URL(r.request().url()),path=url.pathname;
    if(path==='/api/market/chart-drawings'){
      expect(r.request().headers().authorization).toBe('Bearer fixture-owner');
      expect(url.searchParams.get('instrument')).toBe(cloudScope.instrument);
      if(r.request().method()==='PUT'){
        cloud.writes++;const body=r.request().postDataJSON();
        if(body.base_revision!==cloud.document.revision)return r.fulfill({status:409,json:{detail:{message:'Drawing revision conflict',current_revision:cloud.document.revision}}});
        cloud.document={...cloud.document,revision:cloud.document.revision+1,drawings:body.drawings};return r.fulfill({json:cloud.document});
      }
      cloud.reads++;return r.fulfill({json:cloud.document});
    }
    if(r.request().method()!=='GET')cloud.otherWrites++;
    if(path.startsWith('/api/bars/'))return r.fulfill({json:{symbol:path.split('/').pop(),market:'IN',timeframe:'1d',provider:'upstox',feed_status:'DELAYED',market_open:false,bars:fixtureBars,history:{...source,has_more:false}}});
    if(path.endsWith('/plan'))return r.fulfill({status:503,json:{detail:'No saved plan'}});
    if(path.endsWith('/quotes'))return r.fulfill({json:{}});
    if(path.endsWith('/quote-stream')||path.endsWith('/chart-stream')||path.endsWith('/stream'))return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"status","status":"MARKET_CLOSED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/');await page.getByTestId('market-pulse-RELIANCE').click();const modal=page.getByRole('dialog');
  await expect(modal.getByTestId('chart-ready')).toBeVisible();
  return {modal,tools:modal.getByTestId('chart-drawing-workspace'),cloud};
}
const stored=(page:Page)=>page.evaluate(key=>JSON.parse(localStorage.getItem(key)??'[]'),localKey);
async function plotBox(page:Page){
  const canvases=page.getByRole('dialog').getByTestId('chart-ready').locator('canvas').filter({visible:true});
  const b=await canvases.evaluateAll(cs=>cs.map(c=>{const r=c.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height};}).sort((a,b)=>b.width*b.height-a.width*a.height)[0]);
  if(!b)throw Error('Plot canvas missing');
  return b;
}
async function plotPoint(page:Page,x:number,y:number){
  const b=await plotBox(page);
  return {x:b.x+b.width*x,y:b.y+b.height*y};
}
async function drag(page:Page,a:{x:number;y:number},b:{x:number;y:number},beforeRelease?:()=>Promise<void>){
  await page.mouse.move(a.x,a.y);await page.mouse.down();await page.mouse.move(b.x,b.y,{steps:8});
  if(beforeRelease)await beforeRelease();
  await page.mouse.up();
}
async function candleColumns(page:Page){
  return page.getByRole('dialog').getByTestId('chart-ready').locator('canvas').filter({visible:true}).evaluateAll(cs=>{
    const plots=cs.filter(c=>{const r=c.getBoundingClientRect();return r.width>150&&r.height>100;}) as HTMLCanvasElement[];
    let highest:number[]=[];
    for(const canvas of plots){
      const ctx=canvas.getContext('2d');if(!ctx)continue;
      const {width:w,height:h}=canvas,pixels=ctx.getImageData(0,0,w,h).data;
      const columns=[];
      for(let x=0;x<w;x++){
        let count=0;for(let y=0;y<h;y++){const i=(y*w+x)*4;if(pixels[i]===16&&pixels[i+1]===185&&pixels[i+2]===129&&pixels[i+3]===255)count++;}
        if(count>3)columns.push(x);
      }
      if(columns.length>highest.length)highest=columns;
    }
    return highest;
  });
}
async function handleAt(page:Page,near:{x:number;y:number}){
  // Selected handles are actually drawn into the native canvas. Find the
  // bright ring around the nearest expected placement, not a mock DOM handle.
  return page.getByRole('dialog').getByTestId('chart-ready').locator('canvas').filter({visible:true}).evaluateAll((canvases,near)=>{
    let best:{x:number;y:number}|null=null,bestScore=Infinity;
    for(const el of canvases){
      const c=el as HTMLCanvasElement,r=c.getBoundingClientRect();
      if(r.width<100||r.height<100||near.x<r.left||near.x>r.right||near.y<r.top||near.y>r.bottom)continue;
      const ctx=c.getContext('2d');if(!ctx)continue;
      const sx=c.width/r.width,sy=c.height/r.height,x0=Math.max(0,Math.round((near.x-r.left-55)*sx)),y0=Math.max(0,Math.round((near.y-r.top-32)*sy)),w=Math.min(c.width-x0,Math.round(110*sx)),h=Math.min(c.height-y0,Math.round(64*sy));
      if(w<=0||h<=0)continue;
      const data=ctx.getImageData(x0,y0,w,h).data;
      // Real anti-aliased handle ring: dark center and bright arc in most
      // angular sectors, tolerant of subpixel centers and native text DPR.
      const at=(x:number,y:number)=>{const i=(y*w+x)*4;return [data[i],data[i+1],data[i+2],data[i+3]];};
      const bright=(v:number[])=>v[0]>145&&v[1]>160&&v[2]>175&&v[3]>180;
      for(let y=Math.ceil(8*sy);y<h-Math.ceil(8*sy);y++)for(let x=Math.ceil(8*sx);x<w-Math.ceil(8*sx);x++){
        const center=at(x,y);if(center[0]>70||center[1]>90||center[2]>120||center[3]<180)continue;
        let arcs=0;
        for(let k=0;k<8;k++){const a=k*Math.PI/4;if([5,6,7].some(rad=>bright(at(x+Math.round(Math.cos(a)*rad*sx),y+Math.round(Math.sin(a)*rad*sy)))))arcs++;}
        if(arcs<6)continue;
        const pub={x:r.left+(x0+x)/sx,y:r.top+(y0+y)/sy};
        const score=Math.hypot(pub.x-near.x,pub.y-near.y);
        if(score<bestScore){best=pub;bestScore=score;}
      }
    }
    if(!best)throw Error('Visible selected anchor ring not found near placement');return best;
  },near);
}
test('seven existing direct tools: arm without dropping, captured placement, each tool draws/deletes locally',async({page})=>{
  test.setTimeout(90000);
  await page.setViewportSize({width:1280,height:900});
  const {tools,cloud}=await openChart(page);
  const bar=tools.getByRole('toolbar',{name:'Drawing tools'});
  for(const tool of drawingTools)await expect(bar.getByRole('button',{name:tool,exact:true})).toBeVisible();
  await expect(bar.getByRole('button',{name:'Cursor / select and pan'})).toBeVisible();
  await expect(tools.getByRole('combobox')).toHaveCount(0);
  await expect(tools.getByRole('button',{name:/Import|Export|Save cloud|Load cloud|Objects|Edit drawing/})).toHaveCount(0);
  for(const [i,name] of drawingTools.entries()){
    await bar.getByRole('button',{name,exact:true}).click();
    await expect(bar.getByRole('button',{name,exact:true})).toHaveAttribute('aria-pressed','true');
    expect(await stored(page)).toEqual([]);
    const a=await plotPoint(page,.30,.42),b=await plotPoint(page,.68,name==='Short position'?.64:.24);
    if(i===0||i===1)await page.mouse.click(a.x,a.y);
    else await drag(page,a,b,async()=>expect(await stored(page)).toEqual([]));
    await expect.poll(async()=> (await stored(page)).length).toBe(1);
    const d=(await stored(page))[0];
    expect(d.type).toBe(['hline','vline','trendline','rect','long_position','short_position','fib'][i]);
    expect(d.anchors).toHaveLength(i<2?1:i===4||i===5?3:2);
    expect(d.anchors.every((a:any)=>fixtureBars.some(b=>b.time===a.time))).toBeTruthy();
    if(i===4||i===5){expect(validVisualPosition(d.type,d.anchors)).toBeTruthy();await expect(tools.getByTestId('drawing-risk-reward')).toContainText('Visual planning only');}
    if(i===3||i===4||i===5){
      const corner=await handleAt(page,b);
      await drag(page,corner,{x:corner.x+15,y:corner.y+(i===5?20:-20)});
      await expect.poll(async()=> (await stored(page))[0].anchors.at(-1)?.price).not.toBe(d.anchors.at(-1)?.price);
      const adjusted=(await stored(page))[0];expect(adjusted.anchors[0]).toEqual(d.anchors[0]);expect(validVisualPosition(adjusted.type,adjusted.anchors)).toBeTruthy();
    }
    if(i===0){
      await page.keyboard.press('Delete');await expect.poll(()=>stored(page)).toEqual([]);
      await page.keyboard.press('Control+z');await expect.poll(()=>stored(page)).toEqual([d]);
      await page.keyboard.press('Control+y');await expect.poll(()=>stored(page)).toEqual([]);
    }else{await tools.getByRole('button',{name:'Delete drawing'}).click();await expect.poll(()=>stored(page)).toEqual([]);}
  }
  await bar.getByRole('button',{name:'Trend line'}).click();
  await page.keyboard.press('Escape');
  await expect(bar.getByRole('button',{name:'Cursor / select and pan'})).toHaveAttribute('aria-pressed','true');
  expect(await stored(page)).toEqual([]);expect(cloud.reads).toBe(0);expect(cloud.writes).toBe(0);expect(cloud.otherWrites).toBe(0);
});
test('trendline time/price anchors remain stable; pointer drag moves handle/body, drawing blocks pan and cursor restores it',async({page})=>{
  test.setTimeout(90000);await page.setViewportSize({width:1280,height:900});
  const {tools,modal}=await openChart(page);
  const a=await plotPoint(page,.32,.32),b=await plotPoint(page,.65,.32);
  const columns=await candleColumns(page);expect(columns.length).toBeGreaterThan(20);
  await tools.getByRole('button',{name:'Trend line'}).click();
  // Drawing via the actual browser pointer gesture. No stored mark or changed
  // underlying candle x-position before release.
  await drag(page,a,b,async()=>{
    expect(await stored(page)).toEqual([]);
    const during=await candleColumns(page);expect(during).toEqual(columns);
  });
  await expect.poll(async()=> (await stored(page)).length).toBe(1);
  const original=(await stored(page))[0];
  const handle=await handleAt(page,b);await drag(page,handle,{x:handle.x+20,y:handle.y+52});
  await expect.poll(async()=> (await stored(page))[0].anchors[1].price).not.toBe(original.anchors[1].price);
  const resized=(await stored(page))[0];expect(resized.anchors[0]).toEqual(original.anchors[0]);
  // Undo once reverses exactly one whole gesture, not each intermediate frame.
  await page.keyboard.press('Control+z');await expect.poll(()=>stored(page)).toEqual([original]);
  await page.keyboard.press('Control+Shift+z');await expect.poll(()=>stored(page)).toEqual([resized]);
  await page.keyboard.press('Control+z');await expect.poll(()=>stored(page)).toEqual([original]);
  const mid={x:(a.x+b.x)/2,y:a.y};await drag(page,mid,{x:mid.x+28,y:mid.y+45});
  const moved=(await stored(page))[0];expect(moved.anchors[0]).not.toEqual(original.anchors[0]);expect(moved.anchors[1]).not.toEqual(original.anchors[1]);
  expect(moved.anchors[0].price).toBeLessThan(original.anchors[0].price);expect(moved.anchors[1].price).toBeLessThan(original.anchors[1].price);
  await tools.getByRole('button',{name:'Cursor / select and pan'}).click();
  const blank=await plotPoint(page,.76,.76),beforePan=await candleColumns(page);
  await drag(page,blank,{x:blank.x-80,y:blank.y});
  await expect.poll(()=>candleColumns(page)).not.toEqual(beforePan);
  expect(await stored(page)).toEqual([moved]);
  await page.mouse.move(blank.x,blank.y);await page.mouse.wheel(0,-180);await page.waitForTimeout(250);
  expect(await stored(page)).toEqual([moved]);
  await page.setViewportSize({width:1050,height:840});await expect(modal.getByTestId('chart-ready')).toBeVisible();
  expect(await stored(page)).toEqual([moved]);
  await page.reload();await page.getByTestId('market-pulse-RELIANCE').click();
  await expect(page.getByTestId('chart-drawing-workspace').getByRole('toolbar',{name:'Drawing tools'})).toBeVisible();expect(await stored(page)).toEqual([moved]);
});
test('touch drag on mobile fullscreen, two-context explicit cloud sync, no redundant writes or silent conflict overwrite',async({browser},info)=>{
  test.setTimeout(90000);
  const cloud=cloudFixture();
  const desktop=await browser.newContext({viewport:{width:1280,height:900}}),mobile=await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true});
  try{
    const a=await desktop.newPage(),b=await mobile.newPage();
    const {tools:ta}=await openChart(a,cloud);await ta.getByRole('button',{name:'Rectangle'}).click();
    const future=await futurePoints(a);await drag(a,future.from,future.to);await expect.poll(async()=> (await stored(a)).length).toBe(1);
    expect((await stored(a))[0].anchors.every((x:any)=>x.time>fixtureBars.at(-1)!.time)).toBeTruthy();
    const original=(await stored(a))[0];expect(cloud.writes).toBe(0);
    await ta.getByRole('button',{name:'Cloud Sync'}).click();await ta.getByRole('button',{name:'Upload this device'}).click();
    await expect(ta.getByRole('status')).toContainText('Cloud copy uploaded');expect(cloud.writes).toBe(1);
    const {modal,tools:tb}=await openChart(b,cloud);
    await expect(tb.getByRole('button',{name:'Trend line'})).toBeVisible();expect(await stored(b)).toEqual([]);
    await tb.getByRole('button',{name:'Cloud Sync'}).click();await tb.getByRole('button',{name:'Download to this device'}).click();
    await expect.poll(()=>stored(b)).toEqual([original]);expect(cloud.writes).toBe(1);
    // Drawing tools remain directly visible in fullscreen without Tools & data.
    await b.evaluate(()=>{HTMLElement.prototype.requestFullscreen=function(){return Promise.reject(new Error('native fullscreen denied'));};});
    await modal.getByRole('button',{name:'Maximize chart'}).click();await expect(tb.getByRole('button',{name:'Trend line'})).toBeVisible();
    await tb.getByRole('button',{name:'Trend line'}).click();const p=await plotPoint(b,.3,.65),q=await plotPoint(b,.66,.45);
    // Real touch events through Chromium debugging input, not synthetic DOM
    // pointer dispatch or a desktop mouse pretending to be mobile.
    const cdp=await mobile.newCDPSession(b);
    await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:p.x,y:p.y}]});
    for(let i=1;i<=6;i++)await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:p.x+(q.x-p.x)*i/6,y:p.y+(q.y-p.y)*i/6}]});
    expect((await stored(b)).length).toBe(1);
    await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    await expect.poll(async()=> (await stored(b)).length).toBe(2);expect((await stored(b))[1].type).toBe('trendline');
    const before=(await stored(b))[1],h=await handleAt(b,q);
    await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:h.x,y:h.y}]});
    await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:h.x,y:h.y-25}]});
    await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    await expect.poll(async()=> (await stored(b))[1].anchors[1].price).not.toBe(before.anchors[1].price);
    expect((await stored(b))[1].anchors[0]).toEqual(before.anchors[0]);
    await tb.getByRole('button',{name:'Cloud Sync'}).click();await tb.getByRole('button',{name:'Upload this device'}).click();
    await expect(tb.getByRole('status')).toContainText('Cloud copy uploaded');expect(cloud.writes).toBe(2);
    await tb.getByRole('button',{name:'Cloud Sync'}).click();await tb.getByRole('button',{name:'Upload this device'}).click();
    await expect(tb.getByRole('status')).toContainText('Already in sync');expect(cloud.writes).toBe(2);
    await b.screenshot({path:info.outputPath('drawing-mobile-future-fixture.png')});
    // Desktop's stale copy differs; declining explicit overwrite preserves both.
    a.once('dialog',d=>d.dismiss());await ta.getByRole('button',{name:'Cloud Sync'}).click();await ta.getByRole('button',{name:'Upload this device'}).click();
    await expect(ta.getByRole('status')).toContainText('Cloud copy preserved');expect(await stored(a)).toEqual([original]);expect(cloud.document.drawings).toHaveLength(2);expect(cloud.writes).toBe(2);
    expect(cloud.otherWrites).toBe(0);
  }finally{await desktop.close();await mobile.close();}
});
test('saved legacy types stay intact even though their creation controls are hidden',async({page})=>{
  const legacy=createDrawing('ray',[pointLiteral(),{time:'2026-12-22',price:105}]);
  function pointLiteral(){return {time:'2026-12-12',price:100};}
  await page.addInitScript(({key,record})=>localStorage.setItem(key,JSON.stringify([record])),{key:localKey,record:legacy});
  const {tools}=await openChart(page);
  await expect(tools.getByRole('button',{name:'Ray',exact:true})).toHaveCount(0);
  expect(await stored(page)).toEqual([legacy]);
});

test('planning timeline is bounded, calendar-aligned, and strictly time-only',()=>{
  expect(planningTimes('2026-12-24','IN','1D',4)).toEqual(['2026-12-28','2026-12-29','2026-12-30','2026-12-31']);
  expect(planningTimes('2027-01-25','IN','1D',3)).toEqual(['2027-01-27','2027-01-28','2027-01-29']);
  expect(planningTimes('2026-12-21','IN','1W',2)).toEqual(['2026-12-28','2027-01-04']);
  expect(planningTimes('2027-12-31','IN','1D')).toEqual([]);
  expect(planningTimes('2028-01-03','IN','1D')).toEqual([]);
  const t=Date.parse('2026-12-24T09:59:00Z')/1000;
  const future=planningTimes(t,'IN','1m',2);
  expect(future).toEqual([Date.parse('2026-12-28T03:45:00Z')/1000,Date.parse('2026-12-28T03:46:00Z')/1000]);
  expect(planningWhitespace(future).every(row=>Object.keys(row).join(',')==='time')).toBeTruthy();
  expect(planningTimes(Date.parse('2027-03-12T20:59:00Z')/1000,'US','1m',1)).toEqual([Date.parse('2027-03-15T13:30:00Z')/1000]);
});

async function futurePoints(page:Page){
  const box=await plotBox(page),cols=await candleColumns(page);
  expect(cols.length).toBeGreaterThan(10);
  const last=box.x+Math.max(...cols),space=box.x+box.width-last;
  expect(space).toBeGreaterThan(55);
  return {box,last,from:{x:last+space*.28,y:box.y+box.height*.46},to:{x:last+space*.8,y:box.y+box.height*.25}};
}
test('the post-candle blank grid supports all seven drawings without future OHLC or shifts to saved anchors',async({page})=>{
  test.setTimeout(120000);await page.setViewportSize({width:1280,height:900});
  const {tools,cloud,modal}=await openChart(page);
  const history=await candleColumns(page),lastTime=fixtureBars.at(-1)!.time;
  const {from,to,last,box}=await futurePoints(page);
  await page.mouse.move(to.x,to.y);
  await expect(modal.getByTestId('chart-planning-cursor')).toBeVisible();
  await expect(modal.getByTestId('chart-active-candle')).toHaveCount(0);
  for(const [i,name] of drawingTools.entries()){
    await tools.getByRole('button',{name,exact:true}).click();
    if(i<2)await page.mouse.click(from.x,from.y);
    else await drag(page,from,{...to,y:name==='Short position'?box.y+box.height*.67:to.y});
    await expect.poll(async()=>(await stored(page)).length).toBe(1);
    const d=(await stored(page))[0];
    expect(d.anchors.every((a:any)=>typeof a.time==='string'&&a.time>lastTime)).toBeTruthy();
    expect(d.anchors.every((a:any)=>planningTimes(lastTime,'IN','1D').includes(a.time))).toBeTruthy();
    expect(validVisualPosition(d.type,d.anchors)).toBeTruthy();
    // Exact provider fixture length and original OHLC remain intact, and
    // user drawing overlays must never produce a new provider candle.
    expect(await page.evaluate(()=> (window as any).__chartDebug.bars.length)).toBe(fixtureBars.length);
    if(i===2){
      const h=await handleAt(page,to);await drag(page,h,{x:h.x-10,y:h.y-22});
      await expect.poll(async()=>(await stored(page))[0].anchors[1].price).not.toBe(d.anchors[1].price);
      const after=(await stored(page))[0];expect(after.anchors[0]).toEqual(d.anchors[0]);expect(after.anchors[1].time>lastTime).toBeTruthy();
    }
    if(i!==6){await tools.getByRole('button',{name:'Delete drawing'}).click();await expect.poll(()=>stored(page)).toEqual([]);}
  }
  const saved=(await stored(page))[0];
  expect(cloud.writes).toBe(0);
  await tools.getByRole('button',{name:'Cursor / select and pan'}).click();
  await page.mouse.move(from.x,from.y);await page.mouse.wheel(0,-150);
  await expect.poll(()=>stored(page)).toEqual([saved]);
  await page.setViewportSize({width:1100,height:840});await expect(modal.getByTestId('chart-ready')).toBeVisible();expect(await stored(page)).toEqual([saved]);
  await page.reload();await page.getByTestId('market-pulse-RELIANCE').click();await expect(page.getByTestId('chart-drawing-workspace').getByRole('toolbar',{name:'Drawing tools'})).toBeVisible();
  expect(await stored(page)).toEqual([saved]);expect(cloud.writes).toBe(0);expect(cloud.otherWrites).toBe(0);
});

test('an armed tool leaves wheel zoom and chart axes native, without browser zoom or accidental drawings',async({page})=>{
  test.setTimeout(90000);await page.setViewportSize({width:1280,height:900});
  const {tools,modal}=await openChart(page);
  await page.evaluate(()=>{HTMLElement.prototype.requestFullscreen=function(){return Promise.reject(new Error('native fullscreen denied'));};});
  await modal.getByRole('button',{name:'Maximize chart'}).click();
  await tools.getByRole('button',{name:'Trend line'}).click();
  const before=await candleColumns(page),p=await plotPoint(page,.55,.4);
  const viewport=await page.evaluate(()=>({dpr:devicePixelRatio,width:innerWidth,scale:visualViewport?.scale}));
  await page.mouse.move(p.x,p.y);await page.keyboard.down('Control');await page.mouse.wheel(0,-200);await page.keyboard.up('Control');
  await expect.poll(()=>candleColumns(page)).not.toEqual(before);
  expect(await page.evaluate(()=>({dpr:devicePixelRatio,width:innerWidth,scale:visualViewport?.scale}))).toEqual(viewport);
  expect(await stored(page)).toEqual([]);await expect(tools.getByRole('button',{name:'Trend line'})).toHaveAttribute('aria-pressed','true');
  const box=await plotBox(page);
  // The vertical price axis is outside the captured plot; its drag must not
  // create a drawing, cancel the tool, or zoom the browser. Canvas rows shift.
  const axes=await modal.getByTestId('chart-ready').locator('canvas').filter({visible:true}).evaluateAll(cs=>cs.map(c=>{const r=c.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height};}));
  const priceAxis=axes.find(r=>r.x>=box.x+box.width-2&&r.w>15&&r.w<150&&r.h>box.height*.8);
  expect(priceAxis).toBeTruthy();
  await drag(page,{x:priceAxis!.x+priceAxis!.w/2,y:priceAxis!.y+priceAxis!.h*.45},{x:priceAxis!.x+priceAxis!.w/2,y:priceAxis!.y+priceAxis!.h*.63});
  expect(await stored(page)).toEqual([]);await expect(tools.getByRole('button',{name:'Trend line'})).toHaveAttribute('aria-pressed','true');
  // The time axis is the lowest wide, short native canvas strip.
  const timeAxis=axes.filter(r=>r.w>box.width*.8&&r.h>=10&&r.h<=40&&r.y+r.h<=900).sort((a,b)=>b.y-a.y)[0];
  expect(timeAxis).toBeTruthy();const beforeAxis=await candleColumns(page);
  await drag(page,{x:timeAxis.x+timeAxis.w*.5,y:timeAxis.y+timeAxis.h*.5},{x:timeAxis.x+timeAxis.w*.6,y:timeAxis.y+timeAxis.h*.5});
  await expect.poll(()=>candleColumns(page)).not.toEqual(beforeAxis);
  expect(await stored(page)).toEqual([]);
  expect(await page.evaluate(()=>({dpr:devicePixelRatio,width:innerWidth,scale:visualViewport?.scale}))).toEqual(viewport);
  await drag(page,await plotPoint(page,.35,.35),await plotPoint(page,.6,.45));await expect.poll(async()=>(await stored(page)).length).toBe(1);
});


test('mobile two-finger pinch while a drawing is armed scales chart without browser zoom or a stray drawing',async({browser})=>{
  test.setTimeout(90000);
  const mobile=await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true});
  try{
    const page=await mobile.newPage(),{tools,modal}=await openChart(page);
    await page.evaluate(()=>{HTMLElement.prototype.requestFullscreen=function(){return Promise.reject(new Error('native fullscreen denied'));};});
    await modal.getByRole('button',{name:'Maximize chart'}).click();
    await tools.getByRole('button',{name:'Trend line'}).click();
    const box=await plotBox(page),before=await candleColumns(page),viewport=await page.evaluate(()=>({dpr:devicePixelRatio,width:innerWidth,scale:visualViewport?.scale}));
    const cdp=await mobile.newCDPSession(page),center=box.x+box.width*.5,y=box.y+box.height*.45;
    const points=(dx:number)=>[{x:center-dx,y,id:1},{x:center+dx,y,id:2}];
    await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:points(26)});
    for(let i=1;i<=6;i++)await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:points(26+i*7)});
    await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    await expect.poll(()=>candleColumns(page)).not.toEqual(before);
    expect(await stored(page)).toEqual([]);
    expect(await page.evaluate(()=>({dpr:devicePixelRatio,width:innerWidth,scale:visualViewport?.scale}))).toEqual(viewport);
    await expect(tools.getByRole('button',{name:'Trend line'})).toHaveAttribute('aria-pressed','true');
    const a=await plotPoint(page,.4,.35),b=await plotPoint(page,.65,.6);
    await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:a.x,y:a.y}]});
    for(let i=1;i<=5;i++)await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:a.x+(b.x-a.x)*i/5,y:a.y+(b.y-a.y)*i/5}]});
    await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    await expect.poll(async()=>(await stored(page)).length).toBe(1);
  }finally{await mobile.close();}
});


test('fixture visual composition at desktop uses compact selected and unselected drawing badges',async({page},info)=>{
  test.setTimeout(90000);await page.setViewportSize({width:1500,height:950});
  const {tools,modal}=await openChart(page);
  await page.evaluate(()=>{HTMLElement.prototype.requestFullscreen=function(){return Promise.reject(new Error('native fullscreen denied'));};});
  await modal.getByRole('button',{name:'Maximize chart'}).click();
  for(const [name,ax,ay,bx,by] of [
    ['Long position',.13,.42,.37,.22],['Short position',.40,.33,.64,.63],['Fibonacci',.65,.70,.88,.25],['Trend line',.54,.17,.92,.15],['Rectangle',.67,.37,.94,.44],
  ] as const){await tools.getByRole('button',{name,exact:true}).click();await drag(page,await plotPoint(page,ax,ay),await plotPoint(page,bx,by));}
  await expect.poll(async()=>(await stored(page)).length).toBe(5);
  await tools.getByRole('button',{name:'Cursor / select and pan'}).click();
  await page.screenshot({path:info.outputPath('drawing-composition-fixture.png')});
  // A second image highlights an actual future long position while the last
  // observed candle still ends at the fixture's 24 Dec date; no phantom bars.
  const ahead=await futurePoints(page),start={...ahead.from,y:ahead.box.y+ahead.box.height*.8},end={...ahead.to,y:ahead.box.y+ahead.box.height*.64};
  await tools.getByRole('button',{name:'Long position',exact:true}).click();await drag(page,start,end);
  await expect.poll(async()=>(await stored(page)).length).toBe(6);
  expect((await stored(page)).at(-1).anchors.every((a:any)=>a.time>fixtureBars.at(-1)!.time)).toBeTruthy();
  await tools.getByRole('button',{name:'Cursor / select and pan'}).click();await page.screenshot({path:info.outputPath('drawing-future-position-fixture.png')});
});


test('exact properties validate seven types, local intraday time, price precision, ordering and locks',()=>{
  const scope=cloudScope,allowed=(time:string|number)=>time==='2026-12-28'||time==='2026-12-30';
  for(const tool of ['hline','vline','trendline','rect','long_position','short_position','fib'] as const){
    const position=tool==='long_position'||tool==='short_position';
    const anchors=position?[{time:'2026-12-22',price:110},{time:'2026-12-22',price:tool==='long_position'?100:120},{time:'2026-12-24',price:tool==='long_position'?125:95}]:['hline','vline'].includes(tool)?[{time:'2026-12-22',price:110}]:[{time:'2026-12-22',price:110},{time:'2026-12-24',price:125}];
    const original=createDrawing(tool,anchors),draft=propertiesDraft(original,scope);
    draft.color=DRAWING_COLORS[0].value;
    for(const f of propertyFields(tool)){
      if(f.kind==='time')draft.times[f.index]=f.index===0?'2026-12-28':'2026-12-30';
      else draft.prices[f.index]=position?(tool==='long_position'?['112.12567','106.3756','124.6254']:['118.23456','125.4567','105.8765'])[f.index]:['114.12345','121.56789'][f.index];
    }
    const edited=editedDrawingProperties(original,scope,draft,allowed);
    expect(edited.error).toBeNull();expect(edited.drawing?.style.color).toBe('#ef4444');
    expect(edited.drawing?.id).toBe(original.id);expect(original.anchors).toEqual(anchors);
    expect(editedDrawingProperties({...original,locked:true},scope,draft,allowed).drawing).toBeNull();
    if(position)expect(edited.drawing?.anchors[1].time).toBe(original.anchors[1].time); // legacy stop timestamp preserved
    const bad=propertiesDraft(original,scope);if(tool==='vline'){bad.times[0]='2026-12-25';expect(editedDrawingProperties(original,scope,bad,allowed).drawing).toBeNull();}else{bad.prices[0]='Infinity';expect(editedDrawingProperties(original,scope,bad,allowed).drawing).toBeNull();}
  }
  const in5={...scope,scope:'5m'},timestamp=Date.parse('2026-12-28T03:45:00Z')/1000;
  expect(propertyTimeText(timestamp,in5)).toBe('2026-12-28T09:15');expect(parsePropertyTime('2026-12-28T09:15',in5)).toBe(timestamp);
  const us5={instrument:'LOCAL:US:AAPL:market',basis:'provider_reported_ohlc@yfinance',scope:'5m'};
  expect(parsePropertyTime('2027-03-15T09:30',us5)).toBe(Date.parse('2027-03-15T13:30:00Z')/1000);
  expect(parsePropertyTime('2027-03-14T02:30',us5)).toBeNull(); // DST skipped time
});

async function canvasStroke(page:Page,hex:string){
  return page.getByTestId('chart-ready').first().locator('canvas').filter({visible:true}).evaluateAll((cs,hex)=>{
    const wanted=[1,3,5].map(i=>parseInt(hex.slice(i,i+2),16));let best:null|{rows:number[];minX:number;maxX:number;count:number}=null;
    for(const c of cs as HTMLCanvasElement[]){
      const r=c.getBoundingClientRect();if(r.width<120||r.height<150)continue;const ctx=c.getContext('2d');if(!ctx)continue;
      const px=ctx.getImageData(0,0,c.width,c.height).data,sx=c.width/r.width,sy=c.height/r.height;
      let n=0,minX=Infinity,maxX=-Infinity;const rows:number[]=[];
      for(let y=0;y<c.height;y++){let row=0;for(let x=0;x<c.width;x++){const i=(y*c.width+x)*4;if(px[i+3]<210||wanted.some((v,j)=>Math.abs(px[i+j]-v)>13))continue;row++;n++;minX=Math.min(minX,r.x+x/sx);maxX=Math.max(maxX,r.x+x/sx);}
        if(row>=Math.max(9,Math.floor(10*sx)))rows.push(Math.round(r.y+y/sy));}
      if(!best||n>best.count)best={rows,minX,maxX,count:n};
    }return best;
  },hex);
}
async function allToolsVisible(tools:ReturnType<Page['getByTestId']>){
  const bar=tools.getByRole('toolbar',{name:'Drawing tools'});
  for(const name of [...drawingTools,'Path']){const b=bar.getByRole('button',{name,exact:true});await expect(b).toBeVisible();await expect(b).toBeInViewport();await expect(b).toHaveAttribute('title',name);}
}

test('double-click all seven real drawings: exact price/time and color edit, atomic undo, no accidental trade or cloud write',async({page},info)=>{
  test.setTimeout(150000);await page.setViewportSize({width:1280,height:900});const {tools,modal,cloud}=await openChart(page);
  await allToolsVisible(tools);
  await page.evaluate(()=>{HTMLElement.prototype.requestFullscreen=function(){return Promise.reject(new Error('native fullscreen denied'));};});
  await modal.getByRole('button',{name:'Maximize chart'}).click();await allToolsVisible(tools);
  for(const [i,name] of drawingTools.entries()){
    await tools.getByRole('button',{name,exact:true}).click();const a=await plotPoint(page,.30,.45),b=await plotPoint(page,.62,name==='Short position'?.64:.25);
    if(i<2)await page.mouse.click(a.x,a.y);else await drag(page,a,b);
    await expect.poll(async()=>(await stored(page)).length).toBe(1);
    const before=(await stored(page))[0] as any;
    let hit=await handleAt(page,a);
    if(i===0||i===1)hit=await handleAt(page,a);
    await page.mouse.dblclick(hit.x,hit.y,{delay:70});
    const editor=page.getByRole('dialog',{name:/^Edit /});await expect(editor).toBeVisible();
    const color=DRAWING_COLORS[i%DRAWING_COLORS.length],expected=JSON.parse(JSON.stringify(before));expected.style.color=color.value;
    if(i===0){await editor.getByRole('textbox',{name:'Price',exact:true}).fill('114.12345');expected.anchors[0].price=114.12345;}
    else if(i===1){await editor.getByLabel('Time',{exact:true}).fill('2026-12-29');expected.anchors[0].time='2026-12-29';}
    else if(i===4||i===5){
      await editor.getByLabel('Entry time',{exact:true}).fill('2026-12-28');await editor.getByLabel('Target time',{exact:true}).fill('2026-12-30');expected.anchors[0].time='2026-12-28';expected.anchors[2].time='2026-12-30';
      const prices=i===4?['113.12567','107.3756','121.6254']:['118.23456','124.4567','106.8765'];
      for(const [j,label] of ['Entry price','Stop-loss price','Target price'].entries()){await editor.getByLabel(label,{exact:true}).fill(prices[j]);expected.anchors[j].price=Number(prices[j]);}
    }else{
      await editor.getByLabel('Anchor 1 time',{exact:true}).fill('2026-12-28');await editor.getByLabel('Anchor 2 time',{exact:true}).fill('2026-12-30');expected.anchors[0].time='2026-12-28';expected.anchors[1].time='2026-12-30';
      await editor.getByLabel('Anchor 1 price',{exact:true}).fill('110.12345');await editor.getByLabel('Anchor 2 price',{exact:true}).fill('121.56789');expected.anchors[0].price=110.12345;expected.anchors[1].price=121.56789;
    }
    // No document mutation before the explicit Apply click.
    await editor.getByRole('button',{name:color.name+' color',exact:true}).click();expect(await stored(page)).toEqual([before]);
    await editor.getByRole('button',{name:'Apply changes'}).click();await expect(editor).toHaveCount(0);
    await expect.poll(()=>stored(page)).toEqual([expected]);
    await expect.poll(async()=> (await canvasStroke(page,color.value))?.count??0).toBeGreaterThan(15);
    if(i>=1){const fp=await futurePoints(page);await expect.poll(async()=> (await canvasStroke(page,color.value))?.maxX??0).toBeGreaterThan(fp.last+3);}
    if(i===4){await page.screenshot({path:info.outputPath('exact-position-properties-applied.png')});}
    await tools.getByRole('button',{name:'Undo'}).click();await expect.poll(()=>stored(page)).toEqual([before]);
    await tools.getByRole('button',{name:'Redo'}).click();await expect.poll(()=>stored(page)).toEqual([expected]);
    // Undo creation separately clears it, ensuring the edit was one history step.
    await tools.getByRole('button',{name:'Undo'}).click();await tools.getByRole('button',{name:'Undo'}).click();await expect.poll(()=>stored(page)).toEqual([]);
  }
  expect(cloud.reads).toBe(0);expect(cloud.writes).toBe(0);expect(cloud.otherWrites).toBe(0);
});

test('position stop and target handles align on the right edge and stop drag never changes entry/target, historical and future',async({page})=>{
  test.setTimeout(100000);await page.setViewportSize({width:1280,height:900});const {tools,modal}=await openChart(page);
  await page.evaluate(()=>{HTMLElement.prototype.requestFullscreen=function(){return Promise.reject(new Error('native fullscreen denied'));};});await modal.getByRole('button',{name:'Maximize chart'}).click();
  for(const name of ['Long position','Short position'] as const){for(const future of [false,true]){
    const fp=await futurePoints(page),a=future?fp.from:await plotPoint(page,.25,.46),b=future?{...fp.to,y:fp.box.y+fp.box.height*(name==='Long position'?.28:.64)}:await plotPoint(page,.55,name==='Long position'?.28:.64);
    await tools.getByRole('button',{name,exact:true}).click();await drag(page,a,b);await expect.poll(async()=>(await stored(page)).length).toBe(1);const before=(await stored(page))[0];
    const stopStroke=await canvasStroke(page,'#fb7185'),targetStroke=await canvasStroke(page,'#34d399');
    expect(stopStroke?.rows.length).toBeGreaterThan(0);expect(targetStroke?.rows.length).toBeGreaterThan(0);
    const ys=stopStroke!.rows[Math.floor(stopStroke!.rows.length/2)],yt=targetStroke!.rows[Math.floor(targetStroke!.rows.length/2)];
    const stopHandle=await handleAt(page,{x:b.x,y:ys}),targetHandle=await handleAt(page,{x:b.x,y:yt});
    expect(Math.abs(stopHandle.x-targetHandle.x)).toBeLessThanOrEqual(3);
    await drag(page,stopHandle,{x:stopHandle.x-10,y:stopHandle.y+(name==='Long position'?20:-20)});
    await expect.poll(async()=>(await stored(page))[0].anchors[1].price).not.toBe(before.anchors[1].price);
    const after=(await stored(page))[0];expect(after.anchors[0]).toEqual(before.anchors[0]);expect(after.anchors[2]).toEqual(before.anchors[2]);expect(after.anchors[1].time).toBe(before.anchors[1].time);
    await tools.getByRole('button',{name:'Delete drawing'}).click();await expect.poll(()=>stored(page)).toEqual([]);
  }}
});

test('invalid properties, Cancel, Escape and locked drawings leave saved anchors/colors unchanged',async({page})=>{
  test.setTimeout(90000);await page.setViewportSize({width:1280,height:900});const {tools}=await openChart(page);
  await tools.getByRole('button',{name:'Long position',exact:true}).click();await drag(page,await plotPoint(page,.28,.45),await plotPoint(page,.58,.30));await expect.poll(async()=>(await stored(page)).length).toBe(1);const initial=(await stored(page))[0];
  const edit=tools.getByRole('button',{name:'Edit drawing properties'});await edit.click();const editor=page.getByRole('dialog',{name:'Edit long position'});
  expect(await editor.getByRole('button',{name:'Apply changes'}).evaluate(el=>getComputedStyle(el).backgroundColor)).toBe('rgb(5, 150, 105)');
  expect(await editor.getByRole('button',{name:'Cancel'}).evaluate(el=>getComputedStyle(el).backgroundColor)).not.toBe('rgb(5, 150, 105)');
  await editor.getByLabel('Stop-loss price',{exact:true}).fill('999');await expect(editor.getByRole('alert')).toContainText('Stop-loss < Entry < Target');await expect(editor.getByRole('button',{name:'Apply changes'})).toBeDisabled();
  await editor.getByLabel('Stop-loss price',{exact:true}).fill('105.125');await editor.getByLabel('Entry time',{exact:true}).fill('2027-01-26');await expect(editor.getByRole('alert')).toContainText('timeline');await expect(editor.getByRole('button',{name:'Apply changes'})).toBeDisabled();
  await editor.getByRole('button',{name:'Red color'}).click();await editor.getByRole('button',{name:'Cancel'}).click();expect(await stored(page)).toEqual([initial]);
  await edit.click();await editor.getByLabel('Entry price',{exact:true}).fill('112.12345');await page.keyboard.press('Escape');await expect(editor).toHaveCount(0);await expect(page.getByTestId('chart-ready')).toBeVisible();expect(await stored(page)).toEqual([initial]);
  await page.evaluate(([key,draw])=>localStorage.setItem(key,JSON.stringify([{...draw,locked:true}])),[localKey,initial] as const);
  await page.reload();await page.getByTestId('market-pulse-RELIANCE').click();await expect(page.getByTestId('chart-ready')).toBeVisible();
  const a=await plotPoint(page,.40,.43);await page.mouse.dblclick(a.x,a.y);await expect(page.getByRole('dialog',{name:'Edit long position'})).toHaveCount(0);await expect(page.getByRole('button',{name:'Edit drawing properties'})).toHaveCount(0);expect((await stored(page))[0]).toEqual({...initial,locked:true});
});

test('mobile normal and fullscreen retain all eight icons; touch-selected drawing presents contextual editor without overflow',async({browser},info)=>{
  test.setTimeout(90000);const mobile=await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true});try{
    const page=await mobile.newPage(),{tools,modal}=await openChart(page);await allToolsVisible(tools);
    await page.evaluate(()=>{HTMLElement.prototype.requestFullscreen=function(){return Promise.reject(new Error('native fullscreen denied'));};});await modal.getByRole('button',{name:'Maximize chart'}).tap();await allToolsVisible(tools);
    await tools.getByRole('button',{name:'Short position',exact:true}).tap();const a=await plotPoint(page,.25,.37),b=await plotPoint(page,.60,.63),cdp=await mobile.newCDPSession(page);
    await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:a.x,y:a.y}]});for(let i=1;i<=6;i++)await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:a.x+(b.x-a.x)*i/6,y:a.y+(b.y-a.y)*i/6}]});await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});await expect.poll(async()=>(await stored(page)).length).toBe(1);
    const original=(await stored(page))[0];await tools.getByRole('button',{name:'Edit drawing properties'}).tap();const editor=page.getByRole('dialog',{name:'Edit short position'});await expect(editor).toBeVisible();
    await editor.getByLabel('Entry price',{exact:true}).fill('119.225');await editor.getByLabel('Stop-loss price',{exact:true}).fill('126.375');await editor.getByLabel('Target price',{exact:true}).fill('107.875');await editor.getByRole('button',{name:'Yellow color'}).tap();await page.screenshot({path:info.outputPath('mobile-drawing-properties-fixture.png')});
    await editor.getByRole('button',{name:'Apply changes'}).tap();await expect(editor).toHaveCount(0);const expected={...original,anchors:original.anchors.map((a:any,i:number)=>({...a,price:[119.225,126.375,107.875][i]})),style:{...original.style,color:'#fbbf24'}};await expect.poll(()=>stored(page)).toEqual([expected]);
    await allToolsVisible(tools);expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  }finally{await mobile.close();}
});
test('chart-first viewport fills the screen, keeps both axes, side rail and RSI usable at owner desktop and landscape sizes',async({page},info)=>{
  test.setTimeout(90000);await page.setViewportSize({width:1280,height:590});const {modal,tools}=await openChart(page);
  const chart=modal.getByTestId('chart-ready');
  async function layout(width:number,height:number,mode:string){
    await page.setViewportSize({width,height});
    await expect.poll(async()=>(await modal.boundingBox())?.width).toBeGreaterThanOrEqual(width-2);
    await expect.poll(async()=>(await chart.boundingBox())?.height).toBeGreaterThan(height*.62);
    await allToolsVisible(tools);
    await expect.poll(async()=>{const b=await plotBox(page);return b.height/height;}).toBeGreaterThan(.48);
    const plot=await plotBox(page),cb=(await chart.boundingBox())!,axis=(await chart.locator('tr').last().boundingBox())!,zone=(await modal.getByTestId('chart-timezone').boundingBox())!;
    const panes=await chart.locator('tr').evaluateAll(rows=>rows.map(r=>{const b=r.getBoundingClientRect();return {height:b.height,y:b.y,bottom:b.bottom};}));
    expect(cb.y+cb.height).toBeLessThanOrEqual(height+1);expect(axis.y+axis.height).toBeLessThanOrEqual(height+1);expect(zone.y+zone.height).toBeLessThanOrEqual(height+1);
    expect(panes.some(r=>r.height>=48&&r.y>plot.y+plot.height-2&&r.bottom<height)).toBeTruthy();
    expect(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.scrollHeight<=el.clientHeight+1)).toBeTruthy();
    console.log('VIEWPORT',mode,width,height,'plot',plot,'chart',cb,'panes',panes);
    await page.screenshot({path:info.outputPath('chart-'+mode+'-'+width+'x'+height+'.png')});
  }
  await layout(1280,590,'normal');await layout(1500,900,'normal');await layout(844,390,'normal');await layout(390,844,'normal');
  const collapse=tools.getByRole('toolbar',{name:'Drawing tools'}).getByRole('button',{name:'Hide drawing toolbar',exact:true});
  const restore=tools.getByRole('button',{name:'Show drawing toolbar',exact:true});
  const beforeMobile=(await plotBox(page)).height;await collapse.click();
  await expect(restore).toBeVisible();await expect(restore).toBeFocused();
  await expect.poll(async()=>(await plotBox(page)).height).toBeGreaterThan(beforeMobile+25);
  await restore.click();await allToolsVisible(tools);await expect(collapse).toBeFocused();
  await page.setViewportSize({width:844,height:390});
  const beforeLandscape=(await plotBox(page)).width;await collapse.click();
  await expect.poll(async()=>(await plotBox(page)).width).toBeGreaterThan(beforeLandscape+25);
  await expect(restore).toBeVisible();await restore.click();await allToolsVisible(tools);
  await page.setViewportSize({width:1280,height:590});
  await expect.poll(()=>page.evaluate(()=>localStorage.getItem('algo_chart_drawing_rail_visible_v1'))).toBe('true');
  expect(await modal.getByRole('button',{name:'1D',exact:true}).evaluate(el=>getComputedStyle(el).backgroundColor)).toBe('rgb(5, 150, 105)');
  await page.setViewportSize({width:390,height:844});
  await page.evaluate(()=>{(window as any).__realFullscreen=HTMLElement.prototype.requestFullscreen;HTMLElement.prototype.requestFullscreen=function(){return Promise.reject(new Error('fixture fallback'));};});
  await modal.getByRole('button',{name:'Maximize chart'}).click();
  await layout(390,844,'fallback');await layout(844,390,'fallback');await layout(1280,590,'fallback');
  const h=(await plotBox(page)).height;await modal.getByRole('button',{name:'Hide RSI',exact:true}).click();await expect.poll(async()=>(await plotBox(page)).height).toBeGreaterThan(h+35);
  const firstWidth=(await plotBox(page)).width;await modal.getByRole('button',{name:'Hide drawing toolbar'}).click();await expect(tools.getByRole('button',{name:'Trend line',exact:true})).toBeHidden();await expect.poll(async()=>(await plotBox(page)).width).toBeGreaterThan(firstWidth+25);
  await modal.getByRole('button',{name:'Show drawing toolbar'}).click();await allToolsVisible(tools);await modal.getByRole('button',{name:'Show RSI',exact:true}).click();
  await modal.getByRole('button',{name:'Exit Fullscreen'}).click();await page.evaluate(()=>{HTMLElement.prototype.requestFullscreen=(window as any).__realFullscreen;});
  await page.setViewportSize({width:1280,height:590});await modal.getByRole('button',{name:'Maximize chart'}).click();await expect.poll(()=>page.evaluate(()=>document.fullscreenElement?.getAttribute('role'))).toBe('dialog');
  const viewport=await page.evaluate(()=>({width:innerWidth,height:innerHeight}));await layout(viewport.width,viewport.height,'native');
  await modal.getByRole('button',{name:'Exit Fullscreen'}).click();
});
test('favorite subset, dragging within plot, persistence and quick selected color undo',async({page},info)=>{
  test.setTimeout(90000);await page.setViewportSize({width:1280,height:590});const {modal,tools,cloud}=await openChart(page);
  await tools.getByRole('button',{name:'Manage favorite drawing tools'}).click();
  const menu=tools.getByRole('group',{name:'Favorite drawing tools'});
  await menu.getByLabel('Trend line',{exact:true}).check();await menu.getByLabel('Horizontal line',{exact:true}).check();
  await menu.getByRole('button',{name:'Close favorites menu'}).click();
  const favorite=tools.getByRole('toolbar',{name:'Floating favorite drawing tools'});await expect(favorite).toBeVisible();
  await expect(favorite.getByRole('button',{name:'Favorite Trend line'})).toBeVisible();await expect(favorite.getByRole('button',{name:'Favorite Fibonacci'})).toHaveCount(0);
  const grip=favorite.getByRole('button',{name:'Move favorite drawing toolbar'}),before=(await favorite.boundingBox())!,gb=(await grip.boundingBox())!,plot=await plotBox(page);
  await drag(page,{x:gb.x+gb.width/2,y:gb.y+gb.height/2},{x:plot.x+plot.width-8,y:plot.y+plot.height-8});
  const moved=(await favorite.boundingBox())!;expect(moved.x).toBeGreaterThan(before.x+30);expect(moved.y).toBeGreaterThan(before.y+30);expect(await stored(page)).toEqual([]);
  expect(moved.x+moved.width).toBeLessThanOrEqual(plot.x+plot.width+1);expect(moved.y+moved.height).toBeLessThanOrEqual(plot.y+plot.height+1);
  await favorite.getByRole('button',{name:'Favorite Horizontal line'}).click();
  const a=await plotPoint(page,.35,.45);await page.mouse.click(a.x,a.y);await expect.poll(async()=>(await stored(page)).length).toBe(1);
  const old=(await stored(page))[0];await tools.getByRole('button',{name:'Drawing color',exact:true}).click();await tools.getByRole('button',{name:'Quick Red color'}).click();
  await expect.poll(async()=>(await stored(page))[0].style.color).toBe('#ef4444');
  await tools.getByRole('button',{name:'Undo',exact:true}).click();await expect.poll(()=>stored(page)).toEqual([old]);await tools.getByRole('button',{name:'Redo',exact:true}).click();
  await page.screenshot({path:info.outputPath('favorites-quick-color-fixture.png')});
  await page.reload();await page.getByTestId('market-pulse-RELIANCE').click();await expect(modal.getByTestId('chart-ready')).toBeVisible();await expect(favorite).toBeVisible();
  await page.setViewportSize({width:390,height:844});await expect.poll(async()=>{const p=await plotBox(page),f=(await favorite.boundingBox())!;return f.x>=p.x&&f.y>=p.y&&f.x+f.width<=p.x+p.width+1&&f.y+f.height<=p.y+p.height+1;}).toBeTruthy();
  await favorite.getByRole('button',{name:'Hide favorite drawing toolbar'}).click();await expect(favorite).toBeHidden();
  await tools.getByRole('button',{name:'Manage favorite drawing tools'}).click();await menu.getByRole('button',{name:'Show floating favorites'}).click();await menu.getByRole('button',{name:'Close favorites menu'}).click();await expect(favorite).toBeVisible();
  expect(cloud.writes).toBe(0);expect(cloud.otherWrites).toBe(0);
});
test('touch favorites grip moves floating panel without chart gesture, stays bounded after rotation',async({browser})=>{
  test.setTimeout(60000);const ctx=await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true});
  try{
    const page=await ctx.newPage();const {tools,modal,cloud}=await openChart(page);await tools.getByRole('button',{name:'Manage favorite drawing tools'}).tap();
    const menu=tools.getByRole('group',{name:'Favorite drawing tools'});await menu.getByLabel('Rectangle',{exact:true}).tap();await menu.getByRole('button',{name:'Close favorites menu'}).tap();
    const favorite=tools.getByRole('toolbar',{name:'Floating favorite drawing tools'});await expect(favorite).toBeVisible();
    const grip=favorite.getByRole('button',{name:'Move favorite drawing toolbar'}),g=(await grip.boundingBox())!,before=(await favorite.boundingBox())!,p=await plotBox(page),cdp=await ctx.newCDPSession(page);
    const end={x:p.x+p.width*.8,y:p.y+p.height*.6},start={x:g.x+g.width/2,y:g.y+g.height/2};
    const view=await modal.getByTestId('chart-ready').getAttribute('data-view-to');
    await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[start]});
    for(let i=1;i<=8;i++)await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:start.x+(end.x-start.x)*i/8,y:start.y+(end.y-start.y)*i/8}]});
    await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    await expect.poll(async()=>(await favorite.boundingBox())!.y).toBeGreaterThan(before.y+50);expect(await stored(page)).toEqual([]);expect(await modal.getByTestId('chart-ready').getAttribute('data-view-to')).toBe(view);
    await page.setViewportSize({width:844,height:390});await expect.poll(async()=>{const b=await plotBox(page),f=(await favorite.boundingBox())!;return f.x>=b.x&&f.y>=b.y&&f.x+f.width<=b.x+b.width+1&&f.y+f.height<=b.y+b.height+1;}).toBeTruthy();
    expect(cloud.writes).toBe(0);
  }finally{await ctx.close();}
});


test('Path model bounds, exact multi-point properties, gaps and saved anchor indices remain honest',()=>{
  const anchors=[{time:'2026-12-22',price:100},{time:'2026-12-24',price:110},{time:'2026-12-29',price:105},{time:'2026-12-30',price:120}];
  const d=createDrawing('path',anchors);
  expect(validateDrawings([d])).not.toBeNull();
  expect(validateDrawings([{...d,anchors:[anchors[0]]}])).toBeNull();
  expect(validateDrawings([{...d,anchors:[anchors[0],anchors[0]]}])).toBeNull();
  // Revisit an earlier point after intermediate legs (closed/retraced path).
  expect(validateDrawings([{...d,anchors:[anchors[0],anchors[1],anchors[0]]}])).not.toBeNull();
  const cap=Array.from({length:64},(_,i)=>({time:anchors[i%4].time,price:100+i}));
  expect(validateDrawings([{...d,anchors:cap}])).not.toBeNull();
  expect(validateDrawings([{...d,anchors:[...cap,anchors[0]]}])).toBeNull();
  const map={x:(t:string|number)=>t===anchors[1].time?null:anchors.findIndex(a=>a.time===t)*20,y:(p:number)=>200-p,width:100,height:200};
  const shape=drawingShape(d,map)!;
  expect(shape.handleIndices).toEqual([0,2,3]);expect(shape.lines).toEqual([{a:{x:40,y:95},b:{x:60,y:80}}]);
  const drafts=propertiesDraft(d,cloudScope);drafts.prices[2]='114.123456';drafts.times[2]='2026-12-31';drafts.color='#fbbf24';
  const edited=editedDrawingProperties(d,cloudScope,drafts,()=>true);
  expect(edited.error).toBeNull();expect(edited.drawing?.anchors[2]).toEqual({time:'2026-12-31',price:114.123456});
  expect(edited.drawing?.anchors[3]).toEqual(anchors[3]);
  drafts.times[2]=drafts.times[1];drafts.prices[2]=drafts.prices[1];
  expect(editedDrawingProperties(d,cloudScope,drafts,()=>true).error).toContain('Adjacent path points');
});
test('Path click vertices, live preview, deliberate double-click finish, exact vertex/body edits and explicit sync',async({page},info)=>{
  test.setTimeout(120000);await page.setViewportSize({width:1280,height:900});
  const {tools,cloud,modal}=await openChart(page);await allToolsVisible(tools);
  const path=tools.getByRole('button',{name:'Path',exact:true}),finish=tools.getByRole('button',{name:'Finish path',exact:true});
  await path.click();await expect(finish).toBeDisabled();expect(await stored(page)).toEqual([]);
  const a=await plotPoint(page,.22,.32),b=await plotPoint(page,.43,.56),future=await futurePoints(page),c=future.from,d=future.to;
  await page.mouse.click(a.x,a.y);await expect(finish).toBeDisabled();
  await page.mouse.move(b.x,b.y);
  await expect.poll(async()=> (await canvasStroke(page,'#38bdf8'))?.count??0).toBeGreaterThan(10);
  expect(await stored(page)).toEqual([]); // transient preview only
  await page.mouse.click(b.x,b.y);await expect(finish).toBeEnabled();await page.mouse.click(c.x,c.y);
  expect(await stored(page)).toEqual([]);
  await page.mouse.dblclick(d.x,d.y,{delay:70});
  await expect.poll(async()=>(await stored(page)).length).toBe(1);
  const original=(await stored(page))[0];expect(original.type).toBe('path');expect(original.anchors).toHaveLength(4);
  expect(original.anchors.slice(2).every((v:any)=>v.time>fixtureBars.at(-1)!.time&&planningTimes(fixtureBars.at(-1)!.time,'IN','1D').includes(v.time))).toBeTruthy();
  expect(await page.getByRole('dialog',{name:'Edit path',exact:true}).count()).toBe(0);
  expect(await page.evaluate(()=> (window as any).__chartDebug.bars.length)).toBe(fixtureBars.length);
  const h=await handleAt(page,b);await drag(page,h,{x:h.x,y:h.y+24});await expect.poll(async()=>(await stored(page))[0].anchors[1].price).not.toBe(original.anchors[1].price);
  const resized=(await stored(page))[0];expect(resized.anchors.filter((_:any,i:number)=>i!==1)).toEqual(original.anchors.filter((_:any,i:number)=>i!==1));
  const ha=await handleAt(page,a),hb=await handleAt(page,{x:h.x,y:h.y+24}),mid={x:(ha.x+hb.x)/2,y:(ha.y+hb.y)/2};
  await drag(page,mid,{x:mid.x,y:mid.y+14});await expect.poll(async()=>(await stored(page))[0].anchors[0].price).toBeLessThan(resized.anchors[0].price);
  const moved=(await stored(page))[0];expect(moved.anchors.every((v:any,i:number)=>v.price<resized.anchors[i].price&&v.time===resized.anchors[i].time)).toBeTruthy();
  await page.keyboard.press('Control+z');await expect.poll(()=>stored(page)).toEqual([resized]);
  await page.keyboard.press('Control+Shift+z');await expect.poll(()=>stored(page)).toEqual([moved]);
  // Undo/redo deselects the object; select one visible segment before opening properties.
  await page.mouse.click(mid.x,mid.y+14);
  await tools.getByRole('button',{name:'Edit drawing properties'}).click();const editor=page.getByRole('dialog',{name:'Edit path',exact:true});
  await expect(editor.getByLabel('Point 4 time',{exact:true})).toBeVisible({timeout:5000});
  await editor.getByLabel('Point 3 time',{exact:true}).fill('2026-12-30');await editor.getByLabel('Point 3 price',{exact:true}).fill('114.123456');
  await editor.getByRole('button',{name:'Red color',exact:true}).click();expect(await stored(page)).toEqual([moved]);
  await editor.getByRole('button',{name:'Apply changes'}).click();await expect(editor).toHaveCount(0);
  const edited=(await stored(page))[0];expect(edited.anchors[2]).toEqual({time:'2026-12-30',price:114.123456});expect(edited.anchors[3]).toEqual(moved.anchors[3]);expect(edited.style.color).toBe('#ef4444');
  const lockedHandle=await handleAt(page,{x:b.x,y:b.y+38});
  await tools.getByRole('button',{name:'Lock path'}).click();await expect(tools.getByRole('button',{name:'Delete drawing'})).toBeDisabled();
  const locked=(await stored(page))[0];expect(locked.locked).toBe(true);
  await drag(page,lockedHandle,{x:lockedHandle.x,y:lockedHandle.y+30});expect(await stored(page)).toEqual([locked]);
  await tools.getByRole('button',{name:'Unlock path'}).click();await expect.poll(async()=>(await stored(page))[0].locked).toBe(false);
  await page.screenshot({path:info.outputPath('path-edited-fixture.png')});
  expect(cloud.reads).toBe(0);expect(cloud.writes).toBe(0);expect(cloud.otherWrites).toBe(0);
  await tools.getByRole('button',{name:'Cloud Sync'}).click();await tools.getByRole('button',{name:'Upload this device'}).click();
  await expect(tools.getByRole('status')).toContainText('Cloud copy uploaded');expect(cloud.document.drawings).toEqual([edited]);expect(cloud.writes).toBe(1);
  await page.reload();await page.getByTestId('market-pulse-RELIANCE').click();await expect(modal.getByTestId('chart-ready')).toBeVisible();expect(await stored(page)).toEqual([edited]);expect(cloud.writes).toBe(1);
});
test('Path cancel, favorite activation and real mobile touch Finish without duplicate vertices',async({browser})=>{
  test.setTimeout(90000);const cloud=cloudFixture(),mobile=await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true});
  try{
    const page=await mobile.newPage(),{tools,modal}=await openChart(page,cloud);await allToolsVisible(tools);
    await tools.getByRole('button',{name:'Manage favorite drawing tools'}).tap();
    await tools.getByRole('group',{name:'Favorite drawing tools'}).getByLabel('Path',{exact:true}).check();
    await tools.getByRole('button',{name:'Close favorites menu'}).tap();
    const favorite=tools.getByRole('button',{name:'Favorite Path',exact:true});await expect(favorite).toBeVisible();await favorite.tap();
    const finish=tools.getByRole('button',{name:'Finish path',exact:true});await expect(finish).toBeDisabled();
    let a=await plotPoint(page,.23,.33),b=await plotPoint(page,.43,.56),c=await plotPoint(page,.65,.34);
    await page.touchscreen.tap(a.x,a.y);await page.touchscreen.tap(b.x,b.y);await expect(finish).toBeEnabled();expect(await stored(page)).toEqual([]);
    await page.keyboard.press('Escape');await expect(finish).toHaveCount(0);await expect(modal).toBeVisible();await expect(favorite).toBeVisible();expect(await stored(page)).toEqual([]);
    await favorite.tap();a=await plotPoint(page,.23,.33);b=await plotPoint(page,.43,.56);c=await plotPoint(page,.65,.34);
    await page.touchscreen.tap(a.x,a.y);await page.touchscreen.tap(a.x,a.y);await page.touchscreen.tap(b.x,b.y);await page.touchscreen.tap(c.x,c.y);expect(await stored(page)).toEqual([]);
    await finish.tap();await expect.poll(async()=>(await stored(page)).length).toBe(1);const path=(await stored(page))[0];expect(path.type).toBe('path');expect(path.anchors).toHaveLength(3);
    expect(cloud.writes).toBe(0);expect(cloud.otherWrites).toBe(0);
    await tools.getByRole('button',{name:'Delete drawing'}).tap();await expect.poll(()=>stored(page)).toEqual([]);
    await favorite.tap();a=await plotPoint(page,.23,.33);b=await plotPoint(page,.43,.56);
    await page.touchscreen.tap(a.x,a.y);await page.touchscreen.tap(b.x,b.y);
    await page.keyboard.press('Enter');await expect.poll(async()=>(await stored(page)).length).toBe(1);
    expect((await stored(page))[0].anchors).toHaveLength(2);
    await page.setViewportSize({width:844,height:390});await expect(modal.getByTestId('chart-ready')).toBeVisible();await allToolsVisible(tools);
  }finally{await mobile.close();}
});
import {axisPriceText} from '../src/components/chartAxisBadges';

async function captureChartCanvas(page:Page){
  await page.addInitScript(()=>{
    const trace={texts:[] as {text:string;color:string;width:number;height:number}[],guides:0};
    (window as any).__canvasQA=trace;
    const p=CanvasRenderingContext2D.prototype,ft=p.fillText,st=p.stroke;
    p.fillText=function(t,x,y,maxWidth?){
      trace.texts.push({text:t,color:String(this.fillStyle),width:this.canvas.clientWidth,height:this.canvas.clientHeight});
      if(trace.texts.length>4000)trace.texts.splice(0,2000);
      return maxWidth===undefined?ft.call(this,t,x,y):ft.call(this,t,x,y,maxWidth);
    };
    p.stroke=function(...args){if(this.strokeStyle==='#60a5fa'&&this.getLineDash().length===2)trace.guides++;return st.apply(this,args as any);};
  });
}
const resetTrace=(page:Page)=>page.evaluate(()=>{(window as any).__canvasQA.texts=[];(window as any).__canvasQA.guides=0;});
const axisText=(page:Page)=>page.evaluate(()=> (window as any).__canvasQA.texts.filter((t:any)=>t.width<230&&t.height>60).map((t:any)=>t.text) as string[]);
const guideCount=(page:Page)=>page.evaluate(()=> (window as any).__canvasQA.guides as number);

test('selected drawing exact price badges and dashed precision guide on desktop, including future no-candle space',async({page},info)=>{
  test.setTimeout(120000);await page.setViewportSize({width:1280,height:900});await captureChartCanvas(page);
  const {modal,tools,cloud}=await openChart(page),bar=tools.getByRole('toolbar',{name:'Drawing tools'});
  await bar.getByRole('button',{name:'Trend line',exact:true}).click();await resetTrace(page);
  const future=await futurePoints(page),p1=future.from,p2=future.to;await page.mouse.move(p1.x,p1.y);
  await expect.poll(()=>guideCount(page)).toBeGreaterThan(0);expect(await stored(page)).toEqual([]);
  await expect.poll(async()=>page.evaluate(()=> (window as any).__canvasQA.texts.some((t:any)=>/\d{2} [A-Za-z]{3} 202[67]/.test(t.text)))).toBeTruthy();
  await modal.screenshot({path:info.outputPath('precision-guide-desktop.png')});
  await drag(page,p1,p2);await expect.poll(async()=> (await stored(page)).length).toBe(1);
  const anchors=(await stored(page))[0].anchors;expect(anchors.every((a:any)=>a.time>fixtureBars.at(-1)!.time)).toBeTruthy();const prices=anchors.map((a:any)=>axisPriceText(a.price));
  await expect.poll(async()=> (await axisText(page)).filter(t=>prices.includes(t))).toEqual(expect.arrayContaining(prices));
  await modal.screenshot({path:info.outputPath('selected-axis-prices-desktop.png')});
  const before=await stored(page);await page.mouse.move(10,10);await resetTrace(page);await page.keyboard.press('Escape');
  expect(await stored(page)).toEqual(before);expect(cloud.writes).toBe(0);expect(cloud.otherWrites).toBe(0);
});

test('mobile touch drawing guide, exact selected position levels, landscape without browser zoom',async({browser},info)=>{
  test.setTimeout(120000);
  const context=await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true,deviceScaleFactor:2});
  try{
    const page=await context.newPage();await captureChartCanvas(page);const {modal,tools,cloud}=await openChart(page);
    const bar=tools.getByRole('toolbar',{name:'Drawing tools'});await bar.getByRole('button',{name:'Long position',exact:true}).tap();
    const a=await plotPoint(page,.33,.48),b=await plotPoint(page,.69,.28);const cdp=await context.newCDPSession(page);
    await resetTrace(page);await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:a.x,y:a.y}]});
    await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:b.x,y:b.y}]});
    await expect.poll(()=>guideCount(page)).toBeGreaterThan(0);expect(await stored(page)).toEqual([]);
    await modal.screenshot({path:info.outputPath('precision-touch-portrait.png')});
    await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    await expect.poll(async()=> (await stored(page)).length).toBe(1);const present=await stored(page);
    const values=present[0].anchors.map((a:any)=>axisPriceText(a.price));
    await expect.poll(async()=> (await axisText(page)).filter(t=>values.includes(t))).toEqual(expect.arrayContaining(values));
    await page.setViewportSize({width:844,height:390});await expect.poll(async()=> (await modal.boundingBox())?.width).toBe(844);
    await modal.screenshot({path:info.outputPath('selected-position-landscape.png')});
    expect(await stored(page)).toEqual(present);expect(cloud.writes).toBe(0);expect(cloud.otherWrites).toBe(0);
    expect(await page.evaluate(()=>visualViewport?.scale)).toBe(1);
  } finally {await context.close();}
});

test('landscape touch selection and moving horizontal guide keep plot bounds fixed, with floating edit controls',async({browser},info)=>{
  test.setTimeout(120000);
  const context=await browser.newContext({viewport:{width:844,height:390},hasTouch:true,isMobile:true,deviceScaleFactor:2});
  try{
    const page=await context.newPage();const {modal,tools,cloud}=await openChart(page);
    const cdp=await context.newCDPSession(page);
    const baseline=await plotBox(page);
    const assertSameBounds=async()=>{
      const b=await plotBox(page);
      for(const k of ['x','y','width','height'] as const)expect(Math.abs(b[k]-baseline[k]),k).toBeLessThanOrEqual(1);
      expect(await page.evaluate(()=>visualViewport?.scale)).toBe(1);
    };
    await tools.getByRole('button',{name:'Horizontal line',exact:true}).tap();
    await assertSameBounds();
    const a=await plotPoint(page,.35,.40),b=await plotPoint(page,.58,.54);
    await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[a]});
    for(let i=1;i<=8;i++){
      await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:a.x+(b.x-a.x)*i/8,y:a.y+(b.y-a.y)*i/8}]});
      await assertSameBounds();
    }
    expect(await stored(page)).toEqual([]);
    await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    await expect.poll(async()=> (await stored(page)).length).toBe(1);
    await expect(tools.getByTestId('selected-drawing-overlay')).toBeVisible();
    const now=(await stored(page))[0];
    await assertSameBounds();
    const handle=await handleAt(page,b);
    await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[handle]});
    for(let i=1;i<=6;i++){
      await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:handle.x,y:handle.y-i*4}]});
      await assertSameBounds();
    }
    expect((await stored(page))[0]).toEqual(now);
    await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    await expect.poll(async()=> (await stored(page))[0].anchors[0].price).not.toBe(now.anchors[0].price);
    await assertSameBounds();
    await expect(tools.getByTestId('selected-drawing-overlay').getByRole('button',{name:'Edit drawing properties'})).toBeVisible();
    await modal.screenshot({path:info.outputPath('landscape-stable-selected-overlay.png')});
    expect(cloud.writes).toBe(0);expect(cloud.otherWrites).toBe(0);
  }finally{await context.close();}
});

test('axis labels display consistent currency precision without changing raw prices',()=>{
  expect(axisPriceText(4817.289)).toBe('4,817.29');
  expect(axisPriceText(855.9050377807616)).toBe('855.91');
  expect(axisPriceText(830.9645994081263)).toBe('830.96');
  expect(axisPriceText(0.1234)).toBe('0.1234');
});
