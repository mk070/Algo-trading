import React, { useEffect, useState } from 'react';
import { BrowserRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { Bell, ShieldAlert, Sparkles, X } from 'lucide-react';
import { Sidebar } from './components/Sidebar';
import { Topbar, WorkspaceTab } from './components/Topbar';
import { QuickSearchModal } from './components/QuickSearchModal';
import { CustomAlertsModal } from './components/CustomAlertsModal';
import { ChartModal } from './components/ChartModal';
import { ALL_NAV_ITEMS, matchesNavItem, workspaceTabId } from './components/navItems';
import { BacktestsPage } from './pages/BacktestsPage';
import { DashboardPage } from './pages/DashboardPage';
import { JournalPage } from './pages/JournalPage';
import { NewsPage } from './pages/NewsPage';
import { PositionsPage } from './pages/PositionsPage';
import { PaperTradingPage } from './pages/PaperTradingPage';
import { SettingsPage } from './pages/SettingsPage';
import { StrategyLabPage } from './pages/StrategyLabPage';
import { FnoSignalsPage } from './pages/FnoSignalsPage';
import { SystemHealthPage } from './pages/SystemHealthPage';
import { WatchlistPage } from './pages/WatchlistPage';
import { HeatmapPage } from './pages/HeatmapPage';
import { API_BASE, apiClient, apiFetch, isLoopbackHost } from './api/client';
import { RegimeResult } from './types';
import { isTabVisible, isMarketOpenClient } from './utils/polling';

export const AppContent: React.FC = () => {
  const [apiToken, setApiToken] = useState(() => sessionStorage.getItem('algo_trading_api_token') || '');
  const [tokenDraft, setTokenDraft] = useState('');
  const [authRequired, setAuthRequired] = useState(import.meta.env.PROD && !isLoopbackHost(window.location.hostname));
  const [authError, setAuthError] = useState(false);
  useEffect(() => {
    const onAuthRequired = () => { setAuthRequired(true); setApiToken(''); setAuthError(true); };
    window.addEventListener('algo_auth_required', onAuthRequired);
    return () => window.removeEventListener('algo_auth_required', onAuthRequired);
  }, []);
  const saveApiToken = (event: React.FormEvent) => {
    event.preventDefault();
    const token = tokenDraft.trim();
    if (!token) return;
    sessionStorage.setItem('algo_trading_api_token', token);
    setApiToken(token);
    setTokenDraft('');
    setAuthError(false);
  };

  // Do not mount protected page loaders or the stream behind the login form.
  // Mounting afresh after authentication also reloads every page's initial data.
  if (authRequired && !apiToken) return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center bg-slate-950 p-5">
      <form onSubmit={saveApiToken} className="w-full max-w-sm rounded-xl border border-slate-700 bg-slate-900 p-6 shadow-2xl">
        <ShieldAlert className="mb-3 h-6 w-6 text-amber-400" />
        <h1 className="text-base font-bold text-slate-100">Private workspace access</h1>
        <p className="mt-2 text-xs leading-relaxed text-slate-400">Enter the owner API token. It is held only for this browser session and is never included in the frontend build.</p>
        {authError && <p role="alert" className="mt-2 text-xs text-amber-400">The API requires a valid token. Enter your owner token to retry.</p>}
        <label className="mt-4 block text-xs font-medium text-slate-300" htmlFor="api-token">API token</label>
        <input id="api-token" type="password" autoComplete="current-password" value={tokenDraft} onChange={(event) => setTokenDraft(event.target.value)} className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none focus:border-indigo-400" required />
        <button type="submit" className="mt-4 w-full rounded-lg bg-indigo-500 px-3 py-2 text-xs font-bold text-slate-950">Unlock workspace</button>
      </form>
    </div>
  );
  return <Workspace key={apiToken || 'anonymous'} />;
};

const Workspace: React.FC = () => {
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
      setGlobalChartSymbol(tab.symbol);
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
    } else if (fallback.symbol) setGlobalChartSymbol(fallback.symbol);
    setActiveTabId(fallback.id);
  };

  const handleOpenChartTab = (symbol: string) => {
    const tabId = `chart-${symbol}`;
    if (!activeTabs.some((t) => t.id === tabId)) {
      setActiveTabs((prev) => [...prev, { id: tabId, label: symbol, symbol, closable: true }]);
    }
    setActiveTabId(tabId);
    setGlobalChartSymbol(symbol);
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

  const handleSelectSymbol = (symbol: string) => {
    navigate(`/watchlist?symbol=${encodeURIComponent(symbol)}`);
  };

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
        />

        {/* Quick Search Modal (Ctrl/Cmd+K) */}
        <QuickSearchModal
          isOpen={isSearchOpen}
          onClose={() => setIsSearchOpen(false)}
          currentMarket={currentMarket}
          onSelectSymbol={handleSelectSymbol}
          onOpenChart={handleOpenChartTab}
          onAddToWatchlist={handleAddToWatchlist}
          onViewNews={(sym) => navigate(`/news?symbol=${encodeURIComponent(sym)}`)}
        />

        {/* Interactive Candlestick Chart Modal */}
        <ChartModal
          isOpen={Boolean(globalChartSymbol)}
          onClose={closeGlobalChart}
          symbol={globalChartSymbol}
          market={currentMarket}
        />

        {/* Custom Price Alerts Modal */}
        <CustomAlertsModal
          isOpen={isCustomAlertsOpen}
          onClose={() => setIsCustomAlertsOpen(false)}
          currentMarket={currentMarket}
        />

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
        {["/strategy-lab", "/paper-trading", "/fno-signals"].includes(location.pathname) && <div className="px-3 sm:px-4 lg:px-6 pt-3 text-xs text-slate-400"><span className="rounded-md bg-indigo-950/50 border border-indigo-900 px-2 py-1 text-indigo-200">India-only paper workspace</span></div>}
        {/* Primary Page Content Canvas */}
        <main id="workspace-content" tabIndex={-1} className="flex-1 max-w-[1600px] w-full mx-auto p-3 sm:p-4 lg:p-6 min-w-0">
          <Routes>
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
          </Routes>
        </main>

        {/* Persistent Institutional Risk Disclaimer Footer */}
        <footer className="border-t border-slate-900 bg-slate-950 px-4 py-3.5 text-center text-[11px] text-slate-500">
          <div className="max-w-[1600px] mx-auto">
            <strong>Mandatory Legal & Risk Disclaimer:</strong> Signals are rules-based decision support, not financial advice. All orders are manually placed by the owner at their broker. Past and backtested performance does not guarantee future results.
          </div>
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
