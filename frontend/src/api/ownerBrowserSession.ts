// The persistent device credential is a first-party HttpOnly cookie. Only
// short-lived API access grants live in this module, never browser storage.
// Direct Render REST and SSE use the same Authorization path as before.
const LEGACY_TOKEN = 'algo_trading_api_token';
const LOCK_KEY = 'nitiarc_owner_device_locked_v1';
const REVOKE_PENDING_KEY = 'nitiarc_owner_revoke_pending_v1';
const AUTH_URL = '/api/auth/session';
let grant: { token: string; expiresAt: number } | null = null;
let generation = 0;
let refreshing: Promise<boolean> | null = null;
let pendingLockBearer: string | null = null;
// The canonical production transport smoke passed before enabling by default.
// Explicit false (or an invalid value) retains the original session-only login.
// Vercel production deployment URLs and aliases can share a production build,
// but the backend only permits the exact canonical HTTPS workspace Origin.
// Keep ordinary session-only login on any other host, even with the flag on.
const ownerSessionOrigin = (import.meta.env.VITE_OWNER_SESSION_ORIGIN || 'https://algo-trading-xi-opal.vercel.app').trim();
const ownerSessionFlag = import.meta.env.VITE_OWNER_BROWSER_SESSION;
export const hostedOwnerSession = import.meta.env.PROD && (ownerSessionFlag === undefined || ownerSessionFlag === 'true') &&
  window.location.protocol === 'https:' && window.location.origin === ownerSessionOrigin &&
  !['localhost','127.0.0.1','[::1]','::1'].includes(window.location.hostname.toLowerCase());

const getFlag = (key: string) => { try { return localStorage.getItem(key) === '1'; } catch { return false; } };
const setFlag = (key: string, value: boolean) => { try { if (value) localStorage.setItem(key,'1'); else localStorage.removeItem(key); } catch {} };
export const deviceLocked = () => getFlag(LOCK_KEY);
export const revokePending = () => getFlag(REVOKE_PENDING_KEY);
export function clearHostedGrant() { generation++; grant = null; refreshing = null; }
export const currentHostedGrant = () => grant?.token || null;
export const ownerSessionIdentity = () => hostedOwnerSession ? `hosted:${generation}` : sessionStorage.getItem(LEGACY_TOKEN);
export function discardLegacyHostedToken() { try { sessionStorage.removeItem(LEGACY_TOKEN); } catch {} }

async function requestSession(path: string, token?: string, remember?: boolean) {
  const headers = new Headers({ Accept: 'application/json' });
  if (token) headers.set('Authorization',`Bearer ${token}`);
  if (remember !== undefined) headers.set('Content-Type','application/json');
  const res = await fetch(AUTH_URL + path, {
    method:'POST', credentials:'same-origin', cache:'no-store', headers,
    body: remember === undefined ? undefined : JSON.stringify({remember}),
  });
  let data: {status?:string; access_token?:unknown; expires_in?:unknown; detail?:unknown} = {};
  try { data = await res.json(); } catch {}
  return { res, data };
}

function acceptGrant(data: {status?:string; access_token?:unknown; expires_in?:unknown}, epoch: number): boolean {
  if (epoch !== generation || deviceLocked()) return false;
  if (data.status !== 'OK' || typeof data.access_token !== 'string' || !/^niti1\.[0-9a-f]{64}\.\d+\.[0-9a-f]{64}$/.test(data.access_token)
      || typeof data.expires_in !== 'number' || !Number.isFinite(data.expires_in) || data.expires_in <= 0 || data.expires_in > 600) return false;
  grant = {token:data.access_token,expiresAt:Date.now()+data.expires_in*1000};
  return true;
}

async function restore(epoch: number): Promise<boolean> {
  const {res,data} = await requestSession('/restore');
  if (epoch !== generation) return false;
  if (res.status === 401) { grant = null; return false; }
  if (!res.ok) throw new Error('Unable to check the private browser session. Please retry.');
  if (!acceptGrant(data,epoch)) throw new Error('Invalid owner session response. Please retry.');
  return true;
}
export async function restoreOwnerSession(): Promise<boolean> {
  if (!hostedOwnerSession || deviceLocked() || revokePending()) return false;
  discardLegacyHostedToken();
  return (await hostedAccessToken(true)) !== null;
}
export async function unlockOwnerSession(token: string, remember: boolean): Promise<void> {
  clearHostedGrant(); discardLegacyHostedToken();
  const epoch = generation;
  const {res,data} = await requestSession('',token,remember);
  if (epoch !== generation) throw new Error('Workspace was locked; unlock again.');
  if (!res.ok || data.status !== 'OK' || typeof data.access_token !== 'string') {
    throw new Error(res.status === 401 ? 'Invalid owner API token.' :
      'Unable to create the private browser session. Please retry.');
  }
  // An accepted login alone does not prove Vercel forwarded Set-Cookie or
  // that the mobile browser stored it. Verify one restore round trip.
  setFlag(LOCK_KEY,false); setFlag(REVOKE_PENDING_KEY,false);
  try {
    if (!await restore(epoch)) throw new Error('Browser session cookie unavailable.');
  } catch {
    try {
      const result = await requestSession('/lock',data.access_token);
      if (!result.res.ok || result.data.status !== 'LOCKED') throw new Error('Lock not confirmed');
    } catch { setFlag(REVOKE_PENDING_KEY,true); }
    setFlag(LOCK_KEY,true); clearHostedGrant();
    throw new Error('Could not persist this browser session. Please retry or use a regular Safari/Chrome tab.');
  }
}
export async function hostedAccessToken(forceCheck = false): Promise<string | null> {
  if (!hostedOwnerSession || deviceLocked() || revokePending()) return null;
  if (!forceCheck && grant && grant.expiresAt - Date.now() > 30_000) return grant.token;
  const epoch = generation;
  const oldGrant = grant;
  if (!refreshing) {
    const task = restore(epoch).catch(error => {
      // Brief network failure need not invalidate a still-unexpired grant.
      if (!forceCheck && epoch === generation && oldGrant && oldGrant.expiresAt > Date.now()) {
        grant = oldGrant; return true;
      }
      throw error;
    });
    refreshing = task;
    void task.finally(() => { if (refreshing === task) refreshing = null; }).catch(() => {});
  }
  const ok=await refreshing;
  return epoch === generation && ok ? grant?.token || null : null;
}
export async function lockOwnerSession(): Promise<void> {
  const token = grant?.token || pendingLockBearer || undefined;
  pendingLockBearer = token || null;
  // Block even a new page immediately, and tell other tabs to clear memory.
  setFlag(LOCK_KEY,true); setFlag(REVOKE_PENDING_KEY,true);
  clearHostedGrant(); discardLegacyHostedToken();
  const {res,data} = await requestSession('/lock',token);
  if (!res.ok || data.status !== 'LOCKED') throw new Error('Server sign-out could not be confirmed. Retry to revoke this device.');
  pendingLockBearer = null;
  setFlag(REVOKE_PENDING_KEY,false);
}
if (hostedOwnerSession) window.addEventListener('storage',event => {
  if ((event.key === LOCK_KEY || event.key === REVOKE_PENDING_KEY) && event.newValue === '1') {
    clearHostedGrant(); window.dispatchEvent(new Event('algo_auth_required'));
  }
});
