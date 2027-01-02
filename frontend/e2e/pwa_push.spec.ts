import { expect, test } from '@playwright/test';

const owner = 'fixture-pwa-owner';
const key = 'BAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA';
const endpoint = 'https://web.push.apple.com/fixture';

test('installable manifest, actual worker registration, opt-in and exact inbox notice', async ({page}) => {
  let registered = false;
  const mutations: string[] = [];
  await page.setViewportSize({width: 390, height: 844});
  await page.addInitScript(({owner,key,endpoint}) => {
    sessionStorage.setItem('algo_trading_workspace_locked', '1');
    sessionStorage.setItem('algo_trading_api_token', owner);
    let subscribed = false;
    (window as any).permissionRequests = 0;
    if (!('PushManager' in window)) Object.defineProperty(window, 'PushManager', {value: function(){}, configurable: true});
    if (!('Notification' in window)) Object.defineProperty(window, 'Notification', {value: {}, configurable: true});
    Object.defineProperty(Notification, 'permission', {get: () => 'default', configurable: true});
    Object.defineProperty(Notification, 'requestPermission', {value: async () => {
      (window as any).permissionRequests++; return 'granted';
    }, configurable: true});
    const fake = {
      endpoint, options: {applicationServerKey: Uint8Array.from(atob(key.replace(/-/g,'+').replace(/_/g,'/').padEnd(Math.ceil(key.length/4)*4,'=')), c=>c.charCodeAt(0)).buffer},
      toJSON: () => ({endpoint, keys:{p256dh:'fixture-key',auth:'fixture-auth'}}),
      unsubscribe: async () => { subscribed = false; return true; },
    };
    Object.defineProperty(ServiceWorkerRegistration.prototype, 'pushManager', {get: () => ({
      getSubscription: async () => subscribed ? fake : null,
      subscribe: async () => { subscribed = true; return fake; },
    }), configurable: true});
  }, {owner,key,endpoint});
  await page.route(url => !['localhost', '127.0.0.1'].includes(url.hostname), route => route.abort());
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if(req.headers().authorization !== 'Bearer '+owner) return route.fulfill({status:401,json:{detail:'Fixture owner required'}});
    if(path==='/api/push/status') return route.fulfill({json:{configured:true,paper_alerts:true,delivery_ready:true,public_key:key,device_count:registered?1:0,device_limit:8,paper_only:true,worker:'backend_awake'}});
    if(path==='/api/push/inbox') return route.fulfill({json:{items:[{id:7,title:'Watch only',symbol:'FIXTURE',body:'Recorded paper setup, no live order',created_at:'2026-12-30T11:30:00Z',path:'/paper-trading',paper_only:true}]}});
    if(path==='/api/push/subscription/status') return route.fulfill({json:{registered}});
    if(path==='/api/push/subscription' && req.method()==='PUT'){
      expect(req.postDataJSON()).toEqual({endpoint,p256dh:'fixture-key',auth:'fixture-auth'});
      mutations.push('register'); registered=true;
      return route.fulfill({json:{registered}});
    }
    if(path==='/api/push/subscription/test'){
      mutations.push('test'); return route.fulfill({json:{accepted:true,test_only:true}});
    }
    if(path==='/api/push/unsubscribe'){
      mutations.push('unsubscribe'); registered=false; return route.fulfill({json:{registered}});
    }
    if(path==='/api/settings/signal-delivery') return route.fulfill({json:{paper_alerts:true,swing_effective:true,fno_effective:true,swing_monitoring_enabled:true,fno_monitoring_enabled:true,live_signals:false,live_locked:true,live_reason:'not verified'}});
    if(path==='/api/stream') return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"CONNECTED"}\n\n'});
    if(req.method()!=='GET') throw new Error('Unexpected mutation: '+path);
    return route.fulfill({json:{}});
  });
  await page.goto('/settings?notice=7');
  const card = page.getByRole('region',{name:'App notifications'});
  await expect(card).toBeVisible();
  await expect(card.getByText('Recorded paper setup, no live order')).toBeVisible();
  await expect(card.getByRole('link',{name:'Open paper performance'})).toHaveAttribute('href','/paper-trading');
  await expect(await page.evaluate(()=> (window as any).permissionRequests)).toBe(0);
  const manifest = await page.evaluate(async()=> (await fetch('/manifest.webmanifest')).json());
  expect(manifest.display).toBe('standalone');
  expect(manifest).toMatchObject({id:'/',scope:'/',start_url:'/',name:'Nokku | Algo Trading Workspace',short_name:'Nokku'});
  await expect(page.locator('meta[name="apple-mobile-web-app-title"]')).toHaveAttribute('content','Nokku');
  const appleIcon = await page.locator('link[rel="apple-touch-icon"]').getAttribute('href');
  expect(appleIcon).toBe('/icons/nitiarc-180.png?v=nokku-1');
  for(const [src,size] of [[appleIcon!,180],...manifest.icons.map((x:any)=>[x.src,Number(x.sizes.split('x')[0])])] as [string,number][]){
    expect(src).toContain('?v=nokku-1');
    const response=await page.request.get(src);
    expect(response.ok()).toBeTruthy();
    expect(response.headers()['content-type']).toContain('image/png');
    const png=await response.body();
    expect(png.subarray(0,8).toString('hex')).toBe('89504e470d0a1a0a');
    expect(png.readUInt32BE(16)).toBe(size);
    expect(png.readUInt32BE(20)).toBe(size);
  }
  expect(manifest.icons.map((x:any)=>x.sizes)).toContain('512x512');
  const worker = await page.evaluate(async()=> (await navigator.serviceWorker.ready).active?.scriptURL);
  expect(worker).toContain('/nitiarc-push-sw.js');
  const enable = card.getByRole('button',{name:'Enable this device'});
  await expect(enable).toBeEnabled();
  expect((await enable.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await enable.click();
  await expect(card.getByText('Device connected')).toBeVisible();
  expect(await page.evaluate(()=> (window as any).permissionRequests)).toBe(1);
  await card.getByRole('button',{name:'Test this device'}).click();
  await expect(card.getByText('Push service accepted the test.',{exact:false})).toBeVisible();
  await expect(card.getByRole('button',{name:/Test again in/})).toBeDisabled();
  await expect(card.getByText('Manual test cooldown only · paper alerts continue.')).toBeVisible();
  await card.getByRole('button',{name:'Disable this device'}).click();
  await expect(enable).toBeVisible();
  expect(mutations).toEqual(['register','test','unsubscribe']);
  await expect(page.getByRole('switch',{name:'Real-money signals'})).toBeDisabled();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBeTruthy();
});

test('iOS browser shows Home Screen instruction and no prompt', async ({page}) => {
  await page.addInitScript(()=>{
    sessionStorage.setItem('algo_trading_workspace_locked','1');
    sessionStorage.setItem('algo_trading_api_token','fixture-pwa-owner');
    Object.defineProperty(navigator,'userAgent',{get:()=> 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)'});
    Object.defineProperty(navigator,'standalone',{get:()=>false});
  });
  await page.route(url=>url.pathname.startsWith('/api/'),route=>route.fulfill({json:{}}));
  await page.goto('/settings');
  await expect(page.getByText('On iPhone/iPad:',{exact:false})).toBeVisible();
  await expect(page.getByRole('button',{name:'Enable this device'})).toBeDisabled();
  await page.setViewportSize({width:320,height:720});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBeTruthy();
});
