import { exchangeLabel } from '../utils/exchangeLabel';
import { VisibleStockQuote } from './VisibleStockQuote';
import { StockLogo } from './StockLogo';
import React, { useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { LineChart, Loader2, Newspaper, Search, Star, X } from 'lucide-react';
import { apiClient } from '../api/client';

interface SearchResult {
  symbol: string;
  name: string;
  sector: string;
  market: string;
  exchange?: string | null;
  price?: number | null;
  freshness?: string;
  realtime?: boolean;
  source?: string | null;
}

interface QuickSearchModalProps {
  isOpen: boolean;
  onClose: () => void;
  currentMarket: 'IN' | 'US';
  onSelectSymbol: (symbol: string, logoExchange?: string | null) => void;
  onOpenChart?: (symbol: string, logoExchange?: string | null) => void;
  onAddToWatchlist?: (symbol: string) => void;
  onViewNews?: (symbol: string) => void;
}

type SearchState =
  | { key: string; status: 'ready'; results: SearchResult[] }
  | { key: string; status: 'error'; results: [] };

const actionClass = 'inline-flex h-11 w-11 shrink-0 touch-manipulation items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-slate-800 hover:text-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-400';

export const QuickSearchModal: React.FC<QuickSearchModalProps> = ({
  isOpen,
  onClose,
  currentMarket,
  onSelectSymbol,
  onOpenChart,
  onAddToWatchlist,
  onViewNews,
}) => {
  const [query, setQuery] = useState('');
  const [response, setResponse] = useState<SearchState | null>(null);
  const [retry, setRetry] = useState(0);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [viewport, setViewport] = useState<{ top: number; height: number } | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const resultRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const titleId = useId();
  const normalizedQuery = query.trim();
  const searchKey = `${currentMarket}:${normalizedQuery}:${retry}`;
  const activeResponse = response?.key === searchKey ? response : null;
  const loading = Boolean(normalizedQuery) && !activeResponse;
  const failed = activeResponse?.status === 'error';
  const results = activeResponse?.results || [];

  useEffect(() => {
    if (!isOpen) return;
    const dialog = dialogRef.current;
    const active = document.activeElement;
    if (active instanceof HTMLElement && !dialog?.contains(active)) openerRef.current = active;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    inputRef.current?.focus({ preventScroll: true });
    const visualViewport = window.visualViewport;
    const updateViewport = () => {
      if (!visualViewport) return;
      // Touch keyboards can shrink the visual viewport without changing vh.
      setViewport({ top: visualViewport.offsetTop, height: visualViewport.height });
    };
    updateViewport();
    visualViewport?.addEventListener('resize', updateViewport);
    visualViewport?.addEventListener('scroll', updateViewport);
    window.dispatchEvent(new Event('chart-modal-stack'));
    return () => {
      document.body.style.overflow = previousOverflow;
      visualViewport?.removeEventListener('resize', updateViewport);
      visualViewport?.removeEventListener('scroll', updateViewport);
      window.dispatchEvent(new Event('chart-modal-stack'));
    };
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen || !normalizedQuery) return;
    let active = true;
    const timer = window.setTimeout(async () => {
      try {
        const matches = await apiClient.searchSymbols(normalizedQuery, currentMarket, currentMarket !== 'IN');
        if (!active) return; // Never let a slower previous query become tappable.
        if (!Array.isArray(matches)) throw new Error('Invalid search response');
        setResponse({ key: searchKey, status: 'ready', results: matches });
        setSelectedIndex(0);
      } catch {
        if (active) setResponse({ key: searchKey, status: 'error', results: [] });
      }
    }, 200);
    return () => { active = false; window.clearTimeout(timer); };
  }, [isOpen, normalizedQuery, currentMarket, searchKey]);

  const dismiss = () => {
    const opener = openerRef.current;
    onClose();
    // Restore only after dismissing, not when handing focus to a newly opened chart.
    queueMicrotask(() => {
      if (opener?.isConnected && opener.getClientRects().length) opener.focus({ preventScroll: true });
    });
  };

  const openChart = (symbol: string, logoExchange?: string | null) => {
    // Submit exactly the selected catalog identity; chart opening is not a
    // watchlist lookup and must work for instruments not yet in a watchlist.
    (onOpenChart ?? onSelectSymbol)(symbol, logoExchange);
    onClose();
  };

  const moveSelection = (delta: number) => {
    if (!results.length) return;
    const next = (selectedIndex + delta + results.length) % results.length;
    setSelectedIndex(next);
    resultRefs.current[next]?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  };

  const handleInputKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      moveSelection(e.key === 'ArrowDown' ? 1 : -1);
    } else if (e.key === 'Enter' && results[selectedIndex] && !e.nativeEvent.isComposing) {
      e.preventDefault();
      openChart(results[selectedIndex].symbol, results[selectedIndex].exchange);
    }
  };

  const handleDialogKey = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      dismiss();
    } else if (e.key === 'Tab' && dialogRef.current) {
      const focusables = Array.from(dialogRef.current.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled])'))
        .filter(element => element.getClientRects().length > 0);
      const first = focusables[0], last = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === first && last) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last && first) {
        e.preventDefault();
        first.focus();
      }
    }
  };

  if (!isOpen) return null;

  return createPortal(
    <div
      className="fixed inset-x-0 top-0 z-[90] flex h-[100dvh] items-start justify-center overflow-hidden overscroll-contain bg-slate-950/80 px-2 pb-2 pt-2 backdrop-blur-sm sm:px-4 sm:pt-[min(8vh,4rem)]"
      style={viewport ? { top: viewport.top, height: viewport.height } : undefined}
      onClick={e => { if (e.target === e.currentTarget) dismiss(); }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onKeyDown={handleDialogKey}
        className="flex max-h-full w-full max-w-xl min-w-0 flex-col overflow-hidden rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl"
      >
        <div className="flex shrink-0 items-center justify-between gap-2 px-3 py-1 sm:px-4">
          <div className="min-w-0">
            <h2 id={titleId} className="text-sm font-bold text-slate-100">Instrument search</h2>
            <p className="text-[11px] text-slate-400">Jump directly to any listed chart</p>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <span className="rounded-md border border-teal-800 bg-teal-950/60 px-2 py-1 text-[10px] font-semibold text-teal-300">{currentMarket === 'IN' ? 'India' : 'US'}</span>
            <button type="button" onClick={dismiss} aria-label="Close search" title="Close search (Esc)" className={actionClass}><X className="h-5 w-5"/></button>
          </div>
        </div>

        <div className="mx-3 mb-2 flex shrink-0 items-center gap-2 rounded-xl border border-slate-700 bg-slate-950 px-3 focus-within:border-teal-500 sm:mx-4">
          <Search className="h-5 w-5 shrink-0 text-teal-300" />
          <input
            ref={inputRef}
            type="search"
            aria-label="Search symbol or company name"
            value={query}
            onChange={e => {
              const next = e.target.value;
              setQuery(next);
              if (next.trim() !== normalizedQuery) { setResponse(null); setSelectedIndex(0); }
            }}
            onKeyDown={handleInputKey}
            placeholder={`Search ${currentMarket === 'IN' ? 'India' : 'US'} symbols or company names...`}
            autoComplete="off"
            autoCorrect="off"
            spellCheck={false}
            enterKeyHint="search"
            className="min-h-[48px] min-w-0 flex-1 appearance-none [&::-webkit-search-cancel-button]:hidden bg-transparent text-base text-slate-100 placeholder:text-slate-500 focus:outline-none sm:text-sm"
          />
          {query && <button type="button" aria-label="Clear search" onClick={() => { setQuery(''); setResponse(null); setSelectedIndex(0); inputRef.current?.focus(); }} className={actionClass}><X className="h-4 w-4"/></button>}
        </div>

        <div aria-live="polite" className="flex shrink-0 items-center justify-between gap-2 border-y border-slate-800/90 bg-slate-950/50 px-3 py-2 text-[11px] text-slate-400 sm:px-4">
          <span className="font-semibold text-slate-300">{loading ? 'Searching…' : failed ? 'Search unavailable' : normalizedQuery ? `${results.length} result${results.length === 1 ? '' : 's'}` : 'Find an instrument'}</span>
          <span>Open chart <LineChart className="ml-0.5 inline-block h-3.5 w-3.5 text-teal-300"/></span>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden overscroll-contain p-1.5 sm:max-h-[54dvh]">
          {loading && <div role="status" className="flex items-center justify-center gap-2 p-5 text-xs text-slate-400"><Loader2 className="h-4 w-4 animate-spin text-teal-400"/> Searching {currentMarket} catalog…</div>}
          {failed && <div className="space-y-2 p-5 text-center text-xs text-slate-400"><p>Unable to search right now. Please retry.</p><button type="button" onClick={() => setRetry(v => v + 1)} className="min-h-[44px] rounded-lg border border-slate-600 px-4 font-semibold text-slate-200 hover:bg-slate-800">Retry search</button></div>}
          {!loading && !failed && normalizedQuery && !results.length && <div className="p-5 text-center text-xs text-slate-400">No matching instruments in {currentMarket} for <span className="break-all text-slate-200">“{normalizedQuery}”</span>.</div>}
          {!normalizedQuery && <div className="p-6 text-center text-xs text-slate-400">Type a ticker or company name to search.</div>}
          <ul aria-label="Matching instruments" className="space-y-1">
            {results.map((res, idx) => (
              <li key={res.symbol} className={`flex min-w-0 items-center gap-0.5 rounded-xl border px-1 transition-colors ${idx === selectedIndex ? 'border-teal-900 bg-teal-950/40' : 'border-transparent hover:bg-slate-800/70'}`}>
                {/* Main row and auxiliary actions are siblings: a full-size native button
                    gets touch/click/keyboard events without nested event propagation. */}
                <button
                  ref={element => { resultRefs.current[idx] = element; }}
                  type="button"
                  aria-label={`Open ${res.symbol} chart`}
                  title="Open candlestick chart"
                  onPointerEnter={e => { if (e.pointerType === 'mouse') setSelectedIndex(idx); }}
                  onFocus={() => setSelectedIndex(idx)}
                  onClick={() => openChart(res.symbol, res.exchange)}
                  className="flex min-h-[60px] min-w-0 flex-1 touch-manipulation items-center gap-2 rounded-lg px-2 py-2 text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-400"
                >
                  <StockLogo symbol={res.symbol} market={currentMarket} exchange={res.exchange} size={28} />
                  <div className="min-w-0 flex-1">
                    <div className="flex min-w-0 items-center gap-1.5">
                      <span className="truncate font-mono text-sm font-bold text-slate-100">{res.symbol}</span>
                      <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">{res.exchange || exchangeLabel(res.symbol, res.market)}</span>
                    </div>
                    <span className="block truncate text-xs text-slate-400">{res.name}{res.sector ? ` · ${res.sector}` : ''}</span>
                    {currentMarket === 'IN' && <VisibleStockQuote symbol={res.symbol} market={currentMarket} priority={0}/>}
                  </div>
                  {currentMarket !== 'IN' && typeof res.price === 'number' && Number.isFinite(res.price) && (
                    <div className="shrink-0 text-right">
                      <span className="block font-mono text-xs font-bold text-slate-100">${res.price.toFixed(2)}</span>
                      {res.freshness && res.freshness !== 'UNAVAILABLE' && <span className={`text-[9px] font-semibold ${res.freshness === 'FRESH' ? 'text-emerald-400' : 'text-amber-400'}`}>{res.freshness}</span>}
                    </div>
                  )}
                  <LineChart aria-hidden="true" className="h-4 w-4 shrink-0 text-teal-300"/>
                </button>
                {onAddToWatchlist && <button type="button" onClick={() => onAddToWatchlist(res.symbol)} className={actionClass} aria-label={`Add ${res.symbol} to watchlist`} title="Add to watchlist"><Star className="h-4 w-4"/></button>}
                {onViewNews && <button type="button" onClick={() => { onViewNews(res.symbol); onClose(); }} className={actionClass} aria-label={`View ${res.symbol} news`} title="Inspect news & events"><Newspaper className="h-4 w-4"/></button>}
              </li>
            ))}
          </ul>
        </div>

        <div className="flex shrink-0 items-center justify-between gap-2 border-t border-slate-800 bg-slate-950/50 px-3 py-2 text-[11px] text-slate-400 sm:px-4">
          <span className="sm:hidden">Tap an instrument to open its chart</span>
          <span className="hidden sm:inline">Navigate ↑ / ↓ · Enter opens chart</span>
          <span className="hidden sm:inline">Esc to close</span>
        </div>
      </div>
    </div>,
    document.body
  );
};
