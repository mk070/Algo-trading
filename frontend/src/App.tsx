import { logoDevEnabled } from './components/StockLogo';
import React, { lazy, Suspense, useEffect, useState } from 'react';
import { BrowserRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { Bell, Loader2, ShieldAlert, Sparkles, X } from 'lucide-react';
import { Sidebar } from './components/Sidebar';
import { BrandIdentity, BRAND_NAME } from './components/BrandIdentity';
import { Topbar, WorkspaceTab } from './components/Topbar';
import { QuickSearchModal } from './components/QuickSearchModal';
import { ALL_NAV_ITEMS, matchesNavItem, workspaceTabId } from './components/navItems';
import { API_BASE, apiClient, apiFetch, isLoopbackHost } from './api/client';
import { hostedOwnerSession, restoreOwnerSession, unlockOwnerSession, lockOwnerSession, revokePending, ownerSessionIdentity } from './api/ownerBrowserSession';
import { RegimeResult } from './types';
import { isTabVisible, isMarketOpenClient } from './utils/polling';

const CustomAlertsModal = lazy(() => import('./components/CustomAlertsModal').then(module => ({ default: module.CustomAlertsModal })));
const ChartModal = lazy(() => import('./components/ChartModal').then(module => ({ default: module.ChartModal })));
const BacktestsPage = lazy(() => import('./pages/BacktestsPage').then(module => ({ default: module.BacktestsPage })));
const DashboardPage = lazy(() => import('./pages/DashboardPage').then(module => ({ default: module.DashboardPage })));
const JournalPage = lazy(() => import('./pages/JournalPage').then(module => ({ default: module.JournalPage })));
const NewsPage = lazy(() => import('./pages/NewsPage').then(module => ({ default: module.NewsPage })));
const PositionsPage = lazy(() => import('./pages/PositionsPage').then(module => ({ default: module.PositionsPage })));
const PaperTradingPage = lazy(() => import('./pages/PaperTradingPage').then(module => ({ default: module.PaperTradingPage })));
const SettingsPage = lazy(() => import('./pages/SettingsPage').then(module => ({ default: module.SettingsPage })));
const StrategyLabPage = lazy(() => import('./pages/StrategyLabPage').then(module => ({ default: module.StrategyLabPage })));
const FnoSignalsPage = lazy(() => import('./pages/FnoSignalsPage').then(module => ({ default: module.FnoSignalsPage })));
const SystemHealthPage = lazy(() => import('./pages/SystemHealthPage').then(module => ({ default: module.SystemHealthPage })));
const WatchlistPage = lazy(() => import('./pages/WatchlistPage').then(module => ({ default: module.WatchlistPage })));
const HeatmapPage = lazy(() => import('./pages/HeatmapPage').then(module => ({ default: module.HeatmapPage })));

function WorkspaceLoading() {
  return <div role="status" aria-live="polite" className="rounded-lg border border-slate-800 bg-slate-900 p-4 text-sm text-slate-300">Loading workspace…</div>;
}

class WorkspaceErrorBoundary extends React.Component<React.PropsWithChildren, {failed: boolean}> {
  state = {failed: false};
  static getDerivedStateFromError() { return {failed: true}; }
  render() {
    if (this.state.failed) return <div role="alert" className="rounded-lg border border-red-900 bg-slate-900 p-4 text-sm text-slate-200"><p>Unable to load this workspace.</p><button type="button" onClick={() => window.location.reload()} className="mt-3 min-h-[44px] rounded-lg bg-indigo-600 px-3 text-white">Reload workspace</button></div>;
    return this.props.children;
  }
}

export const AppContent: React.FC = () => {
  const [apiToken, setApiToken] = useState(() => hostedOwnerSession ? '' : sessionStorage.getItem('algo_trading_api_token') || '');
  const [tokenDraft, setTokenDraft] = useState('');
  const [authRequired, setAuthRequired] = useState(() => hostedOwnerSession || sessionStorage.getItem('algo_trading_workspace_locked') === '1' || (import.meta.env.PROD && !isLoopbackHost(window.location.hostname)));
  const [authError, setAuthError] = useState('');
  const [checkingSession, setCheckingSession] = useState(hostedOwnerSession);
  const [authBusy, setAuthBusy] = useState(false);
  const [rememberDevice, setRememberDevice] = useState(true);
  const [pendingRevoke, setPendingRevoke] = useState(() => hostedOwnerSession && revokePending());
  useEffect(() => {
    let disposed=false;
    const onAuthRequired = () => { setAuthRequired(true); setApiToken(''); setAuthError('The private workspace requires a valid owner session. Unlock to continue.'); };
    window.addEventListener('algo_auth_required', onAuthRequired);
    if(hostedOwnerSession) {
      restoreOwnerSession().then(ok=>{if(!disposed&&ok) {setApiToken(ownerSessionIdentity()||'hosted');setAuthError('');}})
        .catch(()=>{if(!disposed)setAuthError('Unable to check the private session. Unlock again or retry later.');})
        .finally(()=>{if(!disposed)setCheckingSession(false);});
    }
    return () => { disposed=true; window.removeEventListener('algo_auth_required', onAuthRequired); };
  }, []);
  const saveApiToken = async (event: React.FormEvent) => {
    event.preventDefault();
    const token = tokenDraft.trim();
    if (!token || authBusy) return;
    if(hostedOwnerSession) {
      setAuthBusy(true);setAuthError('');setTokenDraft('');
      try { await unlockOwnerSession(token,rememberDevice);setApiToken(ownerSessionIdentity()||'hosted');setPendingRevoke(false); }
      catch(e){setAuthError(e instanceof Error?e.message:'Unable to unlock private workspace.');setPendingRevoke(revokePending());}
      finally{setAuthBusy(false);}
    } else {
      sessionStorage.setItem('algo_trading_api_token', token);
      sessionStorage.removeItem('algo_trading_workspace_locked');
      setApiToken(token);setTokenDraft('');setAuthError('');
    }
  };

  const lockWorkspace = () => {
    setTokenDraft('');setApiToken('');setAuthError('');setAuthRequired(true);
    // Drop private navigation-state drafts; keep the route and deep-link query.
    window.history.replaceState(null, '', window.location.pathname + window.location.search);
    if(hostedOwnerSession) {
      setAuthBusy(true);setPendingRevoke(true);
      // Clear module-level caches and mounted state before awaiting revocation.
      const revocation=lockOwnerSession();
      window.dispatchEvent(new Event('algo_auth_required'));
      setAuthError('');
      void revocation.then(()=>{setPendingRevoke(false);window.location.reload();})
        .catch(()=>{setAuthError('Locked on this device, but server sign-out could not be confirmed. Retry server lock.');})
        .finally(()=>setAuthBusy(false));
    } else {
      // Existing loopback/CLI-compatible workspace behavior.
      sessionStorage.removeItem('algo_trading_api_token');
      sessionStorage.setItem('algo_trading_workspace_locked', '1');
      window.dispatchEvent(new Event('algo_auth_required'));
      window.location.reload();
    }
  };
  if(import.meta.env.PROD && !isLoopbackHost(window.location.hostname) && window.location.protocol !== "https:") return <div role="alert" className="fixed inset-0 flex items-center justify-center bg-slate-950 p-4 text-sm text-amber-300">HTTPS is required to unlock this private workspace.</div>;
  if(checkingSession) return <div role="status" className="fixed inset-0 flex items-center justify-center bg-slate-950 p-4 text-sm text-slate-300">Checking private session…</div>;

  // Do not mount protected page loaders or the stream behind the login form.
  // Mounting afresh after authentication also reloads every page's initial data.
  if (authRequired && !apiToken) return (
    <div className="nitiarc-auth-shell fixed inset-0 z-[100] flex items-center justify-center bg-slate-950 overflow-y-auto p-4 sm:p-5">
      <form onSubmit={saveApiToken} className="w-full max-w-sm rounded-2xl border border-slate-700 bg-slate-900 p-5 sm:p-6 shadow-2xl">
        <BrandIdentity large subtitle="Algo Trading Workspace"/>
        <div className="nitiarc-auth-divider mt-5 mb-4 border-t border-slate-800"/>
        <span className="inline-flex items-center gap-1.5 mb-2 rounded-full border border-teal-900 bg-teal-950/50 px-2 py-1 text-[10px] font-semibold text-teal-200"><ShieldAlert className="h-3.5 w-3.5"/> Owner access</span>
        <h1 className="text-lg font-bold text-slate-100">Private workspace access</h1>
        <p className="mt-2 text-xs leading-relaxed text-slate-400">{hostedOwnerSession ? "Unlock with your owner API token. The token is never saved by the browser. Remembering this device lasts up to 7 days." : "Enter the owner API token. It is held only for this browser session and is never included in the frontend build."}</p>
        {authError && <p role="alert" className="mt-2 text-xs text-amber-400">{authError}</p>}
        {pendingRevoke && <button type="button" disabled={authBusy} onClick={lockWorkspace} className="mt-2 min-h-[44px] w-full rounded-lg border border-amber-700 text-sm text-amber-300">Retry server lock</button>}
        <label className="mt-4 block text-xs font-medium text-slate-300" htmlFor="api-token">API token</label>
        <input id="api-token" type="password" autoComplete="current-password" value={tokenDraft} disabled={authBusy || pendingRevoke} onChange={(event) => setTokenDraft(event.target.value)} className="mt-1 min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none focus:border-teal-400 focus:ring-1 focus:ring-teal-400" required />
        {hostedOwnerSession && <label className="mt-2 flex min-h-[44px] items-center gap-2 text-xs text-slate-300"><input type="checkbox" checked={rememberDevice} disabled={authBusy || pendingRevoke} onChange={event=>setRememberDevice(event.target.checked)} className="h-4 w-4 accent-teal-500"/> Keep me signed in on this device (7 days)</label>}
        <button type="submit" disabled={authBusy || pendingRevoke} className="mt-4 min-h-[44px] w-full rounded-lg bg-indigo-500 px-3 py-2 text-sm font-bold text-slate-950 hover:bg-indigo-400 focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-400">{authBusy ? "Please wait…" : "Unlock workspace"}</button>
        <p className="nitiarc-auth-note mt-4 text-[11px] leading-relaxed text-slate-400">Rules-based research and simulated paper activity. No broker order is placed by this workspace.</p>
      </form>
    </div>
  );
  return <Workspace key={apiToken || 'anonymous'} onLockWorkspace={lockWorkspace} />;
};

const Workspace: React.FC<{onLockWorkspace: () => void}> = ({onLockWorkspace}) => {
  const [currentMarket, setCurrentMarket] = useState<'IN' | 'US'>(() => {
    try {
      const saved = localStorage.getItem('algo_trading_market');
      if (saved === 'IN' || saved === 'US') return saved;
    } catch {}
    return 'IN';
  });

  const handleMarketChange = (newMarket: 'IN' | 'US') => {
    setCurrentMarket(newMarket);
    try {
      localStorage.setItem('algo_trading_market', newMarket);
    } catch {}
  };
  const [regime, setRegime] = useState<RegimeResult | null>(null);
  const [isStreaming, setIsStreaming] = useState(false);
  const [liveAlertToast, setLiveAlertToast] = useState<any | null>(null);
  const [isSearchOpen, setIsSearchOpen] = useState(false);
  const [isCustomAlertsOpen, setIsCustomAlertsOpen] = useState(false);
  const [globalChartSymbol, setGlobalChartSymbol] = useState<string | null>(null);
  const [globalChartMarket, setGlobalChartMarket] = useState<'IN' | 'US'>('IN');
  const [globalChartLogoExchange, setGlobalChartLogoExchange] = useState<string | null>(null);
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);

  // Preserve the selected Strategy Lab view and subtab in each workspace tab.
  const [activeTabs, setActiveTabs] = useState<WorkspaceTab[]>([
    { id: 'overview', label: 'Overview & scanner', to: '/' },
    { id: 'watchlist', label: 'Watchlist & quotes', to: '/watchlist' },
  ]);
  const [activeTabId, setActiveTabId] = useState<string>('overview');

  const navigate = useNavigate();
  const location = useLocation();

  useEffect(() => {
    const match = ALL_NAV_ITEMS.find(item => matchesNavItem(item, location.pathname, location.search));
    if (!match) return;
    const id = workspaceTabId(match);
    const to = location.pathname + location.search;
    setActiveTabs(previous => {
      const existing = previous.find(tab => tab.id === id);
      if (existing) return existing.to === to ? previous : previous.map(tab => tab.id === id ? { ...tab, to } : tab);
      return [...previous, { id, label: match.label, to, closable: true }];
    });
    setActiveTabId(id);
    setGlobalChartSymbol(null);
    setIsMobileMenuOpen(false);
  }, [location.pathname, location.search]);

  const handleSelectTab = (tabId: string) => {
    const tab = activeTabs.find(t => t.id === tabId);
    if (!tab) return;
    setActiveTabId(tabId);
    if (tab.to) {
      setGlobalChartSymbol(null);
      navigate(tab.to);
    } else if (tab.symbol) {
      setGlobalChartMarket(tab.market ?? currentMarket);
      setGlobalChartSymbol(tab.symbol);
      setGlobalChartLogoExchange(tab.logoExchange ?? null);
    }
  };

  const closeGlobalChart = () => {
    setGlobalChartSymbol(null);
    const current = ALL_NAV_ITEMS.find(item => matchesNavItem(item, location.pathname, location.search));
    if (current) setActiveTabId(workspaceTabId(current));
  };

  const handleCloseTab = (tabId: string) => {
    const next = activeTabs.filter(tab => tab.id !== tabId);
    setActiveTabs(next);
    if (activeTabId !== tabId) return;
    const current = ALL_NAV_ITEMS.find(item => matchesNavItem(item, location.pathname, location.search));
    const fallback = next.find(tab => current && tab.id === workspaceTabId(current)) || next[next.length - 1];
    if (!fallback) return;
    if (fallback.to) {
      setGlobalChartSymbol(null);
      navigate(fallback.to);
    } else if (fallback.symbol) {
      setGlobalChartMarket(fallback.market ?? currentMarket);
      setGlobalChartSymbol(fallback.symbol);
      setGlobalChartLogoExchange(fallback.logoExchange ?? null);
    }
    setActiveTabId(fallback.id);
  };

  const handleOpenChartTab = (symbol: string, logoExchange?: string | null) => {
    const tabId = `chart-${currentMarket}-${symbol}`;
    setActiveTabs(prev => prev.some(tab => tab.id === tabId)
      ? prev.map(tab => tab.id === tabId && logoExchange ? { ...tab, logoExchange } : tab) : [...prev, { id: tabId, label: symbol, symbol, market: currentMarket, logoExchange, closable: true }]);
    setActiveTabId(tabId);
    setGlobalChartMarket(currentMarket);
    setGlobalChartSymbol(symbol);
    setGlobalChartLogoExchange(logoExchange ?? null);
  };

  const handleAddToWatchlist = async (symbol: string) => {
    try {
      const lists = await apiClient.getWatchlists(currentMarket);
      const targetList = lists?.[0];
      if (targetList) {
        await apiClient.addWatchlistItem(targetList.id, { symbol, notes: 'Added via Quick Search' });
        alert(`Added ${symbol} to watchlist "${targetList.name}"!`);
      }
    } catch (e) {
      alert(`Error adding ${symbol} to watchlist: ` + e);
    }
  };

  const fetchRegime = async () => {
    try {
      setIsRefreshing(true);
      const data = await apiClient.getRegime(currentMarket);
      setRegime(data);
    } catch (e) {
      console.error('Error fetching regime:', e);
    } finally {
      setIsRefreshing(false);
    }
  };

  useEffect(() => {
    fetchRegime();
    // 60s periodic refresh for regime (paused when tab hidden or outside market hours)
    const interval = setInterval(() => {
      if (isTabVisible() && isMarketOpenClient(currentMarket)) {
        fetchRegime();
      }
    }, 60000);

    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible' && isMarketOpenClient(currentMarket)) {
        fetchRegime();
      }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);

    return () => {
      clearInterval(interval);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [currentMarket]);

  // Global keyboard shortcut for Quick Search (Ctrl/Cmd + K)
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setIsSearchOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  // Connect to SSE and retry boundedly on disconnect, but stop on an auth failure.
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let retryDelay = 5000;
    const consumeStream = async () => {
      let reconnect = true;
      try {
        const response = await apiFetch(`${API_BASE}/stream`, { headers: { Accept: 'text/event-stream' }, signal: controller.signal });
        if (response.status === 401) { reconnect = false; return; }
        if (!response.ok || !response.body) throw new Error(`Stream unavailable (${response.status})`);
        if (!active) return;
        setIsStreaming(true);
        retryDelay = 5000;
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        while (active) {
          const { value, done } = await reader.read();
          if (done) break;
          if (!active) break;
          buffer += decoder.decode(value, { stream: true });
          const messages = buffer.split(/\r?\n\r?\n/);
          buffer = messages.pop() || '';
          for (const message of messages) {
            const data = message.split(/\r?\n/).filter((line) => line.startsWith('data:')).map((line) => line.slice(5).trim()).join('\n');
            if (!data) continue;
            try {
              const payload = JSON.parse(data);
              if (payload.type && payload.type !== 'CONNECTED') {
                setLiveAlertToast(payload);
                setTimeout(() => setLiveAlertToast(null), 8000);
              }
            } catch { /* ignore heartbeat or malformed event */ }
          }
        }
      } catch { /* reconnect below unless unmounted */ }
      finally {
        if (active) {
          setIsStreaming(false);
          if (reconnect) {
            retryTimer = setTimeout(() => void consumeStream(), retryDelay);
            retryDelay = Math.min(retryDelay * 2, 30000);
          }
        }
      }
    };
    void consumeStream();
    return () => {
      active = false;
      controller.abort();
      if (retryTimer) clearTimeout(retryTimer);
    };
  }, []);

  // Header search is a chart launcher; a catalog result need not belong to any watchlist.
  const handleSelectSymbol = handleOpenChartTab;

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col lg:flex-row font-sans overflow-x-clip">
      <a href="#workspace-content" className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-[80] focus:bg-indigo-600 focus:text-white focus:p-3 focus:rounded-md">Skip to workspace content</a>
      {/* Left Sidebar (OpenStock Institutional Layout) */}
      <Sidebar
        currentMarket={currentMarket}
        onOpenSearch={() => setIsSearchOpen(true)}
        onSelectStock={handleOpenChartTab}
        isMobileOpen={isMobileMenuOpen}
        onCloseMobile={() => setIsMobileMenuOpen(false)}
        feedStatus={isStreaming ? 'LIVE' : 'DELAYED'}
      />

      {/* Main Terminal Shell */}
      <div className="flex-1 flex flex-col min-w-0 w-full">
        {/* Sticky Topbar with Workspace Tabs & Market Controls */}
        <Topbar
          currentMarket={currentMarket}
          onMarketChange={handleMarketChange}
          regime={regime}
          isStreaming={isStreaming}
          onRefresh={fetchRegime}
          isRefreshing={isRefreshing}
          onOpenSearch={() => setIsSearchOpen(true)}
          onOpenCustomAlerts={() => setIsCustomAlertsOpen(true)}
          onToggleMobileMenu={() => setIsMobileMenuOpen(true)}
          isMobileMenuOpen={isMobileMenuOpen}
          activeTabs={activeTabs}
          activeTabId={activeTabId}
          onSelectTab={handleSelectTab}
          onCloseTab={handleCloseTab}
          onLockWorkspace={onLockWorkspace}
        />

        {/* Quick Search Modal (Ctrl/Cmd+K) */}
        {isSearchOpen && <WorkspaceErrorBoundary><QuickSearchModal
          isOpen={isSearchOpen}
          onClose={() => setIsSearchOpen(false)}
          currentMarket={currentMarket}
          onSelectSymbol={handleSelectSymbol}
          onOpenChart={handleOpenChartTab}
          onAddToWatchlist={handleAddToWatchlist}
          onViewNews={(sym) => navigate(`/news?symbol=${encodeURIComponent(sym)}`)}
        /></WorkspaceErrorBoundary>}

        {/* Interactive Candlestick Chart Modal */}
        {globalChartSymbol && <WorkspaceErrorBoundary><Suspense fallback={<div className="fixed inset-0 z-50 flex flex-col items-center justify-center gap-4 bg-slate-950 text-slate-300"><p role="status" className="flex items-center gap-2 text-sm"><Loader2 className="h-5 w-5 animate-spin text-teal-400"/> Opening {globalChartSymbol} chart…</p><button type="button" onClick={closeGlobalChart} className="min-h-[44px] rounded-lg border border-slate-700 px-4 text-xs text-slate-200">Cancel opening chart</button></div>}><ChartModal
          isOpen={Boolean(globalChartSymbol)}
          onClose={closeGlobalChart}
          symbol={globalChartSymbol}
          logoExchange={globalChartLogoExchange}
          market={globalChartMarket}
        /></Suspense></WorkspaceErrorBoundary>}

        {/* Custom Price Alerts Modal */}
        {isCustomAlertsOpen && <WorkspaceErrorBoundary><Suspense fallback={<WorkspaceLoading />}><CustomAlertsModal
          isOpen={isCustomAlertsOpen}
          onClose={() => setIsCustomAlertsOpen(false)}
          currentMarket={currentMarket}
        /></Suspense></WorkspaceErrorBoundary>}

        {/* Live SSE Alert Toast Banner (Anti-Slop SVG, Zero Emojis) */}
        {liveAlertToast && (
          <div className="fixed bottom-6 right-6 z-50 max-w-sm bg-slate-900 border border-indigo-500/80 rounded-xl p-4 shadow-2xl animate-bounce">
            <div className="flex items-center justify-between mb-1">
              <span className="text-xs font-bold text-indigo-400 uppercase tracking-wider flex items-center gap-1.5">
                <Bell className="w-3.5 h-3.5 text-indigo-400" />
                Live Alert: {liveAlertToast.type}
              </span>
              <button
                onClick={() => setLiveAlertToast(null)}
                className="text-slate-400 hover:text-white text-xs"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
            <h4 className="text-sm font-bold text-white mb-1">{liveAlertToast.title}</h4>
            <p className="text-xs text-slate-300 line-clamp-2">{liveAlertToast.body}</p>
          </div>
        )}

        {/* Lab routes are India-only; the header market selector controls market data views. */}
        {["/strategy-lab", "/paper-trading", "/fno-signals"].includes(location.pathname) && <div className="px-3 sm:px-4 lg:px-6 pt-3 text-xs text-slate-400"><span className="rounded-md bg-indigo-950/50 border border-indigo-900 px-2 py-1 text-indigo-200">India-only | Paper mode</span></div>}
        {/* Primary Page Content Canvas */}
        <main id="workspace-content" tabIndex={-1} className="flex-1 max-w-[1600px] w-full mx-auto p-3 sm:p-4 lg:p-6 min-w-0">
          <WorkspaceErrorBoundary key={location.pathname}><Suspense fallback={<WorkspaceLoading />}><Routes>
            <Route path="/" element={<DashboardPage key={currentMarket} currentMarket={currentMarket} onMarketChange={handleMarketChange} />} />
            <Route path="/watchlist" element={<WatchlistPage currentMarket={currentMarket} />} />
            <Route path="/heatmap" element={<HeatmapPage currentMarket={currentMarket} onMarketChange={handleMarketChange} />} />
            <Route path="/positions" element={<PositionsPage currentMarket={currentMarket} />} />
            <Route path="/paper-trading" element={<PaperTradingPage />} />
            <Route path="/strategy-lab" element={<StrategyLabPage />} />
            <Route path="/fno-signals" element={<FnoSignalsPage />} />
            <Route path="/journal" element={<JournalPage />} />
            <Route path="/backtests" element={<BacktestsPage currentMarket={currentMarket} />} />
            <Route path="/news" element={<NewsPage currentMarket={currentMarket} />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/system" element={<SystemHealthPage />} />
          </Routes></Suspense></WorkspaceErrorBoundary>
        </main>

        {/* Persistent Institutional Risk Disclaimer Footer */}
        <footer className="border-t border-slate-900 bg-slate-950 px-4 py-3.5 text-center text-[11px] text-slate-500">
          <div className="max-w-[1600px] mx-auto">
            <span className="font-semibold text-teal-300/80">{BRAND_NAME}</span> · <strong>Mandatory Legal & Risk Disclaimer:</strong> Signals are rules-based decision support, not financial advice. All orders are manually placed by the owner at their broker. Past and backtested performance does not guarantee future results.
          </div>
          {logoDevEnabled && <a href="https://www.logo.dev" target="_blank" rel="noopener noreferrer" className="mt-1 inline-block text-slate-400 underline-offset-2 hover:underline">Logos provided by Logo.dev</a>}
        </footer>
      </div>
    </div>
  );
};

export const App: React.FC = () => {
  return (
    <BrowserRouter>
      <AppContent />
    </BrowserRouter>
  );
};
