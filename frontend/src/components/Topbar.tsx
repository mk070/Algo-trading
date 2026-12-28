import { VisibleStockQuote } from './VisibleStockQuote';
import React, { useEffect, useRef } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  Bell,
  CheckCircle2,
  ChevronRight,
  Menu,
  LockKeyhole,
  Plus,
  RefreshCw,
  Search,
  Star,
  X,
} from 'lucide-react';
import { RegimeResult } from '../types';
import { finiteQuoteNumber } from './Sidebar';

export interface WorkspaceTab {
  id: string;
  label: string;
  to?: string;
  symbol?: string;
  closable?: boolean;
}

interface TopbarProps {
  currentMarket: 'IN' | 'US';
  onMarketChange: (m: 'IN' | 'US') => void;
  regime?: RegimeResult | null;
  isStreaming: boolean;
  onRefresh?: () => void;
  isRefreshing?: boolean;
  onOpenSearch?: () => void;
  onOpenCustomAlerts?: () => void;
  onToggleMobileMenu?: () => void;
  isMobileMenuOpen?: boolean;
  activeTabs: WorkspaceTab[];
  activeTabId: string;
  onSelectTab: (tabId: string) => void;
  onCloseTab: (tabId: string) => void;
  onLockWorkspace?: () => void;
}

