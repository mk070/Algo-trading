import {expect,test} from '@playwright/test';
import {createDrawing,drawingReducer,emptyHistory,validateDrawings,validTime,scopeKey,sameDrawings,parseDrawingExport} from '../src/components/chartDrawingModel';
import {drawingShape} from '../src/components/chartDrawingPrimitive';
import {drawingScope} from '../src/components/chartDrawingScope';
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
test('native drawing controls create/edit/lock/hide/undo/delete and persist locally; cloud is explicit only',async({page})=>{
  await page.setViewportSize({width:1280,height:900});
  await page.addInitScript(()=>sessionStorage.setItem('algo_trading_api_token','fixture-owner'));
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  let cloudReads=0,cloudWrites=0;let cloud:any={schema_version:1,scope:{instrument:'IN:NSE:RELIANCE',basis:'provider_reported_ohlc@upstox',scope:'1D'},revision:0,drawings:[]};
  const bars=Array.from({length:24},(_,i)=>({time:'2026-12-'+String(i+1).padStart(2,'0'),open:100+i,high:104+i,low:98+i,close:102+i,volume:1000}));
  await page.route(url=>url.pathname.startsWith('/api/'),async r=>{
    const url=new URL(r.request().url()),path=url.pathname;
    if(path==='/api/market/chart-drawings'){
      expect(r.request().headers().authorization).toBe('Bearer fixture-owner');
      expect(url.searchParams.get('instrument')).toBe('IN:NSE:RELIANCE');
      if(r.request().method()==='PUT'){cloudWrites++;const body=r.request().postDataJSON();if(body.base_revision!==cloud.revision)return r.fulfill({status:409,json:{detail:{message:'Drawing revision conflict',current_revision:cloud.revision}}});cloud={...cloud,revision:cloud.revision+1,drawings:body.drawings};return r.fulfill({json:cloud});}
      cloudReads++;return r.fulfill({json:{...cloud,drawings:cloud.drawings.map((d:any)=>({anchors:d.anchors.map((a:any)=>({price:a.price,time:a.time})),hidden:d.hidden,id:d.id,locked:d.locked,style:{color:d.style.color,dash:d.style.dash,width:d.style.width},text:d.text,type:d.type}))}});
    }
    if(path.startsWith('/api/bars/'))return r.fulfill({json:{symbol:path.split('/').pop(),market:'IN',timeframe:'1d',provider:'upstox',feed_status:'DELAYED',market_open:false,bars,history:{...source,has_more:false}}});
    if(path.endsWith('/plan'))return r.fulfill({status:503,json:{detail:'No saved plan'}});
    if(path.endsWith('/quotes'))return r.fulfill({json:{}});
    if(path.endsWith('/quote-stream')||path.endsWith('/chart-stream'))return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"status","status":"MARKET_CLOSED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/');await page.getByTestId('market-pulse-RELIANCE').click();const modal=page.getByRole('dialog');
  await expect(modal.getByTestId('chart-ready')).toBeVisible();const tools=modal.getByTestId('chart-drawing-workspace');
  await expect(tools.getByRole('combobox',{name:'Drawing tool'})).toBeEnabled();
  const plot=modal.getByTestId('chart-ready').locator('canvas').filter({visible:true});
  const clickPrice=async()=>{const boxes=await plot.evaluateAll(cs=>cs.map(c=>{const r=c.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height};}));const b=boxes.sort((a,b)=>b.width*b.height-a.width*a.height)[0];await page.mouse.click(b.x+b.width*.7,b.y+b.height*.4);};
  await tools.getByRole('combobox',{name:'Drawing tool'}).selectOption('hline');await clickPrice();
  await expect(tools.getByRole('button',{name:'Objects (1)'})).toBeVisible();expect(cloudReads).toBe(0);expect(cloudWrites).toBe(0);
  await tools.getByRole('button',{name:'Edit drawing'}).click();
  await tools.getByLabel('Anchor 1 price').fill('115');await tools.getByRole('button',{name:'Save edit'}).click();
  const key=scopeKey({instrument:'IN:NSE:RELIANCE',basis:'provider_reported_ohlc@upstox',scope:'1D'});
  const stored=()=>page.evaluate(key=>JSON.parse(localStorage.getItem(key)??'[]'),key);
  expect((await stored())[0].anchors[0].price).toBe(115);
  const savedAnchor=(await stored())[0].anchors[0];expect(bars.some(b=>b.time===savedAnchor.time)).toBeTruthy();
  await tools.getByRole('button',{name:'Lock drawing',exact:true}).click();await expect(tools.getByRole('button',{name:'Delete drawing'})).toBeDisabled();
  await tools.getByRole('button',{name:'Hide drawing'}).click();expect((await stored())[0].hidden).toBe(true);
  await tools.getByRole('button',{name:'Undo',exact:true}).click();expect((await stored())[0].hidden).toBe(false);
  await tools.getByRole('button',{name:'Save cloud'}).click();await expect(tools.getByRole('status')).toContainText('Cloud saved revision 1');
  expect(cloudReads).toBe(1);expect(cloudWrites).toBe(1);
  await page.reload();await page.getByTestId('market-pulse-RELIANCE').click();
  await expect(page.getByTestId('chart-drawing-workspace').getByRole('button',{name:'Objects (1)'})).toBeVisible();
  expect(cloudReads).toBe(1);expect(cloudWrites).toBe(1);
  // Explicit save after reload reads the sorted backend document but does not
  // generate a redundant PUT. Opening the page itself made no cloud request.
  await tools.getByRole('button',{name:'Save cloud'}).click();
  await expect(tools.getByRole('status')).toContainText('Already saved in cloud at revision 1');
  expect(cloudReads).toBe(2);expect(cloudWrites).toBe(1);
  const original=(await stored())[0];
  await tools.getByLabel('Import drawing JSON file').setInputFiles({name:'wrong.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify({schema_version:1,scope:{...cloud.scope,instrument:'IN:BSE:RELIANCE'},drawings:[original]}))});
  await expect(tools.getByRole('status')).toContainText('wrong chart scope');expect(await stored()).toEqual([original]);
  await page.getByTestId('chart-drawing-workspace').getByRole('button',{name:'Objects (1)'}).click();
  await page.getByTestId('chart-drawing-workspace').getByRole('button',{name:'Horizontal level 1 · Locked'}).click();
  await page.getByRole('button',{name:'Unlock drawing'}).click();await page.getByRole('button',{name:'Delete drawing'}).click();
  expect(await stored()).toEqual([]);expect(cloudWrites).toBe(1);
  cloud.revision=2;await tools.getByRole('button',{name:'Save cloud'}).click();
  await expect(tools.getByRole('status')).toContainText('Cloud changed in another session');
  expect(await stored()).toEqual([]);expect(cloud.drawings).toEqual([original]);expect(cloudWrites).toBe(2);
  await tools.getByLabel('Import drawing JSON file').setInputFiles({name:'valid.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify({schema_version:1,scope:cloud.scope,drawings:[original]}))});
  await expect(tools.getByRole('status')).toContainText('Drawing JSON imported on this device');
  expect(await stored()).toEqual([original]);expect(cloudWrites).toBe(2);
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

for(const mobile of [false,true])test('native '+(mobile?'mobile short':'desktop long')+' position marks actual anchors and editable visual RR only',async({page})=>{
  test.setTimeout(60000);
  await page.setViewportSize(mobile?{width:390,height:844}:{width:1280,height:900});
  await page.addInitScript(()=>sessionStorage.setItem('algo_trading_api_token','fixture-owner'));
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  let mutationCount=0,cloudCalls=0;
  let cloud:any={schema_version:1,scope:{instrument:'IN:NSE:RELIANCE',basis:'provider_reported_ohlc@upstox',scope:'1D'},revision:0,drawings:[]};
  const bars=Array.from({length:24},(_,i)=>({time:'2026-12-'+String(i+1).padStart(2,'0'),open:100+i,high:104+i,low:98+i,close:102+i,volume:1000}));
  await page.route(url=>url.pathname.startsWith('/api/'),async r=>{
    const url=new URL(r.request().url()),path=url.pathname;
    if(r.request().method()!=='GET')mutationCount++;
    if(path.endsWith('/chart-drawings')){
      cloudCalls++;expect(r.request().headers().authorization).toBe('Bearer fixture-owner');
      if(r.request().method()==='PUT'){
        const payload=r.request().postDataJSON();expect(payload.base_revision).toBe(0);expect(payload.drawings[0].type).toBe(mobile?'short_position':'long_position');expect(payload.drawings[0].anchors).toHaveLength(3);
        cloud={...cloud,revision:1,drawings:payload.drawings};return r.fulfill({json:cloud});
      }
      return r.fulfill({json:cloud});
    }
    if(path.startsWith('/api/bars/'))return r.fulfill({json:{symbol:path.split('/').pop(),market:'IN',timeframe:'1d',provider:'upstox',feed_status:'DELAYED',market_open:false,bars,history:{...source,has_more:false}}});
    if(path.endsWith('/plan'))return r.fulfill({status:503,json:{detail:'No saved plan'}});
    if(path.endsWith('/quotes'))return r.fulfill({json:{}});
    if(path.endsWith('/quote-stream')||path.endsWith('/chart-stream'))return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"status","status":"MARKET_CLOSED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/');await page.getByTestId('market-pulse-RELIANCE').click();const modal=page.getByRole('dialog');
  await expect(modal.getByTestId('chart-ready')).toBeVisible();
  if(mobile){await page.evaluate(()=>{HTMLElement.prototype.requestFullscreen=function(){return Promise.reject(new Error('native fullscreen denied'));};});await modal.getByRole('button',{name:'Maximize chart'}).click();await modal.getByRole('button',{name:'Tools & data +'}).click();}
  const tools=modal.getByTestId('chart-drawing-workspace');
  const plot=modal.getByTestId('chart-ready').locator('canvas').filter({visible:true});
  const click=async(x:number,y:number)=>{const boxes=await plot.evaluateAll(cs=>cs.map(c=>{const r=c.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height};}));const b=boxes.sort((a,b)=>b.width*b.height-a.width*a.height)[0];await page.mouse.click(b.x+b.width*x,b.y+b.height*y);};
  await tools.getByRole('combobox',{name:'Drawing tool'}).selectOption(mobile?'short_position':'long_position');
  await click(.35,.4);await expect(tools.getByRole('status')).toContainText('Select stop candle and price.');
  await click(.52,mobile ? .25 : .58);await expect(tools.getByText('Select target candle and price (target candle after entry).')).toBeVisible();
  await click(.72,mobile ? .65 : .2);await expect(tools.getByTestId('drawing-risk-reward')).toContainText('R:R');
  await expect(tools.getByText('Visual planning only', {exact:false})).toBeVisible();
  const key=scopeKey({instrument:'IN:NSE:RELIANCE',basis:'provider_reported_ohlc@upstox',scope:'1D'});
  const stored=()=>page.evaluate(key=>JSON.parse(localStorage.getItem(key)??'[]'),key);
  expect((await stored())[0].anchors).toHaveLength(3);
  expect((await stored())[0].anchors.every((a:any)=>bars.some(b=>b.time===a.time))).toBeTruthy();
  await tools.getByRole('button',{name:'Edit drawing'}).click();
  await tools.getByLabel('Entry price').fill('100');await tools.getByLabel('Stop price').fill(mobile?'110':'90');await tools.getByLabel('Target price').fill(mobile?'80':'120');
  await tools.getByRole('button',{name:'Save edit'}).click();await expect(tools.getByTestId('drawing-risk-reward')).toContainText('R:R 2.00');
  await tools.getByRole('button',{name:'Lock drawing',exact:true}).click();await expect(tools.getByRole('button',{name:'Delete drawing'})).toBeDisabled();
  expect(mutationCount).toBe(0);expect(cloudCalls).toBe(0);
  await tools.getByRole('button',{name:'Save cloud'}).click();await expect(tools.getByRole('status')).toContainText('Cloud saved revision 1');
  expect(mutationCount).toBe(1);expect(cloudCalls).toBe(2);
  await tools.getByRole('button',{name:'Undo',exact:true}).click();await expect(tools.getByRole('button',{name:'Objects (1)'})).toBeVisible();expect((await stored())[0].locked).toBe(false);
  page.once('dialog',d=>d.accept());await tools.getByRole('button',{name:'Load cloud'}).click();await expect(tools.getByRole('status')).toContainText('Cloud document loaded at revision 1');
  expect((await stored())[0].locked).toBe(true);expect(mutationCount).toBe(1);expect(cloudCalls).toBe(3);
  if(mobile){const expanded=modal.getByRole('button',{name:/Tools & data/});await expect(expanded).toHaveAttribute('aria-expanded','true');await expanded.click();await expect(expanded).toHaveAttribute('aria-expanded','false');await expect(modal.getByTestId('chart-ready')).toBeVisible();}
});
