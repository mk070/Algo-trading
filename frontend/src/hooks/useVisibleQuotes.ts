import { useEffect, useId, useRef, useSyncExternalStore } from 'react';
import { API_BASE, apiFetch } from '../api/client';
import { isMarketOpenClient, isTabVisible } from '../utils/polling';

export const VISIBLE_QUOTE_CAP = 40;
const FRESH_SECONDS = 20_000;
const RECONNECT_MS = 5_000;
const UNSUPPORTED_RETRY_MS = 60_000;
const POLL_MS = 15_000;

export type VisibleQuote = {
  symbol?: string; market?: string; provider?: string; source?: string;
  instrument_key?: string; exchange?: string; price?: number; last_price?: number; exchange_ts?: string;
  received_ts?: string; freshness?: string; realtime?: boolean; is_realtime?: boolean;
  market_session_open?: boolean; is_stale?: boolean; prev_close?: number; change?: number; change_pct?: number;
  open?: number; high?: number; low?: number;
};
type StoreView = {
  selected: ReadonlySet<string>; stream: Record<string, VisibleQuote>;
  snapshot: Record<string, VisibleQuote>; streamState: string;
  failed: boolean; loading: boolean; now: number;
};
type Subscription = { symbols: string[]; priority: number; elements: Element[] };
const emptyView = (): StoreView => ({ selected: new Set(), stream: {}, snapshot: {}, streamState: 'INACTIVE', failed: false, loading: false, now: Date.now() });
let view = emptyView();
const listeners = new Set<() => void>();
const subscriptions = new Map<string, Subscription>();
let runId = 0;
let selectedKey = '';
let connection: AbortController | null = null;
let restRequest: AbortController | null = null;
let timer: ReturnType<typeof setTimeout> | null = null;
let retryTimer: ReturnType<typeof setTimeout> | null = null;
let tickTimer: ReturnType<typeof setInterval> | null = null;
let closeTimer: ReturnType<typeof setTimeout> | null = null;
let notifyTimer: ReturnType<typeof setTimeout> | null = null;
let retryAt = 0;
let lastRest = 0;
let lastMessage = 0;
// The server's whole-session MARKET_CLOSED is calendar-authoritative, unlike
// the approximate browser weekday window. Persist only for the current IST
// market date; a resumed visible tab gets one new readiness check.
let closedIndiaDate = '';
const indiaDay = (now: number) => new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(now));
const serverClosed = (now = Date.now()) => closedIndiaDate !== '' && closedIndiaDate === indiaDay(now);
const closedSnapshot = (quote:VisibleQuote):VisibleQuote => ({...quote, market_session_open:false,realtime:false,is_realtime:false,is_stale:true,freshness:'STALE'});
function atContinuousOpen(now=Date.now()) {
  return !serverClosed(now) && isMarketOpenClient('IN',now);
}
function closeLiveView(now:number, authoritative:boolean) {
  if (connection) { connection.abort(); connection=null; runId++; }
  if(retryTimer) clearTimeout(retryTimer);
  retryTimer=null;
  if(closeTimer)clearTimeout(closeTimer);
  closeTimer=null;
  const status=authoritative?'MARKET_CLOSED':'MARKET_WINDOW_CLOSED';
  // Retain the newest genuine observed price as a closed/stale snapshot, not
  // as a live mark. An initial or explicit REST request may finish independently.
  const snapshots={...view.snapshot};
  for(const [symbol,quote] of Object.entries(view.stream)) {
    if(!view.selected.has(symbol))continue;
    const old=snapshots[symbol];
    if(!old || Date.parse(quote.exchange_ts || '')>Date.parse(old.exchange_ts || '')) snapshots[symbol]=quote;
  }
  if(view.streamState!==status || Object.keys(view.stream).length || Object.values(snapshots).some(q=>q.market_session_open!==false || q.freshness!=='STALE')) {
    publish({streamState:status,stream:{},snapshot:Object.fromEntries(Object.entries(snapshots).map(([symbol,q])=>[symbol,closedSnapshot(q)])),now});
  }
}
function armWindowClose(now:number) {
  if(closeTimer || !atContinuousOpen(now) || !view.selected.size)return;
  const ist=new Date(now+330*60_000);
  const close=Date.UTC(ist.getUTCFullYear(),ist.getUTCMonth(),ist.getUTCDate(),15,30)-330*60_000;
  closeTimer=setTimeout(()=>{
    closeTimer=null;
    const clock=Date.now();
    if(!atContinuousOpen(clock))closeLiveView(clock,serverClosed(clock));
  },Math.max(0,close-now));
}

