import React, { useEffect, useState } from 'react';
import { Bell, BellOff, ExternalLink, RefreshCw } from 'lucide-react';
import { Link, useLocation } from 'react-router-dom';
import { API_BASE, fetchJson } from '../api/client';

interface Status {
  configured: boolean;
  paper_alerts: boolean;
  delivery_ready: boolean;
  public_key: string | null;
  device_count: number;
  device_limit: number;
  paper_only: true;
  worker: 'signed_hosted' | 'backend_awake';
}
interface Notice {
  id: number; title: string; symbol: string | null; body: string;
  path: '/paper-trading' | '/fno-signals'; created_at: string; paper_only: true;
}

const pushApi = <T,>(route: string, method = 'GET', body?: unknown) =>
  fetchJson<T>(`${API_BASE}/push/${route}`, {method, cache: 'no-store',
    ...(body === undefined ? {} : {headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})});
const applicationKey = (key: string) => Uint8Array.from(atob(key.replace(/-/g, '+').replace(/_/g, '/')
  .replace(/=+$/, '').padEnd(Math.ceil(key.replace(/=+$/, '').length / 4) * 4, '=')), c => c.charCodeAt(0));
const isIOS = () => /iPhone|iPad|iPod/i.test(navigator.userAgent) ||
  (/Macintosh/i.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
const isInstalled = () => window.matchMedia('(display-mode: standalone)').matches ||
  (navigator as Navigator & {standalone?: boolean}).standalone === true;

export const PushNotificationsCard: React.FC = () => {
  const location = useLocation();
  const noticeParam = new URLSearchParams(location.search).get('notice');
  const noticeId = noticeParam && /^\d{1,15}$/.test(noticeParam) ? Number(noticeParam) : null;
  const [status, setStatus] = useState<Status | null>(null);
  const [items, setItems] = useState<Notice[]>([]);
  const [reg, setReg] = useState<ServiceWorkerRegistration | null>(null);
  const [device, setDevice] = useState<PushSubscription | null>(null);
  const [registered, setRegistered] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [testFeedback, setTestFeedback] = useState('');
  const [testCooldownUntil, setTestCooldownUntil] = useState(0);
  const [testWaitSeconds, setTestWaitSeconds] = useState(0);
  useEffect(() => {
    const remaining = () => Math.max(0, Math.ceil((testCooldownUntil-Date.now())/1000));
    setTestWaitSeconds(remaining());
    if (!remaining()) return;
    const timer = window.setInterval(() => {
      const seconds = remaining();
      setTestWaitSeconds(seconds);
      if (!seconds) window.clearInterval(timer);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [testCooldownUntil]);
  const [expanded, setExpanded] = useState<number | null>(noticeId);
  const installed = isInstalled();
  const needsInstall = isIOS() && !installed;
  const supported = window.isSecureContext && 'serviceWorker' in navigator &&
    'PushManager' in window && 'Notification' in window;
  const permissionDenied = supported && Notification.permission === 'denied';

  const refreshInbox = async () => {
    const query = noticeId && Number.isSafeInteger(noticeId) ? '?notice=' + noticeId : '';
    const data = await pushApi<{items: Notice[]}>(`inbox${query}`);
    setItems(Array.isArray(data.items) ? data.items.filter(i => i.paper_only === true) : []);
  };

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const value = await pushApi<Status>('status');
        if (cancelled) return;
        setStatus(value);
        if (value.configured) await refreshInbox();
        if (!supported || needsInstall) return;
        // Installation itself is silent; the permission request is only in the
        // user's direct Enable button handler. Bound wait rather than hang.
        await navigator.serviceWorker.register('/nitiarc-push-sw.js', {scope: '/'});
        const ready = await Promise.race([
          navigator.serviceWorker.ready,
          new Promise<never>((_, reject) => setTimeout(() => reject(new Error('worker timeout')), 8000)),
        ]);
        if (cancelled) return;
        setReg(ready);
        const sub = await ready.pushManager.getSubscription();
        if (cancelled) return;
        setDevice(sub);
        if (sub && value.configured) {
          const result = await pushApi<{registered: boolean}>('subscription/status', 'POST', {endpoint: sub.endpoint});
          if (!cancelled) setRegistered(result.registered === true);
        }
      } catch { if (!cancelled) setError('Notification status unavailable. No permission or delivery changed.'); }
    };
    void load();
    return () => { cancelled = true; };
    // Same component may receive a different exact notification deep link.
  }, [location.search]);

  useEffect(() => {
    if (!noticeId) return;
    setExpanded(noticeId);
    if (items.some(i => i.id === noticeId)) {
      document.getElementById('push-notice-' + noticeId)?.scrollIntoView({block: 'center'});
    }
  }, [noticeId, items]);

  const enable = async () => {
    if (busy || !status?.configured || !status.public_key || !reg || !supported || needsInstall) return;
    setBusy(true);
    setError('');
    let sub: PushSubscription | null = null;
    let newlySubscribed = false;
    try {
      // Safari requires explicit user interaction. Do not await a network call
      // before this permission prompt.
      if (await Notification.requestPermission() !== 'granted') {
        setError('Permission not granted. You can enable it in device/browser settings.');
        return;
      }
      sub = await reg.pushManager.getSubscription();
      const key = applicationKey(status.public_key);
      if (sub?.options.applicationServerKey) {
        const old = new Uint8Array(sub.options.applicationServerKey);
        if (old.length !== key.length || !old.every((value, i) => value === key[i])) {
          setError('Device subscription uses an older key. Disable this device, then enable again.');
          return;
        }
      }
      if (!sub) {
        sub = await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: key});
        newlySubscribed = true;
      }
      const keys = sub.toJSON().keys;
      if (!keys?.p256dh || !keys.auth) throw new Error('keys unavailable');
      const result = await pushApi<{registered: boolean}>('subscription', 'PUT',
        {endpoint: sub.endpoint, p256dh: keys.p256dh, auth: keys.auth});
      if (!result.registered) throw new Error('registration unavailable');
      setDevice(sub);
      setRegistered(true);
      setStatus(await pushApi<Status>('status'));
    } catch {
      // A browser-only subscription is not proof of server registration.
      if (newlySubscribed && sub) {
        try { await sub.unsubscribe(); } catch { /* no claim of successful cleanup */ }
      }
      setDevice(await reg.pushManager.getSubscription().catch(() => null));
      setRegistered(false);
      setError('Registration not confirmed. No delivery guarantee; try again.');
    } finally { setBusy(false); }
  };

  const disable = async () => {
    if (!device || busy) return;
    setBusy(true); setError('');
    try {
      await pushApi('unsubscribe', 'POST', {endpoint: device.endpoint});
      await device.unsubscribe();
      setDevice(null); setRegistered(false); setTestCooldownUntil(0); setTestWaitSeconds(0);
      setStatus(await pushApi<Status>('status'));
    } catch {
      // Locally unsubscribe even if the server is offline, so new deliveries
      // cannot reach this device. Server cleanup is confirmed only by retry/410.
      try { await device.unsubscribe(); } catch { /* retain state if unsure */ }
      const current = await reg?.pushManager.getSubscription().catch(() => device) ?? null;
      setDevice(current); setRegistered(false);
      setError('Server or browser cleanup not fully confirmed. Disabled locally only if subscription was removed.');
    } finally { setBusy(false); }
  };

  const testDevice = async () => {
    if (!device || !registered || busy || !status?.delivery_ready || testWaitSeconds > 0) return;
    setBusy(true); setTestFeedback('');
    try {
      const result = await pushApi<{accepted: boolean; test_only: true}>('subscription/test', 'POST', {endpoint: device.endpoint});
      setTestCooldownUntil(Date.now() + 300000);
      setTestFeedback(result.accepted ? 'Push service accepted the test. Confirm it appeared on this device.' : 'Test delivery not confirmed.');
    } catch (e) {
      const cooldown = e instanceof Error && /^TEST_COOLDOWN:(\d{1,3})$/.exec(e.message);
      if (cooldown) {
        const seconds = Math.max(1, Math.min(300, Number(cooldown[1])));
        setTestCooldownUntil(Date.now()+seconds*1000);
        setTestFeedback('Manual test cooldown active. Paper signal notifications are unaffected.');
      } else {
        setTestFeedback('Test unavailable. Check delivery and device registration.');
      }
    }
    finally { setBusy(false); }
  };

  return <section aria-label="App notifications" className="rounded-xl border border-slate-800 bg-slate-900 p-4 sm:p-5 space-y-3">
    <div className="flex items-center gap-2 flex-wrap">
      <Bell className="w-5 h-5 text-emerald-400" />
      <h2 className="font-bold text-white flex-1">App notifications</h2>
      <span className={`text-xs px-2 py-1 rounded-full ${registered ? 'bg-emerald-950 text-emerald-300' : 'bg-slate-800 text-slate-400'}`}>
        {registered ? 'Device connected' : status?.configured ? 'Opt-in' : 'Not configured'}
      </span>
    </div>
    {needsInstall && <p className="text-xs text-slate-300">On iPhone/iPad: Share → Add to Home Screen, then open NitiArc and enable notifications. Requires iOS/iPadOS 16.4+.</p>}
    {!needsInstall && !supported && <p className="text-xs text-amber-300">Web Push is unavailable in this browser or connection.</p>}
    {permissionDenied && <p className="text-xs text-amber-300">Notifications are blocked by device/browser permission.</p>}
    {status?.configured && !status.paper_alerts && <p className="text-xs text-amber-300">Paper alerts are muted. Monitoring continues.</p>}
    {status?.configured && !status.delivery_ready && <p className="text-xs text-amber-300">Delivery is paused by the system alert gate.</p>}
    <p className="text-xs text-slate-400">Paper-only notifications; no prices or balances on the lock screen. Tap to review the exact recorded notice. Telegram remains unchanged.</p>
    {status?.configured && status.worker === 'backend_awake' && <p className="text-xs text-slate-400">Delivery runs while the backend is awake. Hosted dispatch is not verified.</p>}
    {status?.configured && status.worker === 'signed_hosted' && <p className="text-xs text-slate-400">Hosted dispatch configured. Verify device receipt using the connection test.</p>}
    <div className="flex gap-2 flex-wrap">
      {!registered && <button type="button" disabled={busy || !reg || !status?.configured || needsInstall || !supported || permissionDenied}
        onClick={enable} className="min-h-[44px] px-3 rounded-lg bg-emerald-900 text-emerald-200 disabled:opacity-40 text-xs font-semibold">
        Enable this device
      </button>}
      {registered && <button type="button" disabled={busy || !status?.delivery_ready || testWaitSeconds > 0} onClick={testDevice}
        className="min-h-[44px] px-3 rounded-lg border border-emerald-800 text-emerald-300 text-xs font-semibold disabled:opacity-40">{testWaitSeconds > 0 ? `Test again in ${Math.floor(testWaitSeconds/60)}:${String(testWaitSeconds%60).padStart(2,'0')}` : 'Test this device'}</button>}
      {device && <button type="button" disabled={busy} onClick={disable} className="min-h-[44px] px-3 rounded-lg border border-slate-700 text-slate-300 text-xs font-semibold flex items-center gap-1.5"><BellOff className="w-4 h-4" />Disable this device</button>}
      {status?.configured && <span className="text-xs text-slate-500 self-center">{status.device_count}/{status.device_limit} devices</span>}
    </div>
    {registered && testWaitSeconds > 0 && <p className="text-[11px] text-slate-400">Manual test cooldown only · paper alerts continue.</p>}
    {testFeedback && <p role="status" className="text-xs text-slate-300">{testFeedback}</p>}
    {error && <p role="alert" className="text-xs text-amber-300">{error}</p>}
    <div className="border-t border-slate-800 pt-3 space-y-2">
      <div className="flex items-center gap-2"><h3 className="text-sm font-semibold text-slate-100 flex-1">Notification inbox</h3>
        <button type="button" aria-label="Refresh notification inbox" disabled={!status?.configured} onClick={() => refreshInbox().catch(() => setError('Inbox refresh failed.'))}
          className="min-h-[44px] min-w-[44px] grid place-items-center text-slate-300 disabled:opacity-40"><RefreshCw className="w-4 h-4" /></button></div>
      {noticeId && !items.some(i => i.id === noticeId) && <p className="text-xs text-slate-400">This exact notice is unavailable or outside the 7-day inbox window.</p>}
      {!items.length && <p className="text-xs text-slate-500">No recorded app notifications to show.</p>}
      {items.map(item => <div key={item.id} id={'push-notice-' + item.id} className={`rounded-lg border p-2.5 ${expanded === item.id ? 'border-emerald-700 bg-emerald-950/20' : 'border-slate-800'}`}>
        <button type="button" aria-expanded={expanded === item.id} onClick={() => setExpanded(expanded === item.id ? null : item.id)}
          className="min-h-[44px] text-left w-full flex items-center justify-between gap-2 flex-wrap">
          <span className="text-xs font-semibold text-slate-100">{item.title} · {item.symbol || 'Paper'}</span>
          <span className="text-[11px] text-slate-400">{new Date(item.created_at).toLocaleString('en-IN', {timeZone:'Asia/Kolkata'})} IST</span>
        </button>
        {expanded === item.id && <div className="space-y-2">
          <p className="whitespace-pre-wrap break-words text-xs text-slate-300">{item.body}</p>
          {['/paper-trading','/fno-signals'].includes(item.path) && <Link className="min-h-[44px] inline-flex items-center gap-1.5 text-xs text-emerald-300" to={item.path}><ExternalLink className="w-4 h-4" />Open paper performance</Link>}
        </div>}
      </div>)}
    </div>
  </section>;
};
