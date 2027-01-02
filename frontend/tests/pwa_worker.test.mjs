import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { test } from 'node:test';
import assert from 'node:assert/strict';

function fixture() {
  const handlers = new Map(), displayed = [], opened = [];
  const self = {
    location: {origin: 'https://fixture.example'},
    addEventListener: (name, fn) => handlers.set(name, fn),
    registration: {showNotification: async (title, options) => displayed.push({title, options})},
    clients: {matchAll: async () => [], openWindow: async url => opened.push(url)},
    skipWaiting: () => {},
  };
  runInNewContext(readFileSync(new URL('../public/nitiarc-push-sw.js', import.meta.url), 'utf8'), {self, URL});
  const push = async payload => {
    let work; handlers.get('push')({data:{json:()=>payload},waitUntil:p=>work=p});
    await work;
  };
  const click = async data => {
    let work; handlers.get('notificationclick')({notification:{data,close(){}},waitUntil:p=>work=p});
    await work;
  };
  return {handlers, displayed, opened, push, click};
}

test('worker never caches private API; rejects nonpaper, bad IDs and expired events', async () => {
  const w = fixture();
  assert.equal(w.handlers.has('fetch'),false);
  const expiry = new Date(Date.now()+5000).toISOString();
  await w.push({version:1,id:7,expires_at:expiry,paper_only:false});
  await w.push({version:1,id:'https://evil.example',expires_at:expiry,paper_only:true});
  await w.push({version:1,id:7,expires_at:new Date(Date.now()-1).toISOString(),paper_only:true});
  assert.equal(w.displayed.length,0);
});

test('stable event tag, private payload and exact notice click path', async () => {
  const w=fixture(), payload={version:1,id:42,paper_only:true,expires_at:new Date(Date.now()+5000).toISOString(),symbol:'SECRET'};
  await w.push(payload); await w.push(payload);
  assert.equal(w.displayed.length,2); // OS replaces equal tags, not test harness
  assert.equal(w.displayed[0].options.tag,w.displayed[1].options.tag);
  assert.equal(w.displayed[0].options.tag,'nitiarc-paper-42');
  assert.equal(w.displayed[0].title,'Nokku · Paper update');
  assert.equal(w.displayed[0].options.icon,'/icons/nitiarc-192.png?v=nokku-1');
  assert.equal(JSON.stringify(w.displayed).includes('SECRET'),false);
  await w.click(w.displayed[0].options.data);
  assert.equal(w.opened[0],'https://fixture.example/settings?notice=42');
  await w.click({id:'https://evil.example'});
  assert.equal(w.opened.length,1);
});

test('explicit connection test is visibly not a paper trade', async () => {
  const w=fixture();
  await w.push({version:1,test:true,expires_at:new Date(Date.now()+5000).toISOString()});
  assert.equal(w.displayed[0].title,'Nokku · Connection test');
  assert.match(w.displayed[0].options.body,/No trading signal/);
  await w.click(w.displayed[0].options.data);
  assert.equal(w.opened[0],'https://fixture.example/settings');
});