function publish(update: Partial<StoreView>) {
  view = { ...view, ...update };
  // Coalesce bursty ticks into one paint at most every 100 ms.
  if (!notifyTimer) notifyTimer = setTimeout(() => { notifyTimer = null; listeners.forEach(fn => fn()); }, 100);
}
function stopConnection() {
  runId++;
  connection?.abort(); connection = null;
  restRequest?.abort(); restRequest = null;
  if (retryTimer) clearTimeout(retryTimer);
  retryTimer = null;
  if(closeTimer)clearTimeout(closeTimer); closeTimer=null;
}
function actuallyVisible(el:Element) {
  if (!el.isConnected || !el.getClientRects().length) return false;
  const r=el.getBoundingClientRect(), left=Math.max(0,r.left), top=Math.max(0,r.top),
    right=Math.min(window.innerWidth,r.right), bottom=Math.min(window.innerHeight,r.bottom);
  if (right-left<1 || bottom-top<1) return false;
  // IntersectionObserver knows viewport/clipping; hit-testing also avoids
  // sending quotes for underlying rows when a modal covers them.
  const points=[[.5,.5],[.15,.15],[.85,.15],[.15,.85],[.85,.85]];
  return points.some(([x,y])=>{const hit=document.elementFromPoint(left+(right-left)*x,top+(bottom-top)*y);return !!hit&&el.contains(hit);});
}
function activeSymbols() {
  if (!isTabVisible()) return [];
  const selected = new Set<string>();
  for (const item of [...subscriptions.values()].sort((a,b) => a.priority - b.priority)) {
    const actual = new Set(item.elements.filter(actuallyVisible).map(el=>el.getAttribute("data-live-quote-symbol") || ""));
    for (const sym of item.symbols) {
      if (selected.size >= VISIBLE_QUOTE_CAP) break;
      if (actual.has(sym) && /^[A-Z0-9][A-Z0-9._&:\-]{0,39}$/.test(sym)) selected.add(sym);
    }
  }
  return [...selected].sort();
}
function filterMap(source: Record<string, VisibleQuote>, scope: Set<string>) {
  return Object.fromEntries(Object.entries(source).filter(([k]) => scope.has(k)));
}
function reconcile() {
  timer = null;
  const symbols = activeSymbols();
  const key = symbols.join(',');
  if (selectedKey === key) return;
  selectedKey = key;
  stopConnection();
  const selected = new Set(symbols);
  const now=Date.now();
  publish({ selected, stream: filterMap(view.stream, selected), snapshot: filterMap(view.snapshot, selected), streamState: key ? 'CONNECTING' : 'INACTIVE', failed: false, loading: false, now });
  if (!key) return;
  if (!atContinuousOpen(now)) closeLiveView(now,serverClosed(now));
  else { armWindowClose(now); void connectStream(symbols); }
  void refreshVisibleQuotes(true, true);
}
function scheduleReconcile() {
  if (timer) clearTimeout(timer);
  timer = setTimeout(reconcile, 400);
}
function onVisibility() {
  // Stop immediately when backgrounded, not after a delayed resubscribe.
  if (!isTabVisible()) { if (timer) clearTimeout(timer); reconcile(); return; }
  if (serverClosed()) { closedIndiaDate=''; retryAt=0; }
  scheduleReconcile();
}
function onAuthRequired() {
  stopConnection();
  retryAt = Date.now() + UNSUPPORTED_RETRY_MS;
  publish({ stream: {}, snapshot: {}, streamState: 'AUTH_REQUIRED', failed: true, loading: false, now: Date.now() });
}
function subscribe(listener: () => void) { listeners.add(listener); return () => { listeners.delete(listener); }; }
function ensureLifecycle() {
  if (tickTimer) return;
  document.addEventListener('visibilitychange', onVisibility);
  document.addEventListener("click",scheduleReconcile,true);
  document.addEventListener("keydown",scheduleReconcile,true);
  window.addEventListener('algo_auth_required', onAuthRequired);
  tickTimer = setInterval(() => {
    if (!isTabVisible()) return;
    if (activeSymbols().join(",") !== selectedKey) scheduleReconcile();
    if (!view.selected.size) return;
    const now = Date.now();
    publish({ now });
    if (!atContinuousOpen(now)) { closeLiveView(now,serverClosed(now)); return; }
    armWindowClose(now);
    if (connection && lastMessage && now - lastMessage > 45_000) {
      connection.abort(); connection = null; runId++; publish({streamState: 'RECONNECTING'});
    }
    if (!connection && now >= retryAt) void connectStream([...view.selected]);
    if (now - lastRest > POLL_MS) void refreshVisibleQuotes(false);
  }, 2_000);
}
function cleanupLifecycle() {
  if (subscriptions.size) return;
  if (timer) clearTimeout(timer);
  timer = null;
  stopConnection(); selectedKey = '';
  if (tickTimer) clearInterval(tickTimer);
  tickTimer = null;
  document.removeEventListener('visibilitychange', onVisibility);
  document.removeEventListener('click',scheduleReconcile,true);
  document.removeEventListener('keydown',scheduleReconcile,true);
  window.removeEventListener('algo_auth_required', onAuthRequired);
  publish(emptyView());
}
function setTargets(id: string, symbols: string[], priority: number, elements:Element[] = []) {
  subscriptions.set(id, { symbols, priority,elements });
  ensureLifecycle(); scheduleReconcile();
}
function clearTargets(id: string) {
  subscriptions.delete(id);
  if (!subscriptions.size) cleanupLifecycle();
  else scheduleReconcile();
}
function verifiedTick(raw: any, selected: ReadonlySet<string>): raw is VisibleQuote & { symbol: string; exchange_ts: string; price: number } {
  const timestamp = typeof raw?.exchange_ts === 'string' && /(?:Z|[+-]\d{2}:?\d{2})$/.test(raw.exchange_ts) ? Date.parse(raw.exchange_ts) : NaN;
  const now=Date.now(), age = now - timestamp;
  return raw?.type === 'quote' && typeof raw.symbol === 'string' && selected.has(raw.symbol) &&
    raw.market === 'IN' && raw.provider === 'upstox' && typeof raw.instrument_key === 'string' &&
    raw.realtime === true && raw.is_realtime !== false && raw.is_stale !== true && raw.market_session_open === true && raw.freshness === 'FRESH' &&
    atContinuousOpen(now) && isMarketOpenClient('IN',timestamp) &&
    typeof raw.price === 'number' && Number.isFinite(raw.price) && raw.price > 0 &&
    Number.isFinite(timestamp) && age >= -5_000 && age <= FRESH_SECONDS;
}
function acceptEvent(raw: any, sequence: number) {
  if (sequence !== runId || !isTabVisible()) return;
  lastMessage = Date.now();
  if(raw?.type==='quote' && !atContinuousOpen(lastMessage)) { closeLiveView(lastMessage,serverClosed(lastMessage)); return; }
  if (verifiedTick(raw, view.selected)) {
    const previous = view.stream[raw.symbol];
    if (previous?.exchange_ts && Date.parse(previous.exchange_ts) > Date.parse(raw.exchange_ts)) return;
    // IE broker quote fields are not inferred from a different snapshot.
    closedIndiaDate = '';
    publish({ streamState: 'CONNECTED', stream: {...view.stream, [raw.symbol]: raw}, now: Date.now() });
  } else if (raw?.type === 'status' && raw.market === 'IN') {
    // A per-symbol failure cannot make another previously received quote stale.
    const symbol = typeof raw.symbol === 'string' ? raw.symbol : '';
    const status = String(raw.status || '').toUpperCase();
    if (['STALE','DISCONNECTED','UNAVAILABLE','ERROR','MARKET_CLOSED','MARKET_WINDOW_CLOSED','CAPACITY','NOT_READY','RECONNECTING'].includes(status)) {
      if (symbol && view.selected.has(symbol)) {
        const next = {...view.stream}; delete next[symbol]; publish({stream: next});
      } else if (!symbol) {
        if (status === 'MARKET_CLOSED') {
          closedIndiaDate = indiaDay(Date.now());
          retryAt = 0;
          closeLiveView(Date.now(),true);
        } else publish({ streamState: status, stream: {} });
      }
    }
  }
}
async function connectStream(symbols: string[]) {
  if (connection || !symbols.length || !isTabVisible() || !atContinuousOpen() || Date.now() < retryAt) return;
  const controller = new AbortController();
  const sequence = ++runId;
  connection = controller;
  publish({ streamState: 'CONNECTING' });
  lastMessage = Date.now();
  try {
    const response = await apiFetch(API_BASE + '/market/quote-stream?symbols=' + encodeURIComponent(symbols.join(',')) + '&market=IN', { signal: controller.signal, headers: {Accept: 'text/event-stream'} });
    if (!response.ok || !response.body || !response.headers.get('content-type')?.includes('text/event-stream')) {
      retryAt = Date.now() + UNSUPPORTED_RETRY_MS;
      if (sequence === runId) publish({streamState: response.status === 401 ? 'AUTH_REQUIRED' : 'REST_FALLBACK'});
      return;
    }
    if (sequence !== runId) return;
    publish({streamState: 'CONNECTED'});
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    try {
      while (sequence === runId && !controller.signal.aborted) {
        const {done,value} = await reader.read();
        if (done) break;
        lastMessage = Date.now();
        buffer += decoder.decode(value,{stream:true});
        if (buffer.length > 256_000) throw new Error('Oversized stream frame');
        // Split both CRLF and LF SSE framing. Multiple data lines are valid.
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = frames.pop() || '';
        for (const frame of frames) {
          const data = frame.split(/\r?\n/).filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n');
          if (!data) continue;
          try { acceptEvent(JSON.parse(data), sequence); } catch { /* malformed quote is not a live value */ }
        }
      }
    } finally { await reader.cancel().catch(() => undefined); reader.releaseLock(); }
  } catch { if (sequence === runId && !controller.signal.aborted && !serverClosed()) publish({streamState:'REST_FALLBACK'}); }
  finally {
    if (connection === controller) connection = null;
    if (sequence === runId && !controller.signal.aborted && view.selected.size && isTabVisible() && !serverClosed()) {
      publish({streamState: 'REST_FALLBACK', stream: {}});
      retryAt = Math.max(retryAt, Date.now() + RECONNECT_MS);
      retryTimer = setTimeout(() => void connectStream([...view.selected]), Math.max(RECONNECT_MS, retryAt-Date.now()));
      void refreshVisibleQuotes(false);
    }
  }
}
function quoteFresh(raw: VisibleQuote | undefined, now: number) {
  const seen = raw?.exchange_ts ? Date.parse(raw.exchange_ts) : NaN;
  return atContinuousOpen(now) && raw?.market_session_open === true && raw.realtime === true && raw.is_realtime!==false && raw.is_stale!==true && raw.freshness === 'FRESH' && Number.isFinite(seen) && isMarketOpenClient('IN',seen) && now-seen >= -5_000 && now-seen <= FRESH_SECONDS;
}
export async function refreshVisibleQuotes(force = false, initial = false) {
  if (!isTabVisible() || restRequest || !view.selected.size || (!force && serverClosed())) return;
  const now = Date.now();
  const wanted = [...view.selected].filter(sym => initial && serverClosed(now) ? !view.snapshot[sym] : force || !quoteFresh(view.stream[sym],now));
  if (!wanted.length || (!force && now-lastRest < POLL_MS)) return;
  lastRest = now;
  const controller = new AbortController(); restRequest = controller;
  publish({loading:true, failed:false});
  try {
    const response = await apiFetch(API_BASE + '/quotes?symbols=' + encodeURIComponent(wanted.join(',')) + '&market=IN', {signal:controller.signal});
    if (!response.ok) throw new Error('Quote snapshot unavailable');
    const data = await response.json();
    if (controller.signal.aborted || restRequest !== controller) return;
    if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error('Invalid quote snapshot');
    const snapshot = {...view.snapshot};
    for (const sym of wanted) {
      if (!view.selected.has(sym)) continue;
      const q = data[sym] ?? (sym === 'SENSEX' ? data['BSE:SENSEX'] : undefined);
      if (q && typeof q === 'object' && q.market === 'IN' &&
          typeof (q.provider || q.source) === 'string' && !['mock','synthetic_fallback','synthetic_fixture'].includes(String(q.provider || q.source).toLowerCase()) &&
          typeof q.exchange_ts === 'string' && /(?:Z|[+-]\d{2}:?\d{2})$/.test(q.exchange_ts) && Number.isFinite(Date.parse(q.exchange_ts)) && Date.now()-Date.parse(q.exchange_ts)>=-5000 &&
          (!sym.startsWith('BSE:') || q.exchange === 'BSE' || typeof q.instrument_key === 'string' && q.instrument_key.startsWith('BSE_'))) snapshot[sym] = !atContinuousOpen() ? closedSnapshot(q) : q;
      else delete snapshot[sym];
    }
    publish({snapshot,failed:false,now:Date.now()});
  } catch { if (!controller.signal.aborted && restRequest === controller) publish({failed:true,now:Date.now()}); }
  finally { if (restRequest === controller) { restRequest = null; publish({loading:false}); } }
}