export const Topbar: React.FC<TopbarProps> = ({
  currentMarket,
  onMarketChange,
  regime,
  isStreaming,
  onRefresh,
  isRefreshing = false,
  onOpenSearch,
  onOpenCustomAlerts,
  onToggleMobileMenu,
  isMobileMenuOpen = false,
  activeTabs,
  activeTabId,
  onSelectTab,
  onCloseTab,
  onLockWorkspace,
}) => {
  const tabsRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const strip = tabsRef.current;
    const active = strip?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (!strip || !active) return;
    const outer = strip.getBoundingClientRect(), inner = active.getBoundingClientRect();
    if (inner.left < outer.left) strip.scrollLeft -= outer.left - inner.left;
    else if (inner.right > outer.right) strip.scrollLeft += inner.right - outer.right;
  }, [activeTabId, activeTabs.length]);

  const selectedRegime = regime?.market === currentMarket ? regime : null;
  const close = finiteQuoteNumber(selectedRegime?.last_close, true);

  const getRegimeColor = (status?: string) => {
    switch (status) {
      case 'BULLISH':
        return 'bg-emerald-950/80 text-emerald-400 border-emerald-800';
      case 'CAUTION':
        return 'bg-amber-950/80 text-amber-300 border-amber-800';
      case 'WEAK':
        return 'bg-rose-950/80 text-rose-400 border-rose-800';
      default:
        return 'bg-slate-900 text-slate-400 border-slate-800';
    }
  };

  return (
    <header className="sticky top-0 z-40 bg-slate-950/95 backdrop-blur border-b border-slate-800 px-2 sm:px-3 lg:px-4 flex flex-wrap lg:flex-nowrap items-center gap-x-2 gap-y-1 py-1.5 select-none">
      {onToggleMobileMenu && (
        <button onClick={onToggleMobileMenu} aria-label="Toggle Navigation Drawer" aria-expanded={isMobileMenuOpen} className="order-1 lg:hidden shrink-0 p-2 rounded-lg text-slate-300 hover:text-white hover:bg-slate-900 min-w-[44px] min-h-[44px] focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400">
          <Menu className="w-5 h-5" />
        </button>
      )}
      <div ref={tabsRef} aria-label="Open workspaces" className="order-3 lg:order-1 flex items-center gap-1 w-full lg:w-auto lg:flex-1 min-w-0 overflow-x-auto scrollbar-none border-t lg:border-t-0 border-slate-800/70 pt-1 lg:pt-0">
        {activeTabs.map(tab => {
          const isActive = activeTabId === tab.id;
          return <div key={tab.id} className={`flex items-center border rounded-lg shrink-0 ${isActive ? 'bg-slate-800 border-slate-700 text-white' : 'border-transparent text-slate-400 hover:bg-slate-900'}`}>
            <button type="button" onClick={() => onSelectTab(tab.id)} aria-pressed={isActive} className="flex items-center gap-1.5 px-2.5 py-2 min-h-[36px] text-xs font-semibold whitespace-nowrap rounded-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400">
              {tab.id === 'watchlist' && <Star className="w-3 h-3 text-amber-400 fill-amber-400 shrink-0" />} {tab.label}
            </button>
            {tab.closable && <button type="button" aria-label={`Close ${tab.label} workspace`} onClick={() => onCloseTab(tab.id)} className="p-2 rounded-md hover:bg-slate-700 hover:text-rose-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400"><X className="w-3.5 h-3.5" /></button>}
          </div>;
        })}
        {onOpenSearch && <button onClick={onOpenSearch} type="button" aria-label="Search stocks" title="Search stocks (Ctrl+K)" className="p-2 rounded-lg text-slate-400 hover:text-white hover:bg-slate-900 transition shrink-0 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400"><Search className="w-4 h-4" /></button>}
      </div>

      {/* Market controls remain accessible alongside the mobile navigation button. */}
      <div className="order-2 flex items-center gap-1.5 sm:gap-2 shrink-0 ml-auto">
        {/* OpenStock Market Selector Pills */}
        <div className="flex items-center bg-slate-900 border border-slate-800 rounded-lg p-0.5 text-xs font-semibold">
          <button
            onClick={() => onMarketChange('US')} aria-label="United States" aria-pressed={currentMarket === 'US'}
            className={`flex items-center gap-1.5 px-2 sm:px-2.5 py-2 rounded-md transition-all focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400 ${
              currentMarket === 'US'
                ? 'bg-indigo-950 text-indigo-300 border border-indigo-700/80 font-bold shadow-sm'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <span
              className={`w-1.5 h-1.5 rounded-full ${
                currentMarket === 'US' ? 'bg-indigo-400' : 'bg-slate-500'
              }`}
            ></span>
            <span className="hidden sm:inline">United States</span>
            <span className="sm:hidden font-mono text-[11px]">US</span>
          </button>
          <button
            onClick={() => onMarketChange('IN')} aria-label="India" aria-pressed={currentMarket === 'IN'}
            className={`flex items-center gap-1.5 px-2 sm:px-2.5 py-2 rounded-md transition-all focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400 ${
              currentMarket === 'IN'
                ? 'bg-indigo-950 text-indigo-300 border border-indigo-700/80 font-bold shadow-sm'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <span
              className={`w-1.5 h-1.5 rounded-full ${
                currentMarket === 'IN' ? 'bg-indigo-400' : 'bg-slate-500'
              }`}
            ></span>
            <span className="hidden sm:inline">India</span>
            <span className="sm:hidden font-mono text-[11px]">IN</span>
          </button>
        </div>

        {/* Regime Chip: last daily close, never an invented real-time index value. */}
        <div data-testid="topbar-regime" title={selectedRegime?.detail || 'Regime unavailable for the selected market'}
          className={`hidden xl:flex items-center gap-2 px-2.5 py-1 rounded-lg text-xs font-semibold border ${getRegimeColor(selectedRegime?.status)}`}>
          <span className="w-1.5 h-1.5 rounded-full bg-current"></span>
          <span>{currentMarket} {selectedRegime?.status || 'UNKNOWN'}</span>
          <span className="inline text-[11px] font-mono text-slate-400 border-l border-slate-700/60 pl-2">
            {selectedRegime?.index_symbol && close !== null
              ? `${selectedRegime.index_symbol.replace('^', '')} last close: ${close.toLocaleString(currentMarket === 'IN' ? 'en-IN' : 'en-US', { maximumFractionDigits: 2 })}`
              : 'Index close unavailable'}
          </span>
          {currentMarket === 'IN' && <VisibleStockQuote symbol='NIFTY' market='IN' priority={2}/>}
        </div>

        {/* Custom Price Alerts Trigger */}
        {onOpenCustomAlerts && (
          <button
            onClick={onOpenCustomAlerts}
            className="p-2.5 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-800 text-slate-300 hover:text-amber-300 transition"
            title="Custom Price Alerts" aria-label="Custom Price Alerts"
          >
            <Bell className="w-4 h-4 text-amber-400" />
          </button>
        )}

        {onLockWorkspace && <button type="button" onClick={onLockWorkspace} title="Lock workspace" aria-label="Lock workspace" className="min-w-[44px] min-h-[44px] p-2 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-800 text-slate-300 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400"><LockKeyhole className="w-4 h-4 mx-auto"/></button>}

        {/* Manual Refresh */}
        {onRefresh && (
          <button
            onClick={onRefresh}
            disabled={isRefreshing}
            className="p-2.5 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-800 text-slate-300 hover:text-white transition disabled:opacity-50"
            title="Refresh market regime" aria-label="Refresh market regime"
          >
            <RefreshCw className={`w-4 h-4 ${isRefreshing ? 'animate-spin text-indigo-400' : ''}`} />
          </button>
        )}
      </div>
    </header>
  );
};

