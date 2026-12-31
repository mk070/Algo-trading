import './chartViewport.css';
import { exchangeLabel } from '../utils/exchangeLabel';
import type { StrategyOverlay } from '../api/client';
import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { BarChart3, ExternalLink, Loader2, Maximize2, Minimize2, X } from 'lucide-react';
import { CandleChart } from './CandleChart';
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
  logoExchange?: string | null;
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

export const ChartModal: React.FC<ChartModalProps> = ({ isOpen, onClose, symbol, market, logoExchange, trigger, stop, target, tradeContext, setupContext }) => {
  const [isFullScreen, setIsFullScreen] = useState(false);
  const [showRecordedDetails,setShowRecordedDetails] = useState(false);
  const recordedDetailsId = useId();
  const fullscreenIntent = useRef(false);
  const nativeFullscreen = useRef(false);
  const [liveVisible,setLiveVisible]=useState(false);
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
  useEffect(()=>setShowRecordedDetails(false),[isOpen,path,symbol]);
  const history = useMemo(() => tradeData?.history
    ? { ...tradeData.history, note: tradeData.history.note || tradeData.history.message } : null, [tradeData?.history]);
  const onCloseRef = useRef(onClose);
  const leaveFullscreen = useCallback(() => {
    fullscreenIntent.current = false;
    setIsFullScreen(false);
    if (document.fullscreenElement === dialogRef.current && document.exitFullscreen) {
      void document.exitFullscreen().catch(() => {});
    }
  }, []);
  const closeChart = useCallback(() => {
    leaveFullscreen();
    onClose();
  }, [leaveFullscreen, onClose]);
  onCloseRef.current = closeChart;
  const toggleFullscreen = () => {
    if (fullscreenIntent.current) { leaveFullscreen(); return; }
    const dialog = dialogRef.current;
    if (!dialog) return;
    fullscreenIntent.current = true;
    setIsFullScreen(true); // CSS immersive fallback also works on mobile Safari.
    if (document.fullscreenEnabled && typeof dialog.requestFullscreen === 'function' && !document.fullscreenElement) {
      void dialog.requestFullscreen().then(() => {
        if (!fullscreenIntent.current && document.fullscreenElement === dialog) void document.exitFullscreen().catch(() => {});
      }).catch(() => {}); // Permission/unsupported API: stay CSS immersive.
    }
  };
  useEffect(() => {
    if (!isOpen) { setIsFullScreen(false); setShowRecordedDetails(false); return; }
    const dialog = dialogRef.current;
    const onFullscreenChange = () => {
      if (document.fullscreenElement === dialog) {
        nativeFullscreen.current = true;
      } else if (nativeFullscreen.current) {
        nativeFullscreen.current = false;
        fullscreenIntent.current = false;
        setIsFullScreen(false);
      }
    };
    document.addEventListener('fullscreenchange', onFullscreenChange);
    return () => {
      document.removeEventListener('fullscreenchange', onFullscreenChange);
      fullscreenIntent.current = false;
      nativeFullscreen.current = false;
      if (document.fullscreenElement === dialog && document.exitFullscreen) void document.exitFullscreen().catch(() => {});
    };
  }, [isOpen]);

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
    const updateLiveVisibility=()=>setLiveVisible(isTop());
    window.addEventListener('chart-modal-stack',updateLiveVisibility);
    window.dispatchEvent(new Event('chart-modal-stack'));
    const handleKeyDown = (event: KeyboardEvent) => {
      if (!isTop()) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopImmediatePropagation();
        if (fullscreenIntent.current) leaveFullscreen();
        else onCloseRef.current();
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
      window.removeEventListener('chart-modal-stack',updateLiveVisibility);
      openChartDialogs.delete(dialog);
      if (openChartDialogs.size === 0) document.documentElement.style.overflow = previousRootOverflow;
      // Defer focus restoration until React removes the dialog. Strict Mode
      // may immediately re-register the same node during its effect replay.
      queueMicrotask(() => {
        window.dispatchEvent(new Event('chart-modal-stack'));
        if (openChartDialogs.has(dialog)) return;
        const target = triggerFocusRef.current;
        triggerFocusRef.current = null;
        const top = visibleModal();
        if (target?.isConnected && target.getClientRects().length && (!top || top.contains(target))) {
          target.focus({ preventScroll: true });
        }
      });
    };
  }, [isOpen, symbol, leaveFullscreen]);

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
  const exactContract=tradeData?.trade_info?.contract;
  const verifiedDrawingInstrument=fno&&typeof exactContract==='object'&&exactContract!==null&&'instrument_key' in exactContract&&typeof exactContract.instrument_key==='string'?exactContract.instrument_key:null;
  const heading = isTrade ? 'TRADE VIEW' : 'MARKET CHART';
  const fields = info ? [
    { label: 'Signal', value: signedDate(info.signal_date), tone: 'text-violet-300' },
    { label: 'Entry', value: signedDate(info.entry_date), price: priceLabel(info.entry_price, market), tone: 'text-emerald-300' },
    { label: 'Saved stop', value: priceLabel(info.stop_price, market), tone: 'text-rose-300' },
    { label: 'Saved target', value: marketPrice(info.target_price) ? priceLabel(info.target_price, market) : 'No price target recorded', tone: 'text-cyan-300' },
    { label: 'Planned exit time', value: signedDate(info.planned_exit_date), tone: 'text-amber-300' },
    { label: 'Exit', value: signedDate(info.exit_date), price: priceLabel(info.exit_price, market), tone: 'text-blue-300' },
  ] : [];

  const modalActions = (<div className="chart-modal-actions flex items-center gap-1 shrink-0">
            {!isTrade && <a href={tradingViewChartUrl(symbol, market)} target="_blank" rel="noopener noreferrer" aria-label="Open in TradingView" title="Open in TradingView" className="chart-modal-external inline-flex items-center justify-center rounded-md text-slate-300 hover:bg-slate-800"><ExternalLink size={16}/></a>}
            <button type="button" onClick={toggleFullscreen} className="w-11 h-11 inline-flex items-center justify-center rounded-lg text-slate-300 hover:bg-slate-800 focus-visible:outline focus-visible:outline-indigo-400" aria-label={isFullScreen ? 'Exit Fullscreen' : 'Maximize chart'} title={isFullScreen ? 'Exit Fullscreen' : 'Maximize chart'} aria-pressed={isFullScreen}>{isFullScreen ? <Minimize2 className="w-4 h-4"/> : <Maximize2 className="w-4 h-4"/>}</button>
            <button ref={closeRef} type="button" onClick={closeChart} className="w-11 h-11 inline-flex items-center justify-center rounded-lg text-slate-300 hover:bg-slate-800 focus-visible:outline focus-visible:outline-indigo-400" aria-label="Close (Esc)" title="Close (Esc)"><X className="w-5 h-5"/></button>
          </div>);
  return createPortal(
    <div className="chart-modal-backdrop fixed inset-0 z-50 bg-slate-950 overscroll-contain" onClick={closeChart}>
      <div ref={dialogRef} role="dialog" aria-modal="true" aria-label={`${heading}: ${actualSymbol}`} tabIndex={-1}
        className={`chart-dialog w-full min-h-0 bg-slate-900 overflow-hidden flex flex-col ${!isTrade ? 'chart-dialog-market' : 'chart-dialog-trade'} ${isFullScreen ? 'chart-dialog-immersive' : ''}`} data-fullscreen={isFullScreen ? 'true' : 'false'}
        onClick={e => e.stopPropagation()}>
        <div className={`chart-modal-topbar ${!isTrade ? 'sr-only' : ''} flex items-center justify-between border-b border-slate-800 bg-slate-900 gap-2 shrink-0`}>
          <div className="chart-modal-title flex items-center gap-1.5 min-w-0 flex-1">
            <div className="chart-modal-title-icon w-7 h-7 rounded-lg bg-indigo-950 border border-indigo-800 flex items-center justify-center text-indigo-400 shrink-0"><BarChart3 className="w-4 h-4"/></div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1">
                <h3 className="chart-modal-symbol font-bold text-white text-sm font-mono truncate" title={actualSymbol}>{actualSymbol}</h3>
                <span data-testid="chart-modal-exchange" className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-slate-800 text-slate-300">{fno ? 'NSE F&O • recorded contract' : exchangeLabel(actualSymbol, market)}</span>
                {isTrade && <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-indigo-900/50 text-indigo-300">{heading}</span>}
              </div>
            </div>
          </div>

          {isTrade && <div className="chart-modal-trade-controls flex items-center gap-1 shrink-0">
            <button type="button" aria-label="Recorded trade details" aria-controls={recordedDetailsId} aria-expanded={showRecordedDetails}
              onClick={()=>setShowRecordedDetails(v=>!v)} className="chart-recorded-toggle text-xs rounded-md px-2 text-indigo-300 hover:bg-slate-800 focus-visible:outline focus-visible:outline-indigo-400 whitespace-nowrap">
              <span className="hidden sm:inline">Recorded </span>Details {showRecordedDetails ? '-' : '+'}
            </button>
            {modalActions}
          </div>}
        </div>
        <div role="region" aria-label="Chart and recorded details" tabIndex={0} className="chart-dialog-region overflow-y-auto overflow-x-hidden flex-1 bg-slate-950 min-h-0 overscroll-contain focus-visible:outline focus-visible:outline-indigo-400">
        {isTrade && <div id={recordedDetailsId} role="region" aria-label="Recorded trade details" tabIndex={showRecordedDetails?0:-1} data-expanded={showRecordedDetails} className="chart-recorded-details px-3 sm:px-5 py-2 bg-slate-950/80 border-b border-slate-800 focus-visible:outline focus-visible:outline-indigo-400" data-testid="trade-recorded-details">
          {info?.reason_text && <p className="text-xs text-slate-400 mb-2 break-words">{info.reason_text}</p>}
          <div className="text-[10px] uppercase tracking-wider text-slate-400 mb-1.5">{tradeContext?.tradeType==='backtest' ? 'Recorded backtest trade - historical simulation, not broker execution' : tradeContext?.tradeType==='holding' ? 'Recorded paper holding - simulated, not broker execution' : fno ? 'Recorded F&O paper trade - simulated, not broker execution' : 'Recorded paper trade - simulated, not broker execution'}</div>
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
        <div className="chart-dialog-content bg-slate-950 min-w-0">
          {isTrade ? (
            !path ? <p role="alert" className="text-red-300 text-sm p-4">Invalid recorded trade identity.</p>
            : tradeError ? <div role="alert" className="text-red-300 text-sm p-5"><p>{tradeError}</p><button type="button" onClick={() => setRetry(x => x + 1)} className="mt-3 rounded bg-slate-800 px-3 py-2">Retry chart</button></div>
            : !tradeData ? <div className="flex items-center justify-center h-full text-slate-400"><Loader2 className="animate-spin w-5 h-5 mr-2"/>Loading trade chart.</div>
            : !hasBars ? <div role="status" className="text-slate-300 text-center p-8"><p>No verified candles for this recorded trade.</p><p className="text-xs text-slate-400 mt-2">{history?.note || tradeData.message || 'The recorded details remain available; no proxy chart or fabricated bars are shown.'}</p></div>
            : <CandleChart key={path} symbol={actualSymbol} market={market}
                initialTimeframe={tradeData.timeframe || (fno ? '15m' : '1D')} bars={tradeData.bars}
                auditMode logoExchange={!fno&&market==='IN'&&history?.source==='persisted_research'&&history?.price_basis==='raw_research'?'NSE':undefined} recordedExchangeLabel={fno ? 'NSE' : undefined} verifiedDrawingInstrument={verifiedDrawingInstrument} history={history} provider={tradeData.provider || history?.source} historyLoader={fno ? undefined : loadHistory}
                fullHeight={true} tradeMarkers={tradeData.markers} tradeSegments={tradeData.segments} tradePosition={tradeData.trade_info || null}/>
          ) : <CandleChart key={`${market}:${symbol}:${setupContext?.signal_id ?? 'stock'}`} symbol={symbol} market={market} logoExchange={logoExchange} trigger={trigger} stop={stop} target={target} strategyOverlay={setupContext} fullHeight={isFullScreen} modalActions={modalActions} liveEnabled={liveVisible}/>}
        </div>
        </div>
      </div>
    </div>, document.body
  );
};