/** Observes actual symbol-bearing DOM elements; no network subscription is created for unmounted or hidden rows. */
export function useVisibleQuoteTargets(scope: string, market: string, layoutKey: string, priority = 5) {
  const id = useId();
  useEffect(() => {
    if (market !== 'IN' || typeof IntersectionObserver === 'undefined') return;
    let active = true;
    const inView = new Set<Element>();
    const observer = new IntersectionObserver(entries => {
      if (!active) return;
      for (const entry of entries) {
        if (entry.isIntersecting && entry.intersectionRatio > 0) inView.add(entry.target);
        else inView.delete(entry.target);
      }
      const symbols = [...inView].map(el=>el.getAttribute('data-live-quote-symbol') || '').filter(Boolean);
      setTargets(id, symbols, priority, [...inView]);
    }, {threshold: 0});
    const elements = Array.from(document.querySelectorAll<HTMLElement>('[data-live-quote-scope]')).filter(el=>el.getAttribute('data-live-quote-scope') === scope);
    for (const el of elements) observer.observe(el);
    setTargets(id, [], priority);
    return () => { active = false; observer.disconnect(); clearTargets(id); };
  }, [id,scope,market,layoutKey,priority]);
}

export function useVisibleQuotes(scope:string, market:string, layoutKey:string, priority=5) {
  useVisibleQuoteTargets(scope, market, layoutKey, priority);
  const state = useSyncExternalStore(subscribe, () => view, () => view);
  const quote = (symbol: string) => {
    if (market !== 'IN' || !state.selected.has(symbol)) return undefined;
    const tick = state.stream[symbol];
    return state.streamState === 'CONNECTED' && quoteFresh(tick,Math.max(state.now,Date.now())) ? tick : state.snapshot[symbol];
  };
  const isStreaming = (symbol:string) => state.streamState === "CONNECTED" && quoteFresh(state.stream[symbol],Math.max(state.now,Date.now()));
  return { ...state, quote, isStreaming, refresh: refreshVisibleQuotes };
}

// Stable per-symbol snapshot; hidden rows do not re-render on unrelated ticks.
type SymbolView = {raw?:VisibleQuote; now:number; failed:boolean; streaming:boolean};
const noSymbolView:SymbolView={now:0,failed:false,streaming:false};
export function useVisibleQuoteForSymbol(symbol:string, market:string) {
  const last=useRef<SymbolView>(noSymbolView);
  const get=()=>{
    if (market!=='IN' || !view.selected.has(symbol)) {last.current=noSymbolView; return noSymbolView;}
    const streaming=view.streamState==='CONNECTED' && quoteFresh(view.stream[symbol],Math.max(view.now,Date.now()));
    const raw=streaming?view.stream[symbol]:view.snapshot[symbol];
    const failed=view.failed&&!streaming;
    if (last.current.raw===raw && last.current.failed===failed && last.current.now===view.now && last.current.streaming===streaming) return last.current;
    return last.current={raw,now:view.now,failed,streaming};
  };
  return useSyncExternalStore(subscribe,get,()=>noSymbolView);
}
