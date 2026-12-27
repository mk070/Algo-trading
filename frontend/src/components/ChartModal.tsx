import type { StrategyOverlay } from '../api/client';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { BarChart3, Layers, Loader2, Maximize2, Minimize2, X, Zap } from 'lucide-react';
import { CandleChart } from './CandleChart';
import { TradingViewRealtimeChart } from './TradingViewRealtimeChart';
import { tradingViewChartUrl } from '../utils/tradingView';
import { API_BASE, fetchJson, BarsHistory, CandleBar } from '../api/client';
import { TradeMarker, TradePosition, TradeSegment, marketPrice } from './chartTradeOverlay';

/** Identifies an actual recorded trade, not a generic stock or synthetic position. */
export interface TradeChartContext extends TradePosition {
  tradeId: number | string;
  tradeType: 'paper' | 'backtest' | 'holding' | 'fno';
  chartPath?: string;
  signal_date?: string | null;
  reason_text?: string | null;
}

interface TradeChartResponse {
  symbol?: string;
  bars: CandleBar[];
  markers?: TradeMarker[];
  segments?: TradeSegment[];
  trade_info?: TradePosition & { signal_date?: string | null; reason_text?: string | null; exit_reason?: string | null; status?: string | null; [key: string]: unknown };
  history?: (BarsHistory & { message?: string | null }) | null;
  provider?: string | null;
  timeframe?: string | null;
  status?: string | null;
  message?: string | null;
}

interface ChartModalProps {
  isOpen: boolean;
  onClose: () => void;
  symbol: string | null;
  market: 'IN' | 'US';
  trigger?: number;
  stop?: number;
  target?: number;
  tradeContext?: TradeChartContext;
  setupContext?: StrategyOverlay | null;
}

function resolveChartPath(context?: TradeChartContext): string | null {
  if (!context) return null;
  const path = context.chartPath || (context.tradeType === 'fno'
    ? `/fno/events/${encodeURIComponent(String(context.tradeId))}/chart`
    : `/lab/trade/${context.tradeType}/${encodeURIComponent(String(context.tradeId))}/chart`);
  if (!/^\/(lab|fno)\//.test(path) || path.includes('..')) return null;
  return path;
}

function chartUrl(path: string, fno: boolean, before?: string): string {
  const url = new URL(API_BASE + path, window.location.origin);
  if (!fno) {
    url.searchParams.set('before', '600');
    url.searchParams.set('after', '10');
    if (before) url.searchParams.set('history_before', before);
  }
  return url.toString();
}

function signedDate(value: unknown): string {
  if (typeof value !== 'string' || !value) return 'Not recorded';
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return 'Not recorded';
  return new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'medium', hour12: false }).format(date) + ' IST';
}

const priceLabel = (value: unknown, market: 'IN' | 'US') => marketPrice(value)
  ? (market === 'IN' ? '₹' : '$') + value.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  : 'Not recorded';

// Chart overlays lock the document root, independently of any drawer/modal
// that manages body overflow. Multiple chart instances can overlap without
// releasing the root lock early.
const openChartDialogs = new Set<HTMLElement>();
let previousRootOverflow = '';
const focusableSelector = 'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"]), iframe';
const visibleModal = () => Array.from(document.querySelectorAll<HTMLElement>('[role="dialog"][aria-modal="true"]'))
  .filter(dialog => dialog.getClientRects().length > 0 && !dialog.closest('[inert],[aria-hidden="true"]')).pop();
const chartFocusables = (dialog: HTMLElement) => Array.from(dialog.querySelectorAll<HTMLElement>(focusableSelector))
  .filter(control => control.tabIndex >= 0 && control.getClientRects().length > 0 && !control.closest('[inert],[aria-hidden="true"]'));

