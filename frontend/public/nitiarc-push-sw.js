/* Notification-only service worker. Never intercept/cache private requests,
 * credentials, strategy data, or API responses. No execution functionality. */
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
const noticePath = id => '/settings?notice=' + id;
const validId = id => Number.isSafeInteger(id) && id > 0;

self.addEventListener('push', event => {
  let payload;
  try { payload = event.data?.json(); } catch { return; }
  if (!payload || payload.version !== 1 || !Number.isFinite(Date.parse(payload.expires_at)) ||
      Date.parse(payload.expires_at) <= Date.now()) return;
  if (payload.test === true && payload.paper_only !== true) {
    event.waitUntil(self.registration.showNotification('Nokku · Connection test', {
      body: 'App notification test only. No trading signal.',
      icon: '/icons/nitiarc-192.png?v=nokku-1', tag: 'nitiarc-connection-test', data: {test: true},
      renotify: false,
    }));
    return;
  }
  if (payload.paper_only !== true || !validId(payload.id)) return;
  // Stable tag replaces repeated delivery attempts for the same event.
  // No symbols, prices, balances or tokens exposed on the lock screen.
  event.waitUntil(self.registration.showNotification('Nokku · Paper update', {
    body: 'Open the workspace to review a recorded paper signal.',
    icon: '/icons/nitiarc-192.png?v=nokku-1',
    badge: '/icons/nitiarc-192.png?v=nokku-1',
    tag: 'nitiarc-paper-' + payload.id,
    data: {id: payload.id},
    renotify: false,
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const id = event.notification.data?.id;
  const isTest = event.notification.data?.test === true;
  if (!validId(id) && !isTest) return;
  const url = new URL(isTest ? '/settings' : noticePath(id), self.location.origin);
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    for (const client of windows) {
      if (new URL(client.url).origin === url.origin) {
        try { await client.navigate(url.href); await client.focus(); return; } catch { /* open a new window */ }
      }
    }
    await self.clients.openWindow(url.href);
  })());
});
