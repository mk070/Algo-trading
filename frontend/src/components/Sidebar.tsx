import React, { useEffect, useRef, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import {
  ExternalLink,
  HelpCircle,
  LucideIcon,
  Search,
  Shield,
  Star,
  User,
  X,
  Zap,
} from 'lucide-react';
import { matchesNavItem, NAV_GROUPS } from './navItems';
import { apiClient } from '../api/client';
import { isTabVisible, isMarketOpenClient } from '../utils/polling';
import { useVisibleQuotes } from '../hooks/useVisibleQuotes';

/** Display lane: never replace absent market fields with illustrative numbers. */
export function finiteQuoteNumber(value: unknown, positive = false): number | null {
  if ((typeof value !== 'number' && typeof value !== 'string') || (typeof value === 'string' && !value.trim())) return null;
  const result = Number(value);
  return Number.isFinite(result) && (!positive || result > 0) ? result : null;
}

export function readDisplayQuote(raw: any, market: 'IN' | 'US', now: number, failed = false) {
  const provider = typeof raw?.provider === 'string' && raw.provider.trim() ? raw.provider : (typeof raw?.source === 'string' && raw.source.trim() ? raw.source : null);
  const timestamp = typeof raw?.exchange_ts === 'string' && /(?:Z|[+-]\d{2}:?\d{2})$/.test(raw.exchange_ts) ? Date.parse(raw.exchange_ts) : NaN;
  const age = (now - timestamp) / 1000;
  const realtime = raw?.realtime === true && raw?.is_realtime !== false && (market !== 'IN' || raw?.is_stale !== true);
  const marketClosed = raw?.market_session_open === false || (market === 'IN' && !isMarketOpenClient('IN',now));
  const declared = String(raw?.freshness || '').toUpperCase();
  const valid = raw && (!raw.market || raw.market === market) && !['mock', 'synthetic_fallback', 'synthetic_fixture'].includes(String(provider).toLowerCase()) && declared !== 'UNAVAILABLE' && (!Number.isFinite(timestamp) || age >= -5);
  const price = valid ? finiteQuoteNumber(raw.price ?? raw.last_price, true) : null;
  let freshness = 'UNAVAILABLE';
  if (price !== null) {
    if (!Number.isFinite(timestamp) || !provider) freshness = 'UNVERIFIED';
    else if (failed || declared === 'STALE' || (market === 'IN' && (marketClosed || raw?.is_stale === true)) || age > (realtime ? 20 : 60)) freshness = 'STALE';
    else if (market === 'IN' && raw?.market_session_open !== true) freshness = 'UNVERIFIED';
    else if (!realtime || declared === 'DELAYED') freshness = 'DELAYED';
    else if (declared === 'FRESH') freshness = 'FRESH';
    else freshness = 'UNVERIFIED';
  }
  const actual = (v: unknown, positive = false) => price !== null ? finiteQuoteNumber(v, positive) : null;
  const asOf = price !== null && Number.isFinite(timestamp) ? new Date(timestamp).toLocaleString('en-IN', {
    timeZone: market === 'IN' ? 'Asia/Kolkata' : 'America/New_York',
    day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false,
  }) + (market === 'IN' ? ' IST' : ' ET') : 'Exchange time unavailable';
  return {
    price, open: actual(raw?.open, true), high: actual(raw?.high, true), low: actual(raw?.low, true),
    prev: actual(raw?.prev_close, true), change: actual(raw?.change), pct: actual(raw?.change_pct),
    provider: price !== null ? (provider || 'Source unavailable') : null, asOf, freshness,
    marketClosed,
    statusLabel: marketClosed && price !== null && !failed ? 'MARKET CLOSED' : freshness,
  };
}
export function quoteNumber(n: number | null, market: 'IN' | 'US') {
  return n === null ? '—' : n.toLocaleString(market === 'IN' ? 'en-IN' : 'en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}
export function signedQuote(n: number | null, market: 'IN' | 'US', percent = false) {
  return n === null ? '—' : `${n > 0 ? '+' : ''}${quoteNumber(n, market)}${percent ? '%' : ''}`;
}
export function quoteTone(n: number | null) {
  return n === null || n === 0 ? 'text-slate-400' : n > 0 ? 'text-emerald-400' : 'text-rose-400';
}

interface SidebarProps {
  currentMarket: 'IN' | 'US';
  onOpenSearch: () => void;
  onSelectStock?: (symbol: string) => void;
  isMobileOpen?: boolean;
  onCloseMobile?: () => void;
  feedStatus?: string;
}

export const Sidebar: React.FC<SidebarProps> = ({
  currentMarket,
  onOpenSearch,
  onSelectStock,
  isMobileOpen = false,
  onCloseMobile,
  feedStatus = 'UNKNOWN',
}) => {
  const location = useLocation();
  const mobileDrawer = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onCloseMobile);
  closeRef.current = onCloseMobile;
  useEffect(() => {
    if (!isMobileOpen) return;
    const drawer = mobileDrawer.current;
    const previousFocus = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    drawer?.querySelector<HTMLElement>('button')?.focus();
    function handleKey(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeRef.current?.();
      } else if (event.key === 'Tab' && drawer) {
        const items = Array.from(drawer.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input:not([disabled]), [tabindex="0"]'))
          .filter(el => el.getClientRects().length > 0);
        const first = items[0], last = items[items.length - 1];
        if (event.shiftKey && document.activeElement === first && last) {
          event.preventDefault(); last.focus();
        } else if (!event.shiftKey && document.activeElement === last && first) {
          event.preventDefault(); first.focus();
        }
      }
    }
    const desktop = window.matchMedia('(min-width: 1024px)');
    const onResize = () => { if (desktop.matches) closeRef.current?.(); };
    desktop.addEventListener('change', onResize);
    document.addEventListener('keydown', handleKey);
    return () => {
      desktop.removeEventListener('change', onResize);
      document.removeEventListener('keydown', handleKey);
      document.body.style.overflow = previousOverflow;
      previousFocus?.focus();
    };
  }, [isMobileOpen]);
  const [snapshot, setSnapshot] = useState<{ market: 'IN' | 'US'; quotes: Record<string, any>; failed: boolean } | null>(null);
  const [clock, setClock] = useState(Date.now());
  const [brokerStatus, setBrokerStatus] = useState<{ configured?: boolean; authenticated?: boolean; token_expiry?: string | null } | null>(null);

  const defaultPinned = currentMarket === 'IN'
    ? [
        { symbol: 'TMPV', name: 'Tata Motors PV' },
        { symbol: 'RELIANCE', name: 'Reliance Ind.' },
        { symbol: 'TCS', name: 'Tata Consultancy' },
        { symbol: 'HDFCBANK', name: 'HDFC Bank Ltd' },
      ]
    : [
        { symbol: 'SPY', name: 'S&P 500 ETF' },
        { symbol: 'QQQ', name: 'Invesco QQQ' },
        { symbol: 'NVDA', name: 'NVIDIA Corp' },
        { symbol: 'AAPL', name: 'Apple Inc' },
      ];

  const visible = useVisibleQuotes('sidebar', currentMarket, currentMarket + ':' + isMobileOpen, 2);
  // Fetch once even outside the regular session for last verified quotes.
  // Do not poll repeatedly while the market is closed; age any displayed quotes locally.
  useEffect(() => {
    if (currentMarket === 'IN') return;
    let isMounted = true;
    let busy = false;
    const fetchPinnedQuotes = async () => {
      if (!isTabVisible() || busy) return;
      busy = true;
      try {
        const data = await apiClient.getQuotes(defaultPinned.map(s => s.symbol), currentMarket);
        if (isMounted) setSnapshot({ market: currentMarket, quotes: data && typeof data === 'object' && !Array.isArray(data) ? data : {}, failed: false });
      } catch {
        if (isMounted) setSnapshot(prev => ({ market: currentMarket, quotes: prev?.market === currentMarket ? prev.quotes : {}, failed: true }));
      } finally {
        busy = false;
        if (isMounted) setClock(Date.now());
      }
    };
    fetchPinnedQuotes();
    const interval = setInterval(() => {
      if (isTabVisible()) {
        setClock(Date.now());
        if (isMarketOpenClient(currentMarket)) fetchPinnedQuotes();
      }
    }, 10000);
    const onVisibilityChange = () => {
      if (isTabVisible()) { setClock(Date.now()); if (isMarketOpenClient(currentMarket)) fetchPinnedQuotes(); }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      isMounted = false;
      clearInterval(interval);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [currentMarket]);

  useEffect(() => {
    let mounted = true;
    apiClient.getPortfolioStatus().then(data => {
      if (mounted && data && typeof data === 'object' && !Array.isArray(data)) setBrokerStatus(data);
    }).catch(() => { if (mounted) setBrokerStatus(null); });
    return () => { mounted = false; };
  }, []);
  const quoteClock = currentMarket === "IN" ? visible.now : clock;
  const expiration = brokerStatus?.token_expiry ? Date.parse(brokerStatus.token_expiry) : NaN;
  const brokerConnected = brokerStatus?.configured === true && brokerStatus?.authenticated === true && (!Number.isFinite(expiration) || expiration > quoteClock);
  const brokerLabel = brokerConnected ? 'Read-only connected' : brokerStatus?.configured === false ? 'Not configured' : brokerStatus?.configured === true && brokerStatus.authenticated === false ? 'Reconnect required' : Number.isFinite(expiration) && expiration <= quoteClock ? 'Session expired' : 'Status unavailable';

  const currencySymbol = currentMarket === 'IN' ? '₹' : '$';
  const liveQuotes = snapshot?.market === currentMarket ? snapshot.quotes : {};
  const pinnedStocks = defaultPinned.map(item => {
    const q = readDisplayQuote(currentMarket === "IN" ? visible.quote(item.symbol) : liveQuotes[item.symbol], currentMarket, quoteClock, currentMarket === "IN" ? visible.failed && !visible.isStreaming(item.symbol) : snapshot?.market === currentMarket && snapshot.failed);
    return {
      ...item,
      price: q.price === null ? '—' : currencySymbol + quoteNumber(q.price, currentMarket),
      chg: signedQuote(q.pct, currentMarket, true), changeValue: q.pct,
      freshness: q.freshness, statusLabel: q.statusLabel, asOf: q.asOf, provider: q.provider,
    };
  });

  const handleStockClick = (symbol: string) => {
    if (onCloseMobile) onCloseMobile();
    if (onSelectStock) onSelectStock(symbol);
  };

  const handleSearchClick = () => {
    if (onCloseMobile) onCloseMobile();
    onOpenSearch();
  };

  const sidebarContent = (
    <aside className="w-full h-full min-h-0 bg-slate-950 border-r border-slate-800 flex flex-col justify-between select-none">
      {/* Top Section */}
      <div className="flex-1 min-h-0 overflow-y-auto overscroll-contain p-3.5 space-y-4">
        {/* Brand Header */}
        <div className="flex items-center justify-between px-1">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-indigo-500 flex items-center justify-center font-black text-slate-950 text-base shadow-sm shrink-0">
              S
            </div>
            <div>
              <span className="font-extrabold text-sm tracking-tight text-white block leading-tight">
                SWING INTEL
              </span>
              <span className="text-[10px] text-slate-400 font-medium block">
                OpenStock Terminal
              </span>
            </div>
          </div>
          {onCloseMobile && (
            <button
              onClick={onCloseMobile}
              className="lg:hidden p-2 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 min-h-[40px] min-w-[40px] flex items-center justify-center"
              aria-label="Close navigation menu"
            >
              <X className="w-5 h-5" />
            </button>
          )}
        </div>

        {/* Top Search CTA Button (OpenStock Style) */}
        <button
          onClick={handleSearchClick}
          className="w-full bg-indigo-500 hover:bg-indigo-400 text-slate-950 font-bold py-2.5 px-3 rounded-lg text-xs flex items-center justify-between shadow transition-all duration-150 group min-h-[40px]"
          title="Search symbols (Ctrl+K or Cmd+K)"
        >
          <span className="flex items-center gap-2">
            <Search className="w-3.5 h-3.5 text-slate-950" />
            Search stocks
          </span>
          <kbd className="text-[10px] font-mono bg-indigo-600/30 px-1.5 py-0.5 rounded text-slate-950 font-bold">
            ⌘K
          </kbd>
        </button>

        {/* Navigation Groups */}
        <nav aria-label="Trading workflows" className="space-y-3 pt-1">
          {NAV_GROUPS.map((group) => (
            <div key={group.group} className="space-y-0.5">
              <div className="px-2 py-1 text-[10px] font-bold uppercase tracking-wider text-slate-500">
                {group.group}
              </div>
              {group.items.map((item) => {
                const Icon = item.icon;
                const isActive = matchesNavItem(item, location.pathname, location.search);
                return (
                  <Link
                    key={item.to}
                    to={item.to}
                    onClick={onCloseMobile}
                    aria-current={isActive ? 'page' : undefined}
                    title={item.description || item.label}
                    className={`flex items-center justify-between px-2.5 py-2 rounded-lg text-xs font-medium transition-colors min-h-[44px] lg:min-h-[38px] focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400 ${
                      isActive
                        ? 'bg-slate-800 text-white font-semibold border-l-2 border-indigo-500'
                        : 'text-slate-400 hover:text-slate-200 hover:bg-slate-900'
                    }`}
                  >
                    <div className="flex items-center gap-2.5">
                      <Icon className={`w-4 h-4 ${isActive ? 'text-indigo-400' : 'text-slate-400'}`} />
                      <span>{item.label}</span>
                    </div>
                  </Link>
                );
              })}
            </div>
          ))}
        </nav>

        {/* Pinned Watching Section */}
        <div className="pt-2 border-t border-slate-800/80">
          <div className="flex items-center justify-between px-2 mb-1.5">
            <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 flex items-center gap-1">
              <Star className="w-3 h-3 text-amber-400 fill-amber-400" /> Market snapshot
            </span>
            <span className="text-[10px] font-mono text-slate-500">{pinnedStocks.length}</span>
          </div>
          <div className="space-y-1">
            {pinnedStocks.map((s) => (
              <button
                key={s.symbol}
                data-live-quote-scope="sidebar" data-live-quote-symbol={s.symbol}
                onClick={() => handleStockClick(s.symbol)}
                className="w-full flex items-center justify-between px-2.5 py-2 rounded-lg text-xs hover:bg-slate-900 transition-colors text-left group min-h-[38px]"
              >
                <div>
                  <span className="font-bold text-slate-200 group-hover:text-white block leading-none">
                    {s.symbol}
                  </span>
                  <span className="text-[10px] text-slate-500 truncate block max-w-[110px]">
                    {s.name}
                  </span>
                </div>
                <div className="text-right">
                  <span className="font-mono text-[11px] font-semibold text-slate-200 block leading-none">
                    {s.price}
                  </span>
                  <span className={`font-mono text-[10px] ${quoteTone(s.changeValue)}`}>{s.chg}</span>
                  <span data-testid={`pinned-quote-status-${s.symbol}`} className={`text-[9px] block ${s.freshness === 'FRESH' ? 'text-emerald-400' : 'text-amber-300'}`} title={s.provider ? `${s.provider} · ${s.asOf}` : 'No verified quote received'}>
                    {s.freshness}
                  </span>
                  {s.provider && <span className="text-[9px] text-slate-500 block leading-tight">{s.provider} · {s.asOf}</span>}
                </div>
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Bottom Broker Identity & Compliance Tile */}
      <div className="p-3 border-t border-slate-800 space-y-2.5 bg-slate-950">
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-2.5 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <div className="w-7 h-7 rounded-md bg-slate-800 border border-slate-700 flex items-center justify-center font-bold text-xs text-indigo-400 font-mono shrink-0">
              Z
            </div>
            <div className="min-w-0">
              <div className="text-xs font-bold text-slate-200 leading-tight truncate">
                Zerodha portfolio
              </div>
              <div className={`text-[10px] flex items-center gap-1 font-medium ${brokerConnected ? "text-emerald-400" : "text-slate-400"}`}>
                <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${brokerConnected ? "bg-emerald-400" : "bg-slate-500"}`}></span>
                {brokerLabel}
              </div>
            </div>
          </div>
        </div>

        <div className="flex items-center justify-between px-1 text-[10px] text-slate-400 font-mono">
          <span className="flex items-center gap-1.5">
            <span
              className={`w-1.5 h-1.5 rounded-full ${
                feedStatus === 'LIVE' ? 'bg-emerald-400 animate-ping' : 'bg-amber-400'
              }`}
            ></span>
            Workspace stream: {feedStatus === 'LIVE' ? 'connected' : 'not connected'}
          </span>
          <span className="text-slate-500">v2.4</span>
        </div>

        <div className="px-1 text-[9px] text-slate-500 leading-tight">
          Market data, paper simulation and signals only.
        </div>
      </div>
    </aside>
  );

  return (
    <>
      {/* Desktop static sidebar */}
      <div data-testid="desktop-trading-sidebar" className="hidden lg:block h-dvh sticky top-0 self-start shrink-0 w-64">
        {sidebarContent}
      </div>

      {/* Mobile drawer overlay */}
      {isMobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div
            className="fixed inset-0 bg-slate-950/80 backdrop-blur-sm transition-opacity"
            onClick={onCloseMobile}
          />
          <div ref={mobileDrawer} role="dialog" aria-label="Trading navigation" aria-modal="true" className="relative z-10 w-80 max-w-[88vw] h-full shadow-2xl">
            {sidebarContent}
          </div>
        </div>
      )}
    </>
  );
};