export const ChartModal: React.FC<ChartModalProps> = ({ isOpen, onClose, symbol, market, trigger, stop, target, tradeContext, setupContext }) => {
  const [isFullScreen, setIsFullScreen] = useState(Boolean(setupContext));
  const [chartMode, setChartMode] = useState<'STRATEGY' | 'TRADINGVIEW'>('STRATEGY');
  const [loaded, setLoaded] = useState<{ path: string; data: TradeChartResponse } | null>(null);
  const [error, setError] = useState<{ path: string; message: string } | null>(null);
  const [retry, setRetry] = useState(0);
  const closeRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const triggerFocusRef = useRef<HTMLElement | null>(null);
  const path = resolveChartPath(tradeContext);
  const fno = tradeContext?.tradeType === 'fno';
  const tradeData = loaded?.path === path ? loaded.data : null;
  const tradeError = error?.path === path ? error.message : null;
  const isTrade = !!tradeContext;
  const history = useMemo(() => tradeData?.history
    ? { ...tradeData.history, note: tradeData.history.note || tradeData.history.message } : null, [tradeData?.history]);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!isOpen || !dialog) return;
    const active = document.activeElement;
    if (active instanceof HTMLElement && !dialog.contains(active)) triggerFocusRef.current = active;
    if (openChartDialogs.size === 0) {
      previousRootOverflow = document.documentElement.style.overflow;
      document.documentElement.style.overflow = 'hidden';
    }
    openChartDialogs.add(dialog);
    (closeRef.current || dialog).focus({ preventScroll: true });
    const isTop = () => visibleModal() === dialog;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (!isTop()) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopImmediatePropagation();
        onCloseRef.current();
      }
      if (event.key !== 'Tab') return;
      const items = chartFocusables(dialog);
      const first = items[0] || dialog;
      const last = items[items.length - 1] || dialog;
      const current = document.activeElement;
      if (!dialog.contains(current) || (event.shiftKey && current === first) || (!event.shiftKey && current === last) || items.length === 0) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus({ preventScroll: true });
      }
    };
    const handleFocus = (event: FocusEvent) => {
      if (isTop() && event.target instanceof Node && !dialog.contains(event.target)) {
        (closeRef.current || dialog).focus({ preventScroll: true });
      }
    };
    document.addEventListener('keydown', handleKeyDown, true);
    document.addEventListener('focusin', handleFocus, true);
    return () => {
      document.removeEventListener('keydown', handleKeyDown, true);
      document.removeEventListener('focusin', handleFocus, true);
      openChartDialogs.delete(dialog);
      if (openChartDialogs.size === 0) document.documentElement.style.overflow = previousRootOverflow;
      // Defer focus restoration until React removes the dialog. Strict Mode
      // may immediately re-register the same node during its effect replay.
      queueMicrotask(() => {
        if (openChartDialogs.has(dialog)) return;
        const target = triggerFocusRef.current;
        triggerFocusRef.current = null;
        const top = visibleModal();
        if (target?.isConnected && target.getClientRects().length && (!top || top.contains(target))) {
          target.focus({ preventScroll: true });
        }
      });
    };
  }, [isOpen, symbol]);

  useEffect(() => {
    if (!isOpen || !path || !isTrade) return;
    const controller = new AbortController();
    setLoaded(null);
    setError(null);
    fetchJson<TradeChartResponse>(chartUrl(path, fno), { signal: controller.signal })
      .then(data => {
        if (controller.signal.aborted) return;
        if (!Array.isArray(data.bars)) throw new Error('The chart service did not return verified candles.');
        setLoaded({ path, data });
      })
      .catch(err => { if (!controller.signal.aborted) setError({ path, message: err.message || 'Failed to load trade chart' }); });
    return () => controller.abort();
  }, [isOpen, path, fno, isTrade, retry]);

  const loadHistory = useCallback(async (before: string, signal: AbortSignal) => {
    if (!path || fno) throw new Error('Older candles cannot be requested for this contract.');
    return fetchJson<TradeChartResponse>(chartUrl(path, false, before), { signal });
  }, [path, fno]);

  if (!isOpen || !symbol) return null;
  // Nulls in a returned record are authoritative; never manufacture target/entry
  // from a close, current quote or another strategy's overlay.
  const info = tradeData ? tradeData.trade_info || {} : tradeContext;
  const hasBars = !!tradeData?.bars?.length;
  const actualSymbol = tradeData?.symbol || symbol;
  const heading = isTrade ? 'TRADE VIEW' : 'MARKET CHART';
  const fields = info ? [
    { label: 'Signal', value: signedDate(info.signal_date), tone: 'text-violet-300' },
    { label: 'Entry', value: signedDate(info.entry_date), price: priceLabel(info.entry_price, market), tone: 'text-emerald-300' },
    { label: 'Saved stop', value: priceLabel(info.stop_price, market), tone: 'text-rose-300' },
    { label: 'Saved target', value: marketPrice(info.target_price) ? priceLabel(info.target_price, market) : 'No price target recorded', tone: 'text-cyan-300' },
    { label: 'Planned exit time', value: signedDate(info.planned_exit_date), tone: 'text-amber-300' },
    { label: 'Exit', value: signedDate(info.exit_date), price: priceLabel(info.exit_price, market), tone: 'text-blue-300' },
  ] : [];

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-0 sm:p-2 md:p-4 bg-slate-950/85 backdrop-blur-sm overscroll-contain" onClick={onClose}>
      <div ref={dialogRef} role="dialog" aria-modal="true" aria-label={`${heading}: ${actualSymbol}`} tabIndex={-1}
        className={`w-full min-h-0 max-h-[100dvh] ${isFullScreen ? 'h-[100dvh] sm:h-[96dvh] sm:max-w-[98vw]' : 'h-[100dvh] sm:h-[90dvh] sm:max-w-[92vw]'} sm:rounded-2xl bg-slate-900 border-0 sm:border border-slate-700/80 shadow-2xl overflow-hidden flex flex-col`}
        onClick={e => e.stopPropagation()}>
        <div className="flex flex-wrap items-center justify-between px-3 sm:px-5 py-2.5 border-b border-slate-800 bg-slate-900 gap-2 shrink-0">
          <div className="flex items-center gap-2 min-w-0">
            <div className="w-7 h-7 rounded-lg bg-indigo-950 border border-indigo-800 flex items-center justify-center text-indigo-400 shrink-0"><BarChart3 className="w-4 h-4"/></div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="font-bold text-white text-sm font-mono break-all">{actualSymbol}</h3>
                <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-slate-800 text-slate-300">{fno ? 'NSE F&O • recorded contract' : market === 'IN' ? 'NSE' : 'US'}</span>
                {isTrade && <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-indigo-900/50 text-indigo-300">{heading}</span>}
              </div>
            </div>
          </div>

          {!isTrade && market !== 'IN' && <div className="flex items-center bg-slate-950 rounded-lg border border-slate-800 p-0.5 text-xs">
            <button type="button" onClick={() => setChartMode('STRATEGY')} className={`px-3 py-1 rounded ${chartMode === 'STRATEGY' ? 'bg-indigo-600 text-white' : 'text-slate-400'}`}><Layers className="inline w-3 h-3 mr-1"/>Market history</button>
            <button type="button" onClick={() => setChartMode('TRADINGVIEW')} className={`px-3 py-1 rounded ${chartMode === 'TRADINGVIEW' ? 'bg-indigo-600 text-white' : 'text-slate-400'}`}><Zap className="inline w-3 h-3 mr-1"/>External TV reference</button>
          </div>}

          <div className="flex items-center gap-1">
            {!isTrade && <a href={tradingViewChartUrl(symbol, market)} target="_blank" rel="noreferrer" className="text-xs rounded border border-slate-700 px-2 py-1 text-slate-300">Open in TradingView</a>}
            <button type="button" onClick={() => setIsFullScreen(!isFullScreen)} className="w-11 h-11 inline-flex items-center justify-center rounded-lg text-slate-300 hover:bg-slate-800 focus-visible:outline focus-visible:outline-indigo-400" aria-label={isFullScreen ? 'Exit Full Screen' : 'Full Screen'} title={isFullScreen ? 'Exit Full Screen' : 'Full Screen'}>{isFullScreen ? <Minimize2 className="w-4 h-4"/> : <Maximize2 className="w-4 h-4"/>}</button>
            <button ref={closeRef} type="button" onClick={onClose} className="w-11 h-11 inline-flex items-center justify-center rounded-lg text-slate-300 hover:bg-slate-800 focus-visible:outline focus-visible:outline-indigo-400" aria-label="Close (Esc)" title="Close (Esc)"><X className="w-5 h-5"/></button>
          </div>
        </div>
        <div role="region" aria-label="Chart and recorded details, scroll vertically" tabIndex={0} className="overflow-y-auto overflow-x-hidden flex-1 bg-slate-950 min-h-0 overscroll-contain focus-visible:outline focus-visible:outline-indigo-400">
        {isTrade && <div className="px-3 sm:px-5 py-2 bg-slate-950/80 border-b border-slate-800" data-testid="trade-recorded-details">
          {info?.reason_text && <p className="text-xs text-slate-400 mb-2 break-words">{info.reason_text}</p>}
          <div className="text-[10px] uppercase tracking-wider text-slate-400 mb-1.5">Recorded paper trade • simulated, not broker execution</div>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 text-xs">
            {fields.map(field => <div key={field.label} className="rounded border border-slate-800 bg-slate-900/80 p-2 min-w-0 break-words">
              <div className="text-[10px] text-slate-400">{field.label}</div>
              <div className={`font-mono font-semibold ${field.tone}`}>{field.value}</div>
              {field.price !== undefined && <div className={`font-mono ${field.tone}`}>{field.price}</div>}
            </div>)}
          </div>
          <div className="mt-1 text-[11px] text-slate-400">{typeof tradeData?.trade_info?.exit_reason === 'string' ? `Exit reason: ${tradeData.trade_info.exit_reason}. ` : ''}Risk/reward shading uses only recorded levels. A planned session exit is not a price target.</div>
          {history?.note && <div className="mt-1 text-[11px] text-amber-300">{history.note}</div>}
        </div>}
        <div className="p-1 sm:p-3 bg-slate-950 min-w-0">
          {isTrade ? (
            !path ? <p role="alert" className="text-red-300 text-sm p-4">Invalid recorded trade identity.</p>
            : tradeError ? <div role="alert" className="text-red-300 text-sm p-5"><p>{tradeError}</p><button type="button" onClick={() => setRetry(x => x + 1)} className="mt-3 rounded bg-slate-800 px-3 py-2">Retry chart</button></div>
            : !tradeData ? <div className="flex items-center justify-center h-full text-slate-400"><Loader2 className="animate-spin w-5 h-5 mr-2"/>Loading trade chart.</div>
            : !hasBars ? <div role="status" className="text-slate-300 text-center p-8"><p>No verified candles for this recorded trade.</p><p className="text-xs text-slate-400 mt-2">{history?.note || tradeData.message || 'The recorded details remain available; no proxy chart or fabricated bars are shown.'}</p></div>
            : <CandleChart key={path} symbol={actualSymbol} market={market}
                initialTimeframe={tradeData.timeframe || (fno ? '15m' : '1D')} bars={tradeData.bars}
                auditMode history={history} provider={tradeData.provider || history?.source} historyLoader={fno ? undefined : loadHistory}
                fullHeight={isFullScreen} tradeMarkers={tradeData.markers} tradeSegments={tradeData.segments} tradePosition={tradeData.trade_info || null}/>
          ) : market !== 'IN' && chartMode === 'TRADINGVIEW'
            ? <TradingViewRealtimeChart symbol={symbol} market={market} height="100%"/>
            : <CandleChart key={`${market}:${symbol}:${setupContext?.signal_id ?? 'stock'}`} symbol={symbol} market={market} trigger={trigger} stop={stop} target={target} strategyOverlay={setupContext} fullHeight={isFullScreen}/>}
        </div>
        </div>
      </div>
    </div>
  );
};
