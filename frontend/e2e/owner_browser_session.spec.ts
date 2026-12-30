import { expect, test, type BrowserContext } from '@playwright/test';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';

// This suite deliberately runs a feature-enabled production bundle, not the
// default local/dev workspace or feature-OFF release build.
test.skip(process.env.NITI_OWNER_SESSION_E2E !== '1', 'Build with VITE_OWNER_BROWSER_SESSION=true; run with NITI_OWNER_SESSION_E2E=1.');
test.describe.configure({timeout:120_000});
const site='https://algo-trading-xi-opal.vercel.app';
const render='https://algo-trading-g9j5.onrender.com';
const owner='offline-fixture-owner-token';
const device='offline-opaque-device-cookie';
const grant='niti1.'+'a'.repeat(64)+'.1800000000.'+'b'.repeat(64);
const fixtureRule={id:'S01',name:'Remembered workspace fixture',description:'Offline fixture only',enabled:true,parameters:{},config_hash:'fixture',min_history_bars:70};

// Serve the compiled, production-mode frontend at a synthetic HTTPS origin.
// Browser routes are entirely mocked (including Render CORS); no production
// endpoints, owner credential, database, or provider are touched.
async function fixture(context:BrowserContext){
  const dir=path.resolve(process.cwd(),'dist');
  expect(existsSync(path.join(dir,'index.html')), 'Build frontend before running this production fixture').toBeTruthy();
  let active=false, restores=0, logins=0, locks=0;
  const authorized:string[]=[];
  await context.route(url=>url.origin===site,async r=>{
    const req=r.request(),u=new URL(req.url()),headers=await req.allHeaders();
    if(u.pathname.startsWith('/api/auth/session')){
      expect(req.method()).toBe('POST');
      expect(headers.origin).toBe(site);
      if(headers['sec-fetch-site']) expect(headers['sec-fetch-site']).toBe('same-origin');
      const common={'cache-control':'private,no-store'};
      if(u.pathname==='/api/auth/session'){
        logins++;expect(headers.authorization).toBe('Bearer '+owner);
        expect(req.postDataJSON()).toEqual({remember:true});active=true;
        return r.fulfill({headers:{...common,'set-cookie':`__Host-nitiarc_owner=${device}; Max-Age=604800; Path=/; Secure; HttpOnly; SameSite=Strict`},json:{status:'OK',access_token:grant,expires_in:600}});
      }
      if(u.pathname.endsWith('/restore')){
        restores++;
        return active && headers.cookie?.includes('__Host-nitiarc_owner='+device)
          ? r.fulfill({headers:common,json:{status:'OK',access_token:grant,expires_in:600}})
          : r.fulfill({status:401,headers:{...common,'set-cookie':'__Host-nitiarc_owner=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Strict'},json:{status:'LOCKED'}});
      }
      if(u.pathname.endsWith('/lock')){
        locks++;active=false;
        return r.fulfill({headers:{...common,'set-cookie':'__Host-nitiarc_owner=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Strict'},json:{status:'LOCKED'}});
      }
      throw new Error('Unexpected session path '+u.pathname);
    }
    const candidate=path.join(dir,u.pathname);
    const file=u.pathname.startsWith('/assets/') || u.pathname==='/nitiarc.svg' ? candidate : path.join(dir,'index.html');
    return r.fulfill({path:file,...(file.endsWith('index.html')?{headers:{
      'referrer-policy':'no-referrer',
      'content-security-policy':"script-src 'self'; object-src 'none'; frame-src https://www.tradingview-widget.com; frame-ancestors 'none'; base-uri 'self'",
    }}:{})});
  });
  await context.route(url=>url.origin===render,async r=>{
    const req=r.request(),u=new URL(req.url()),headers=await req.allHeaders();
    const cors={'access-control-allow-origin':site,'access-control-allow-headers':'authorization,content-type,accept','access-control-allow-methods':'GET,POST,PUT,DELETE,OPTIONS'};
    if(req.method()==='OPTIONS')return r.fulfill({status:204,headers:cors});
    expect(headers.authorization).toBe('Bearer '+grant);
    expect(headers.authorization).not.toContain(owner);
    expect(headers.cookie||'').not.toContain(device); // first-party cookie is never sent to Render
    authorized.push(u.pathname);
    if(!active)return r.fulfill({status:401,headers:cors,json:{detail:'Revoked session'}});
    if(u.pathname==='/api/stream')return r.fulfill({headers:cors,contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    if(u.pathname==='/api/lab/strategies')return r.fulfill({headers:cors,json:[fixtureRule]});
    return r.fulfill({headers:cors,json:[]});
  });
  await context.route(url=>url.origin!==site&&url.origin!==render,r=>r.abort());
  return {get logins(){return logins;},get restores(){return restores;},get locks(){return locks;},authorized,expire(){active=false;}};
}
test('mobile remembers cookie across closed and reopened page then lock revokes and survives reload',async({context,page})=>{
  await page.setViewportSize({width:390,height:844});
  const calls=await fixture(context);
  await page.goto(site+'/strategy-lab',{waitUntil:'domcontentloaded'});
  await expect(page.getByRole('heading',{name:'Private workspace access'})).toBeVisible();
  expect(calls.authorized).toEqual([]);
  await expect(page.getByRole('checkbox',{name:/Keep me signed in/})).toBeChecked();
  await page.getByLabel('API token').fill(owner);
  await page.getByRole('button',{name:'Unlock workspace'}).click();
  await expect(page.getByRole('heading',{name:fixtureRule.name})).toBeVisible();
  await expect.poll(()=>calls.authorized.includes('/api/stream')).toBeTruthy();
  const cookie=(await context.cookies(site)).find(c=>c.name==='__Host-nitiarc_owner');
  expect(cookie).toMatchObject({httpOnly:true,secure:true,sameSite:'Strict',path:'/'});
  expect(cookie!.expires).toBeGreaterThan(Date.now()/1000);
  expect(await page.evaluate(()=>[sessionStorage.getItem('algo_trading_api_token'),localStorage.getItem('algo_trading_api_token'),document.cookie])).toEqual([null,null,'']);
  await page.close();
  let reopened=await context.newPage();await reopened.setViewportSize({width:390,height:844});
  await reopened.goto(site+'/strategy-lab',{waitUntil:'domcontentloaded'});
  await expect(reopened.getByRole('heading',{name:fixtureRule.name})).toBeVisible();
  expect(calls.logins).toBe(1);
  await expect(reopened.getByLabel('API token')).toHaveCount(0);
  await expect(reopened.getByRole('button',{name:'Swing strategies',pressed:true})).toBeVisible();
  const more=reopened.getByRole('button',{name:'More workspace actions',exact:true});
  await expect(more).toBeVisible();await more.click({timeout:10000});
  await expect(more).toHaveAttribute('aria-expanded','true',{timeout:10000});
  const menu=reopened.getByRole('region',{name:'Workspace actions'});
  await expect(menu).toBeVisible();
  await menu.getByRole('button',{name:'Lock workspace',exact:true}).click({timeout:10000});
  await expect(reopened.getByRole('heading',{name:'Private workspace access'})).toBeVisible();
  await expect.poll(()=>calls.locks).toBe(1);
  await expect.poll(async()=> (await context.cookies(site)).filter(c=>c.name==='__Host-nitiarc_owner').length).toBe(0);
  await reopened.close();
  reopened=await context.newPage();
  await reopened.goto(site+'/strategy-lab',{waitUntil:'domcontentloaded'});
  await expect(reopened.getByRole('heading',{name:'Private workspace access'})).toBeVisible();
  expect(calls.logins).toBe(1);
});
test('expired remembered cookie prompts for token without mounting private pages',async({context,page})=>{
  const calls=await fixture(context);
  await page.goto(site+'/strategy-lab',{waitUntil:'domcontentloaded'});
  await expect(page.getByLabel('API token')).toBeVisible();
  await page.getByLabel('API token').fill(owner);
  await page.getByRole('button',{name:'Unlock workspace'}).click();
  await expect(page.getByRole('heading',{name:fixtureRule.name})).toBeVisible();
  await page.close();
  calls.expire();
  const reopened=await context.newPage();const before=calls.authorized.length;
  await reopened.goto(site+'/strategy-lab',{waitUntil:'domcontentloaded'});
  await expect(reopened.getByLabel('API token')).toBeVisible();
  expect(calls.authorized.length).toBe(before);
  await expect(reopened.getByRole('heading',{name:fixtureRule.name})).toHaveCount(0);
});
