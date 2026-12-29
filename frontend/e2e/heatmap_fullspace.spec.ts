import { expect, test, type Page } from '@playwright/test';

function fixtureStocks(sector: string, count: number, missing = 0) {
  const examples = ['CUMMINSIND', 'MAXHEALTH', 'DRREDDY', 'COFORGE'];
  const stocks = Array.from({length: count + missing}, (_, i) => {
    const known = i < count;
    const symbol = sector === 'General' && i < examples.length ? examples[i] : sector.replace(/\s/g, '') + i;
    const changePct = known ? (i % 4 === 0 ? 3.02 : i % 4 === 1 ? -2.31 : i % 4 === 2 ? .32 : 0) : null;
    return { symbol, name: symbol + ' fixture company', sector, price: known ? 1234.56 : null, change: known ? 1 : null, change_pct: changePct, volume: null,
      freshness: known ? 'HISTORICAL' : 'UNAVAILABLE', is_realtime: false,
      quote_source: known ? 'fixture' : null, exchange_ts: null, data_session: known ? '2026-12-28' : null, observation_type: known ? 'DAILY_CLOSE' : null };
  });
  return {name: sector, count: stocks.length, known_changes: count, average_change_pct: count ? .25 : null, stocks};
}

async function setup(page:Page, sectors:ReturnType<typeof fixtureStocks>[]) {
  const requests: string[] = [];
  await page.route(u=>!['localhost','127.0.0.1'].includes(u.hostname),r=>{
    const u=new URL(r.request().url());
    if(u.hostname==='www.tradingview-widget.com'&&u.pathname==='/embed-widget/stock-heatmap/')
      return r.fulfill({contentType:'text/html',body:'<p>Isolated provider reference fixture</p>'});
    return r.abort();
  });
  await page.route(u=>u.pathname.startsWith('/api/'),r=>{
    const u=new URL(r.request().url());
    if(u.pathname==='/api/heatmap'){
      const market=u.searchParams.get('market')||'IN';requests.push(market);
      const stocks=sectors.flatMap(s=>s.stocks);
      const known=stocks.filter(s=>s.change_pct!=null);
      return r.fulfill({json:{market,timestamp:'2026-12-28T12:00:00Z',market_session_open:false,snapshot_kind:'COMPLETED_SESSION_HISTORY',snapshot_session:'2026-12-28',total_stocks:stocks.length,known_changes:known.length,fresh_changes:0,unavailable:stocks.length-known.length,advancing:known.filter(s=>s.change_pct!>0).length,declining:known.filter(s=>s.change_pct!<0).length,unchanged:known.filter(s=>s.change_pct===0).length,sectors}});
    }
    if(u.pathname==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    return r.fulfill({json:[]});
  });
  await page.goto('/heatmap');
  return requests;
}

test('NSE single sector expands across the entire desktop and mobile heatmap', async ({page},info)=>{
  await page.setViewportSize({width:1611,height:938});
  await setup(page,[fixtureStocks('General',69,2536)]);
  const map=page.getByLabel('NSE visual sector heatmap');
  const sector=map.getByRole('region',{name:'Unclassified',exact:true});
  await expect(sector.locator('article')).toHaveCount(69);
  const layout=await map.evaluate(el=>{
    const rect=el.getBoundingClientRect();const section=el.querySelector('section')!;
    const sr=section.getBoundingClientRect(), tiles=[...section.querySelectorAll('article')].map(t=>t.getBoundingClientRect());
    return {map:rect.width,sector:sr.width,firstRow:tiles.filter(t=>Math.abs(t.top-tiles[0].top)<1).length,tileHeight:tiles[0].height,first:tiles[0].top,last:Math.max(...tiles.map(t=>t.bottom)),tileRight:Math.max(...tiles.map(t=>t.right)),sectionRight:sr.right,overflow:document.documentElement.scrollWidth>innerWidth+1};
  });
  expect(layout.sector).toBeGreaterThan(layout.map*.98);
  expect(layout.firstRow).toBeGreaterThanOrEqual(8);
  expect(layout.tileHeight).toBeLessThan(130);
  expect(layout.sectionRight-layout.tileRight).toBeLessThan(8);
  expect(layout.overflow).toBe(false);
  await expect(map).toContainText('Completed-session close');
  await expect(map).toContainText('fixture');
  await expect(page.getByText('Showing comparable day moves only. 2,536 unavailable moves are hidden.')).toBeVisible();
  console.log('Desktop 1611Ã—938 fixture measurements:',JSON.stringify(layout));
  await page.screenshot({path:info.outputPath('heatmap-full-width-desktop.png')});
  await page.setViewportSize({width:390,height:844});
  const mobile=await sector.evaluate(el=>{
    const r=el.getBoundingClientRect();const tiles=[...el.querySelectorAll('article')].map(t=>t.getBoundingClientRect());
    return {sector:r.width,firstRow:tiles.filter(t=>Math.abs(t.top-tiles[0].top)<1).length,tileRight:Math.max(...tiles.map(t=>t.right)),sectionRight:r.right,overflow:document.documentElement.scrollWidth>innerWidth+1};
  });
  expect(mobile.overflow).toBe(false);
  await expect(page.getByRole('combobox',{name:'Sector'})).not.toBeVisible();
  await page.getByRole('button',{name:'Show heatmap filters'}).click();
  await expect(page.getByRole('combobox',{name:'Sector'})).toBeVisible();
  await page.getByRole('combobox',{name:'Sort day move'}).selectOption('ASC');
  await page.getByRole('combobox',{name:'Sort day move'}).selectOption('ACTIVITY');
  await page.getByRole('button',{name:'Hide heatmap filters'}).click();
  expect(mobile.sectionRight-mobile.tileRight).toBeLessThan(8);
  await expect(page.getByRole('button',{name:'Open chart CUMMINSIND',exact:true})).toBeVisible();
  console.log('Mobile 390Ã—844 fixture measurements:',JSON.stringify(mobile));
  await page.screenshot({path:info.outputPath('heatmap-full-width-mobile.png')});
});

test('multiple sectors pair compactly and filtering still fills the row; BSE and US provider widgets remain',async({page},info)=>{
  await page.setViewportSize({width:1500,height:950});
  const requests=await setup(page,[fixtureStocks('Finance',20),fixtureStocks('Energy',4),fixtureStocks('Technology',5),fixtureStocks('Health',3)]);
  const map=page.getByLabel('NSE visual sector heatmap');
  await expect(map.getByRole('region',{name:'Health',exact:true})).toBeVisible();
  const dimensions=await map.evaluate(el=>({w:el.getBoundingClientRect().width,sections:[...el.querySelectorAll('section')].map(s=>({w:s.getBoundingClientRect().width,y:s.getBoundingClientRect().y}))}));
  expect(dimensions.sections[0].w).toBeGreaterThan(dimensions.w*.98);
  expect(dimensions.sections[1].w).toBeLessThan(dimensions.w*.6);
  expect(dimensions.sections[1].y).toBe(dimensions.sections[2].y);
  expect(dimensions.sections[3].w).toBeGreaterThan(dimensions.w*.98);
  await page.screenshot({path:info.outputPath('heatmap-multiple-sectors-desktop.png')});
  await page.getByRole('combobox',{name:'Sector'}).selectOption('Energy');
  await expect(map.getByRole('region')).toHaveCount(1);
  expect(await map.getByRole('region').evaluate(el=>el.getBoundingClientRect().width)).toBeGreaterThan(dimensions.w*.98);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
  const header=page.locator('header').filter({has:page.getByRole('heading',{name:'Market Sector Heatmap'})});
  const before=requests.length;
  await header.getByRole('button',{name:'BSE Sensex',exact:true}).click();
  const bse=page.getByTitle('BSE Sensex interactive stock heatmap');
  await expect(bse).toBeVisible();
  await expect(bse).toHaveAttribute('sandbox','allow-scripts allow-popups allow-popups-to-escape-sandbox');
  expect(requests.length).toBe(before);
  await header.getByRole('button',{name:'United States',exact:true}).click();
  await expect(page.getByTitle('US S&P 500 interactive stock heatmap')).toBeVisible();
  await expect(page.getByLabel('US broker-data sector heatmap')).toBeVisible();
  await expect.poll(()=>requests.includes('US')).toBe(true);
  console.log('Multiple sector fixture measurements:',JSON.stringify(dimensions));
});
