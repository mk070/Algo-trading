import {expect,test,type Page} from '@playwright/test';
const fixtureRule={id:'S01',name:'Brand fixture rule',description:'Synthetic frontend fixture only',enabled:true,parameters:{},config_hash:'fixture',min_history_bars:70};
async function fixture(page:Page){
  const calls:{path:string;method:string;authorization?:string}[]=[];
  await page.addInitScript(()=>{sessionStorage.setItem('algo_trading_workspace_locked','1');});
  await page.route(url=>!['localhost','127.0.0.1'].includes(url.hostname),r=>r.abort());
  await page.route(url=>url.pathname.startsWith('/api/'),r=>{
    const req=r.request(),path=new URL(req.url()).pathname;
    calls.push({path,method:req.method(),authorization:req.headers().authorization});
    if(req.headers().authorization!=='Bearer fixture-nitiarc-owner')return r.fulfill({status:401,json:{detail:'Fixture owner required'}});
    if(path==='/api/lab/strategies')return r.fulfill({json:[fixtureRule]});
    if(path==='/api/stream')return r.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    if(path==='/api/regime')return r.fulfill({json:{market:'IN',status:'UNKNOWN',index_symbol:'NIFTY50',last_close:0,allows_entries:false,detail:'Fixture'}});
    return r.fulfill({json:[]});
  });
  return calls;
}
async function noOverflow(page:Page){expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBeTruthy();}
async function checkMark(mark:ReturnType<Page['getByTestId']>){
  await expect(mark).toBeVisible();
  await expect.poll(()=>mark.evaluate((node:HTMLImageElement)=>node.complete&&node.naturalWidth>0&&node.naturalHeight>0)).toBeTruthy();
}
test('Nokku original vector favicon and wordmark on private desktop login and authenticated shell',async({page},info)=>{
  await page.setViewportSize({width:1440,height:900});const calls=await fixture(page);
  await page.goto('/strategy-lab');await expect(page).toHaveTitle('Nokku | Algo Trading Workspace');
  const form=page.locator('form');await expect(form.getByRole('heading',{name:'Private workspace access'})).toBeVisible();
  await expect(form.getByTestId('nitiarc-wordmark')).toHaveText('Nokku');await checkMark(form.getByTestId('nitiarc-mark'));
  await expect(page.locator('link[rel="icon"]')).toHaveAttribute('href','/nitiarc.svg?v=nokku-1');
  const svg=await page.request.get('/nitiarc.svg');expect(svg.status()).toBe(200);expect(svg.headers()['content-type']).toContain('image/svg+xml');const markup=await svg.text();expect(markup).toContain('<title id="title">Nokku</title>');expect(markup).not.toMatch(/<script|<image|https?:\/\/(?!www\.w3\.org\/2000\/svg)/i);
  expect(calls).toEqual([]);await noOverflow(page);await page.screenshot({path:info.outputPath('nitiarc-desktop-login.png')});
  await form.getByLabel('API token').fill('fixture-nitiarc-owner');await form.getByRole('button',{name:'Unlock workspace'}).click();
  await expect(page.getByRole('heading',{name:fixtureRule.name,exact:true})).toBeVisible();const sidebar=page.getByRole('complementary').filter({has:page.getByRole('navigation',{name:'Trading workflows'})});
  await expect(sidebar.getByTestId('nitiarc-wordmark')).toHaveText('Nokku');await checkMark(sidebar.getByTestId('nitiarc-mark'));
  await expect(sidebar.getByText('Algo Trading Workspace',{exact:true})).toBeVisible();
  expect(calls.every(c=>c.authorization==='Bearer fixture-nitiarc-owner'&&['GET','HEAD'].includes(c.method))).toBeTruthy();
  await expect(page.getByText('OpenStock Terminal',{exact:true})).toHaveCount(0);await expect(page.getByText('SWING INTEL',{exact:true})).toHaveCount(0);
  await page.screenshot({path:info.outputPath('nitiarc-desktop-shell.png')});
  await page.getByRole('button',{name:'Lock workspace'}).click();await expect(form.getByRole('heading',{name:'Private workspace access'})).toBeVisible();await checkMark(form.getByTestId('nitiarc-mark'));
  expect(await page.evaluate(()=>sessionStorage.getItem('algo_trading_api_token'))).toBeNull();
});
test('mobile brand mark remains visible, drawer wordmark and login fit narrow and landscape screens',async({page},info)=>{
  await page.setViewportSize({width:390,height:844});await fixture(page);await page.goto('/strategy-lab');
  const form=page.locator('form');await checkMark(form.getByTestId('nitiarc-mark'));await expect(form.getByRole('heading',{name:'Private workspace access'})).toBeVisible();await noOverflow(page);
  await page.screenshot({path:info.outputPath('nitiarc-mobile-login.png')});
  for(const size of [{width:320,height:568},{width:844,height:390}]){
    await page.setViewportSize(size);await noOverflow(page);await expect(form.getByLabel('API token')).toBeVisible();const button=form.getByRole('button',{name:'Unlock workspace'});await expect(button).toBeInViewport();await expect(form.getByTestId('nitiarc-mark')).toBeInViewport();expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
  await page.setViewportSize({width:320,height:700});await form.getByLabel('API token').fill('fixture-nitiarc-owner');await form.getByRole('button',{name:'Unlock workspace'}).click();
  await expect(page.getByRole('heading',{name:fixtureRule.name,exact:true})).toBeVisible();const header=page.locator('header').first();
  for(const width of [320,390,768]){
    await page.setViewportSize({width,height:800});await checkMark(header.getByTestId('nitiarc-mark'));if(width>=390){await expect(header.getByTestId('nitiarc-mobile-wordmark')).toBeVisible();await expect(header.getByTestId('nitiarc-mobile-wordmark')).toHaveText('Nokku');}else await expect(header.getByTestId('nitiarc-mobile-wordmark')).toBeHidden();await noOverflow(page);
    for(const button of [header.getByRole('button',{name:'Toggle Navigation Drawer'}),header.getByRole('button',{name:'Search stocks',exact:true}),header.getByRole('button',{name:'India',exact:true}),header.getByRole('button',{name:'United States',exact:true}),header.getByRole('button',{name:/^Market status:/}),header.getByRole('button',{name:'More workspace actions'})]){
      await expect(button).toBeVisible();const b=(await button.boundingBox())!;expect(b.x).toBeGreaterThanOrEqual(0);expect(b.x+b.width).toBeLessThanOrEqual(width+1);expect(b.height).toBeGreaterThanOrEqual(44);
    }
  }
  await page.setViewportSize({width:390,height:844});await header.getByRole('button',{name:'Toggle Navigation Drawer'}).click();const drawer=page.getByRole('dialog',{name:'Trading navigation'});
  await expect(drawer.getByTestId('nitiarc-wordmark')).toHaveText('Nokku');await checkMark(drawer.getByTestId('nitiarc-mark'));await page.screenshot({path:info.outputPath('nitiarc-mobile-navigation.png')});
  await drawer.getByRole('link',{name:'F&O strategies',exact:true}).click();await expect(page).toHaveURL(/market=fno/);await expect(drawer).toHaveCount(0);await checkMark(header.getByTestId('nitiarc-mark'));await noOverflow(page);
  await page.screenshot({path:info.outputPath('nitiarc-mobile-shell.png')});
});
