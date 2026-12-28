import { formatExchangeTick,formatExchangeTime } from "./chartTime";
import { exchangeLabel } from '../utils/exchangeLabel';
import React, { useEffect, useRef, useState, useMemo, useCallback, useId } from 'react';
import {
  createChart,
  CandlestickSeries,
  LineSeries,
  HistogramSeries,
  createSeriesMarkers,
  ColorType,
  TickMarkType,
  CrosshairMode,
  LineStyle,
  IChartApi,
  ISeriesApi,
  Time,
  SeriesMarker,
} from 'lightweight-charts';
import {
  BarChart3,
  TrendingUp,
  RefreshCw,
  AlertCircle,
  Eye,
  EyeOff,
  Trash2,
  Crosshair,
  Minus,
  Square,
  CheckCircle2,
  XCircle,
  ChevronDown,
  ChevronUp,
  Zap,
  Activity,
  ScanLine,
  Layers,
  Target,
} from 'lucide-react';
import { apiClient, CandleBar, StrategyOverlay, BarsResponse, BarsHistory } from '../api/client';
import { TradeMarker, TradeSegment, TradePosition, mergeCandles, markerTime, timeValue, timeKey, marketPrice, defaultTradeRange, longPositionPrimitive, validPlannedSetup, setupAnchorIndex, plannedSetupPrimitive } from './chartTradeOverlay';
import { tradingViewChartUrl } from '../utils/tradingView';
import { isTabVisible, isMarketOpenClient } from '../utils/polling';
import { applyCandleSample, CHART_QUOTE_POLL_MS, displayCandleSamples, findChartQuote, MAX_FRESH_SAMPLE_MS, reconcileCandleSamples, type CandleSample, type DisplayCandle, type VerifiedChartQuote, type StreamProviderCandle, verifiedChartQuote, verifiedStreamCandles, mergeStreamCandles, sampleBucket } from './liveCandleSamples';
import { useChartMarketStream } from './useChartMarketStream';
import type { ChartStreamEvent, ChartStreamStatus } from '../api/chartStream';

export interface CandleChartProps {
  symbol: string;
  market?: 'IN' | 'US';
  /** Recorded contract exchange, for display only. */
  recordedExchangeLabel?: string;
  initialTimeframe?: string;
  bars?: CandleBar[];
  trigger?: number;
  stop?: number;
  target?: number;
  strategyOverlay?: StrategyOverlay | null;
  onClose?: () => void;
  fullHeight?: boolean;
  /** Audit mode is a frozen, exact dataset. An empty dataset must not fall back to a stock quote. */
  auditMode?: boolean;
  /** Hidden/covered chart modal does not own a live subscription. */
  liveEnabled?: boolean;
  history?: BarsHistory | null;
  provider?: string | null;
  historyLoader?: (before: string, signal: AbortSignal) => Promise<{ bars: CandleBar[]; history?: BarsHistory | null }>;
  tradeMarkers?: TradeMarker[];
  tradeSegments?: TradeSegment[];
  tradePosition?: TradePosition | null;
}

interface ChartPreferences {
  showEma20: boolean;
  showEma50: boolean;
  showSma50: boolean;
  showSma150: boolean;
  showSma200: boolean;
  showVolume: boolean;
  showRsi: boolean;
  showAtr: boolean;
  showEntryTrigger: boolean;
  showStopLoss: boolean;
  showTarget1: boolean;
  showTarget2: boolean;
  showVcpBase: boolean;
}

const DEFAULT_PREFS: ChartPreferences = {
  showEma20: false,
  showEma50: true,
  showSma50: false,
  showSma150: false,
  showSma200: false,
  showVolume: true,
  showRsi: true,
  showAtr: false,
  showEntryTrigger: true,
  showStopLoss: true,
  showTarget1: true,
  showTarget2: true,
  showVcpBase: false,
};

const PREFS_KEY = 'algo_trading_chart_prefs_v3';

interface DrawingPoint {
  time: Time;
  price: number;
}

interface ChartDrawing {
  id: string;
  type: 'hline' | 'trendline' | 'rect' | 'fib';
  price?: number;
  p1?: DrawingPoint;
  p2?: DrawingPoint;
  color: string;
}

interface RenderedDrawing extends ChartDrawing {
  yCoord?: number | null;
  x1?: number | null;
  y1?: number | null;
  x2?: number | null;
  y2?: number | null;
}

export const CandleChart: React.FC<CandleChartProps> = ({
  symbol,
  market = 'IN',
  recordedExchangeLabel,
  initialTimeframe = '1D',
  bars: initialBars,
  trigger: propTrigger,
  stop: propStop,
  target: propTarget,
  strategyOverlay: propStrategyOverlay,
  onClose,
  fullHeight = false,
  auditMode = false,
  liveEnabled = true,
  history: initialHistory,
  provider: propProvider,
  historyLoader,
  tradeMarkers,
  tradeSegments,
  tradePosition,
}) => {
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartInstanceRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const isInitialLoadRef = useRef<boolean>(true);

  // Timeframe state
  const [timeframe, setTimeframe] = useState<string>(initialTimeframe || '1D');

  // Bars and Metadata state
  const [chartBars, setChartBars] = useState<CandleBar[]>(initialBars || []);
  const chartBarsRef = useRef(chartBars);
  chartBarsRef.current = chartBars;
  const [samples, setSamples] = useState<CandleSample[]>([]);
  const samplesRef = useRef<CandleSample[]>([]);
  const latestVerifiedRef = useRef<VerifiedChartQuote | null>(null);
  const [sampleStatus,setSampleStatus] = useState<'WAITING'|'SAMPLED'|'QUOTE_ONLY'|'PAUSED'|'PROVIDER'>('WAITING');
  const [streamBars,setStreamBars]=useState<StreamProviderCandle[]>([]);
  const streamBarsRef=useRef<StreamProviderCandle[]>([]);
  const replaceStreamBars=(next:StreamProviderCandle[])=>{if(next!==streamBarsRef.current){streamBarsRef.current=next;setStreamBars(next);}};
  const [quoteTransport,setQuoteTransport]=useState<'REST'|'STREAM'>('REST');
  const [streamStatus,setStreamStatus]=useState<ChartStreamStatus>('CONNECTING');
  const streamFreshRef=useRef(0),streamConnectingRef=useRef(0);
  const fallbackRefreshRef=useRef<(()=>void)|null>(null);
  const [latency,setLatency]=useState<{ltt:number;frame?:number;received?:number;browser:number;paint?:number}|null>(null);
  const paintFrameRef=useRef<number|null>(null),latencySequenceRef=useRef(0);
  const visibleProviderBars=useMemo(()=>streamBars.length?mergeCandles(chartBars,streamBars.map(c=>c.bar)):chartBars,[chartBars,streamBars]);
  const displayBars = useMemo(() => displayCandleSamples(visibleProviderBars,samples),[visibleProviderBars,samples]);
  const displayBarsRef = useRef<DisplayCandle[]>(displayBars);
  displayBarsRef.current = displayBars;
  const displayByTimeRef = useRef(new Map<string,DisplayCandle>());
  displayByTimeRef.current = new Map(displayBars.map(b=>[timeKey(b.time),b]));
  const renderedBarsRef = useRef<DisplayCandle[]>([]);
  const replaceSamples = (next:CandleSample[]) => { if(next!==samplesRef.current){samplesRef.current=next;setSamples(next);} };

  const [strategyData, setStrategyData] = useState<StrategyOverlay | null>(propStrategyOverlay || null);
  const [feedStatus, setFeedStatus] = useState<'LIVE' | 'DELAYED' | 'STALE' | 'DISCONNECTED'>('DELAYED');
  const [marketOpen,setMarketOpen]=useState<boolean|null>(null);
  const [providerName, setProviderName] = useState<string>(propProvider || 'Not loaded');
  const [lastQuoteTime, setLastQuoteTime] = useState<string | null>(null);
  const [currentPrice, setCurrentPrice] = useState<number | null>(null);
  const staticDataset = auditMode || initialBars !== undefined;
  const [loading, setLoading] = useState<boolean>(!staticDataset);
  const [history, setHistory] = useState<BarsHistory | null>(initialHistory || null);
  const historyRef = useRef<BarsHistory | null>(initialHistory || null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const olderBusy = useRef(false);
  const [pageNotice, setPageNotice] = useState<string | null>(null);
  const pageAbortRef = useRef<AbortController | null>(null);
  const requestedOlderRef = useRef<string | null>(null);
  const userInteracted = useRef(false);
  const scopeRef = useRef('');
  const scope = JSON.stringify([symbol, market, timeframe, auditMode]);
  scopeRef.current = scope;
  const [isChartReady, setIsChartReady] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [showFullscreenTools,setShowFullscreenTools] = useState(false);
  const secondaryToolsId=useId();

  // Hover Crosshair Ticker state
  const [hoveredBar, setHoveredBar] = useState<CandleBar | null>(null);

  // Persistent visual preferences
  const [prefs, setPrefs] = useState<ChartPreferences>(() => {
    try {
      const saved = localStorage.getItem(PREFS_KEY);
      if (saved) return { ...DEFAULT_PREFS, ...JSON.parse(saved) };
    } catch {}
    return DEFAULT_PREFS;
  });

  // Strategy Details drawer toggle
  const [showStrategyDrawer, setShowStrategyDrawer] = useState<boolean>(false);
  const [showSetupTools,setShowSetupTools]=useState(false);

  // Manual Drawing Tools State
  const [activeTool, setActiveTool] = useState<'cursor' | 'hline' | 'trendline' | 'rect' | 'fib'>('cursor');
  const [drawings, setDrawings] = useState<ChartDrawing[]>(() => {
    try {
      const saved = localStorage.getItem(`algo_trading_drawings_${symbol}`);
      if (saved) return JSON.parse(saved);
    } catch {}
    return [];
  });
  const [pendingPoint, setPendingPoint] = useState<DrawingPoint | null>(null);
  const [renderTick, setRenderTick] = useState<number>(0);

  const togglePref = (key: keyof ChartPreferences) => {
    setPrefs((prev) => {
      const next = { ...prev, [key]: !prev[key] };
      try {
        localStorage.setItem(PREFS_KEY, JSON.stringify(next));
      } catch {}
      return next;
    });
  };

  // Save drawings per symbol
  useEffect(() => {
    try {
      localStorage.setItem(`algo_trading_drawings_${symbol}`, JSON.stringify(drawings));
    } catch {}
  }, [drawings, symbol]);

  const userPanRangeRef = useRef<{ from: Time; to: Time } | null>(null);
  const prevPriceRef = useRef<number | null>(null);
  const [priceFlash, setPriceFlash] = useState<'UP' | 'DOWN' | null>(null);
  const flashTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // One atomic verified-quote entry point for broker stream and REST fallback.
  // Exact provider stream OHLC can reconcile candles; LTP is always sampled.
  const acceptChartQuote = useCallback((quote:VerifiedChartQuote,transport:'REST'|'STREAM'='REST',rawOhlc?:unknown) => {
    if(scopeRef.current!==scope||staticDataset||!liveEnabled)return false;
    const last=latestVerifiedRef.current;
    if(last&&quote.timestampMs<last.timestampMs)return false;
    const newer=!last||quote.timestampMs>last.timestampMs;
    const existing=streamBarsRef.current;
    const incoming=transport==='STREAM'?verifiedStreamCandles(rawOhlc,quote,timeframe,market,historyRef.current):[];
    const verifiedBars=incoming.length?mergeStreamCandles(existing,incoming,quote.sessionDate):existing;
    if(verifiedBars!==existing)replaceStreamBars(verifiedBars);
    const base=verifiedBars.length?mergeCandles(chartBarsRef.current,verifiedBars.map(c=>c.bar)):chartBarsRef.current;
    const completed=new Set(verifiedBars.filter(c=>c.completed).map(c=>timeKey(c.bar.time)));
    const previousSamples=samplesRef.current;
    const pruned=completed.size?previousSamples.filter(c=>!completed.has(timeKey(c.time))):previousSamples;
    let next:CandleSample[]|null=pruned;
    const bucket=sampleBucket(quote.timestampMs,timeframe,market);
    if(newer&&bucket!=null&&!completed.has(timeKey(bucket)))next=applyCandleSample(pruned,quote,timeframe,market,historyRef.current,base);
    if(next!==null)replaceSamples(next);else if(pruned!==previousSamples)replaceSamples(pruned);
    if(next?.length)setSampleStatus('SAMPLED');
    else if(incoming.length)setSampleStatus('PROVIDER');
    else if(newer)setSampleStatus('QUOTE_ONLY');
    setQuoteTransport(transport);
    if(!newer){return true;} // duplicate LTT may still carry an actual completed OHLC bar
    latestVerifiedRef.current=quote;
    if(prevPriceRef.current!==null&&prevPriceRef.current!==quote.price){
      setPriceFlash(quote.price>prevPriceRef.current?'UP':'DOWN');
      if(flashTimerRef.current)clearTimeout(flashTimerRef.current);
      flashTimerRef.current=setTimeout(()=>setPriceFlash(null),800);
    }
    prevPriceRef.current=quote.price;
    setCurrentPrice(quote.price);setLastQuoteTime(new Date(quote.timestampMs).toISOString());
    setProviderName(quote.provider);setFeedStatus('LIVE');setMarketOpen(true);
    // Browser-only timing: wall clocks may differ; next animation frame is
    // an approximate render opportunity, not proof of server/frame latency.
    const browser=Date.now(),start=performance.now(),seq=++latencySequenceRef.current;
    const timing={ltt:quote.timestampMs,frame:quote.providerTimestampMs,received:quote.receivedTimestampMs,browser};
    setLatency(timing);
    if(paintFrameRef.current!=null)cancelAnimationFrame(paintFrameRef.current);
    paintFrameRef.current=requestAnimationFrame(()=>{paintFrameRef.current=requestAnimationFrame(()=>{
      if(scopeRef.current===scope&&latencySequenceRef.current===seq)setLatency({...timing,paint:Math.max(0,performance.now()-start)});
    });});
    return true;
  },[scope,staticDataset,timeframe,market,liveEnabled]);

  const handleStreamQuote=(event:ChartStreamEvent)=>{
    if(scopeRef.current!==scope)return false;
    const quote=verifiedChartQuote(event,symbol,market);
    if(!quote)return false;
    const accepted=acceptChartQuote(quote,'STREAM',event.ohlc);
    if(accepted){streamFreshRef.current=Date.now();streamConnectingRef.current=0;setStreamStatus('LIVE');}
    return accepted;
  };
  const handleStreamStatus=(status:ChartStreamStatus)=>{
    if(scopeRef.current!==scope)return;
    setStreamStatus(status);
    if(status==='CONNECTING'){streamConnectingRef.current=Date.now();return;}
    if(status==='LIVE')return;
    streamFreshRef.current=0;streamConnectingRef.current=0;
    if(status==='MARKET_CLOSED'){
      replaceSamples([]);replaceStreamBars([]);latestVerifiedRef.current=null;
      setMarketOpen(false);setFeedStatus('DELAYED');setSampleStatus('WAITING');return;
    }
    if(latestVerifiedRef.current&&quoteTransport==='STREAM'){setSampleStatus('PAUSED');setFeedStatus('STALE');}
    if(isTabVisible())fallbackRefreshRef.current?.();
  };

  const updateHistory = (value: BarsHistory | null) => {
    historyRef.current = value;
    setHistory(value);
  };

  const fetchBarsData = useCallback(async (isPolling = false, signal?: AbortSignal) => {
    if (!symbol || staticDataset) return;
    const ticket = scope;
    try {
      if (!isPolling) { setLoading(true); setError(null); setPageNotice(null); }
      const data: BarsResponse = await apiClient.getBars(symbol, market, timeframe.toLowerCase(), 600, { signal });
      if (signal?.aborted || scopeRef.current !== ticket) return;
      const page = mergeCandles([], data.bars || []);
      if (page.length) {
        // A refresh must never concatenate candles from different sources or price bases.
        const previous = historyRef.current;
        if (isPolling && previous && (data.history?.source !== previous.source || data.history?.price_basis !== previous.price_basis)) {
          setPageNotice('Refresh source changed. Reload chart to start a separate history.');
          return;
        }
        const incomingHistory=data.history||null;
        // Authoritative completed bars replace the corresponding provisional
        // sample. Current-bucket samples keep the latest observed LTP close.
        // Stream-completed OHLC replaces stale partial candles until the
        // provider REST history has caught up. Never retain it across closure.
        const byTime=new Map(page.map(b=>[timeKey(b.time),b]));
        const pageLast=page[page.length-1];
        const retainedStream=data.market_open===true&&incomingHistory?.source==='upstox'&&incomingHistory?.price_basis==='provider_reported_ohlc'?streamBarsRef.current.filter(c=>{
          const b=byTime.get(timeKey(c.bar.time));
          return !c.completed||!b||!(timeValue(pageLast.time)>timeValue(c.bar.time)||(b.open===c.bar.open&&b.high===c.bar.high&&b.low===c.bar.low&&b.close===c.bar.close));
        }):[];
        replaceStreamBars(retainedStream);
        const mergedPage=retainedStream.length?mergeCandles(page,retainedStream.map(c=>c.bar)):page;
        const completed=new Set(retainedStream.filter(c=>c.completed).map(c=>timeKey(c.bar.time)));
        replaceSamples(reconcileCandleSamples(samplesRef.current.filter(c=>!completed.has(timeKey(c.time))),mergedPage,timeframe,market,incomingHistory,data.market_open===true));
        setChartBars(old => isPolling ? mergeCandles(old, page) : page);
        if (!isPolling || !previous) updateHistory(incomingHistory);
        setMarketOpen(typeof data.market_open==='boolean'?data.market_open:null);
        const sampledQuote=latestVerifiedRef.current;
        if(data.market_open!==true||!sampledQuote){
          setFeedStatus(data.feed_status || 'DELAYED');
          setProviderName(data.provider || data.history?.source || 'Unknown source');
          setLastQuoteTime(data.last_quote_time || null);
          setCurrentPrice(marketPrice(data.current_price) ? data.current_price : null);
          if(data.market_open===false){latestVerifiedRef.current=null;setSampleStatus('WAITING');}
        } else if(Date.now()-sampledQuote.timestampMs>MAX_FRESH_SAMPLE_MS){
          setFeedStatus('STALE');setSampleStatus('PAUSED');
        }
        setStrategyData(propStrategyOverlay || data.strategy_overlay || null);
      } else if (!isPolling) {
        setChartBars([]);
        updateHistory(data.history || null);
        setFeedStatus('DISCONNECTED');
        setError(data.history?.note || `No historical bar data available for ${symbol} (${timeframe})`);
      }
    } catch (err: any) {
      if (!signal?.aborted && scopeRef.current === ticket) {
        if (!isPolling) { setChartBars([]); setError(err.message || 'Failed to fetch historical candlestick bars'); }
        else { setFeedStatus('STALE'); setPageNotice('Refresh unavailable; the existing candles are retained.'); }
      }
    } finally {
      if (!isPolling && !signal?.aborted && scopeRef.current === ticket) setLoading(false);
    }
  }, [symbol, market, timeframe, scope, staticDataset, propStrategyOverlay]);

  const loadOlder = useCallback(async (automatic = false) => {
    const previous = historyRef.current;
    const before = previous?.next_before;
    const dailyOrWeekly = ['1d', '1w'].includes(timeframe.toLowerCase());
    if (!before || !previous?.has_more || !previous.source || olderBusy.current || (!historyLoader && (!dailyOrWeekly || staticDataset))) return;
    // An unavailable automatic request is retried only by explicit user action.
    if (automatic && requestedOlderRef.current === before) return;
    requestedOlderRef.current = before;
    olderBusy.current = true;
    const controller = new AbortController();
    pageAbortRef.current = controller;
    setLoadingOlder(true);
    setPageNotice(null);
    try {
      const result = historyLoader ? await historyLoader(before, controller.signal) :
        await apiClient.getBars(symbol, market, timeframe.toLowerCase(), 600, { before, historySource: previous.source, signal: controller.signal });
      if (controller.signal.aborted || scopeRef.current !== scope) return;
      if (!result.history || result.history.source !== previous.source || result.history.price_basis !== previous.price_basis) {
        setPageNotice('Older history has a different or unknown price basis; it was not mixed.');
        return;
      }
      const page = mergeCandles([], result.bars || []).filter(bar => timeValue(bar.time) < timeValue(before));
      if (!page.length) {
        updateHistory(result.history);
        setPageNotice(result.history.note || (result.history.has_more ? 'Older candles unavailable. Try Load older again.' : 'No further candles available from this source.'));
        return;
      }
      // Keep the actual time range, not old logical indices (which shift on prepend).
      const scale = chartInstanceRef.current?.timeScale();
      userPanRangeRef.current = scale?.getVisibleRange() || userPanRangeRef.current;
      setChartBars(old => mergeCandles(page, old));
      updateHistory(result.history);
    } catch (err: any) {
      if (!controller.signal.aborted && scopeRef.current === scope) setPageNotice(err.message || 'Older history could not be loaded.');
    } finally {
      if (pageAbortRef.current === controller) {
        olderBusy.current = false;
        pageAbortRef.current = null;
        setLoadingOlder(false);
      }
    }
  }, [symbol, market, timeframe, scope, staticDataset, historyLoader]);

  const loadOlderRef = useRef(loadOlder);
  loadOlderRef.current = loadOlder;

  // A symbol/timeframe change must reset the entire dataset and abort stale responses.
  useEffect(() => {
    const controller = new AbortController();
    pageAbortRef.current?.abort();
    olderBusy.current = false;
    setLoadingOlder(false);
    requestedOlderRef.current = null;
    userInteracted.current = false;
    isInitialLoadRef.current = true;
    userPanRangeRef.current = null;
    setHoveredBar(null);
    latestVerifiedRef.current=null;replaceSamples([]);replaceStreamBars([]);setSampleStatus('WAITING');prevPriceRef.current=null;
    streamFreshRef.current=0;streamConnectingRef.current=0;setQuoteTransport('REST');setStreamStatus('CONNECTING');setLatency(null);latencySequenceRef.current++;
    if(paintFrameRef.current!=null){cancelAnimationFrame(paintFrameRef.current);paintFrameRef.current=null;}
    if(flashTimerRef.current){clearTimeout(flashTimerRef.current);flashTimerRef.current=null;}
    setPriceFlash(null);
    setCurrentPrice(null);
    setLastQuoteTime(null);
    setFeedStatus('DELAYED');
    setMarketOpen(null);
    setProviderName(propProvider || 'Not loaded');
    setPageNotice(null);
    setError(null);
    updateHistory(initialHistory || null);
    setStrategyData(auditMode ? null : propStrategyOverlay || null);
    if (staticDataset) {
      setChartBars(mergeCandles([], initialBars || []));
      setLoading(false);
    } else {
      setChartBars([]);
      void fetchBarsData(false, controller.signal);
    }
    return () => { controller.abort(); pageAbortRef.current?.abort(); };
  }, [fetchBarsData, initialBars, initialHistory, propProvider, propStrategyOverlay, staticDataset, auditMode]);

  useEffect(() => {
    if (staticDataset||!liveEnabled) return;
    const controller = new AbortController();
    let running = false;
    const timer = setInterval(async () => {
      if (!running && isTabVisible() && isMarketOpenClient(market)) {
        running = true;
        try { await fetchBarsData(true, controller.signal); }
        finally { running = false; }
      }
    }, 60000);
    return () => { controller.abort(); clearInterval(timer); };
  }, [fetchBarsData, market, staticDataset,liveEnabled]);

  // Selected-chart REST sampling; this is not a tick stream. Keep existing
  // 10-second cadence, one in-flight request, abort on scope/unmount.
  useEffect(() => {
    if (!symbol || staticDataset||!liveEnabled) return;
    const controller=new AbortController();
    let mounted=true,inFlight=false,lastStarted=Date.now();
    const streamTick=async()=>{
      if(!mounted||!isTabVisible())return;
      if(!isMarketOpenClient(market)){
        if(samplesRef.current.length)replaceSamples([]);
        if(streamBarsRef.current.length)replaceStreamBars([]);
        if(latestVerifiedRef.current){latestVerifiedRef.current=null;setSampleStatus('WAITING');setMarketOpen(false);setFeedStatus('DELAYED');}
        return;
      }
      const last=latestVerifiedRef.current;
      if(last&&Date.now()-last.timestampMs>MAX_FRESH_SAMPLE_MS){setFeedStatus('STALE');setSampleStatus('PAUSED');}
      // A valid broker stream suppresses REST, not just the connection's
      // heartbeat. Bound the initial connection grace and recover on failure.
      if(streamFreshRef.current&&Date.now()-streamFreshRef.current<=MAX_FRESH_SAMPLE_MS&&last&&Date.now()-last.timestampMs<=MAX_FRESH_SAMPLE_MS)return;
      if(streamConnectingRef.current&&Date.now()-streamConnectingRef.current<CHART_QUOTE_POLL_MS)return;
      if(streamConnectingRef.current){streamConnectingRef.current=0;setStreamStatus('STALE');}
      if(inFlight||Date.now()-lastStarted<CHART_QUOTE_POLL_MS)return;
      inFlight=true;lastStarted=Date.now();
      try{
        const quotes=await apiClient.getQuotes([symbol],market,controller.signal);
        if(!mounted||controller.signal.aborted||scopeRef.current!==scope)return;
        const newest=latestVerifiedRef.current;
        if(streamFreshRef.current&&Date.now()-streamFreshRef.current<=MAX_FRESH_SAMPLE_MS&&newest&&Date.now()-newest.timestampMs<=MAX_FRESH_SAMPLE_MS)return;
        const genuine=findChartQuote(quotes,symbol,market);
        if(genuine)acceptChartQuote(genuine);
      } catch { /* no synthetic bar, price or timestamp on failed requests */ }
      finally{inFlight=false;}
    };
    fallbackRefreshRef.current=()=>{void streamTick();};
    const timer=setInterval(streamTick,CHART_QUOTE_POLL_MS);
    const onVisibility=()=>{if(isTabVisible())void streamTick();};
    document.addEventListener('visibilitychange',onVisibility);
    return()=>{mounted=false;controller.abort();fallbackRefreshRef.current=null;clearInterval(timer);document.removeEventListener('visibilitychange',onVisibility);if(flashTimerRef.current){clearTimeout(flashTimerRef.current);flashTimerRef.current=null;}if(paintFrameRef.current!=null){cancelAnimationFrame(paintFrameRef.current);paintFrameRef.current=null;}};
  },[symbol,market,scope,staticDataset,liveEnabled,acceptChartQuote]);

  useChartMarketStream(symbol,market,!staticDataset&&liveEnabled,handleStreamQuote,handleStreamStatus,JSON.stringify([symbol,market]));
  useEffect(()=>{if(!liveEnabled&&!staticDataset){streamFreshRef.current=0;streamConnectingRef.current=0;setSampleStatus('PAUSED');setFeedStatus('STALE');}},[liveEnabled,staticDataset]);

  // Trigger, Stop, Target effective values
  const planValid = !auditMode && validPlannedSetup(strategyData);
  const effectiveTrigger = planValid ? strategyData?.trigger : undefined;
  const effectiveStop = planValid ? strategyData?.stop : undefined;
  const effectiveTarget = planValid ? strategyData?.target1 : undefined;
  const effectiveTarget2 = planValid ? strategyData?.target2 : null;
  const effectiveEntryHigh = planValid ? strategyData?.entry_zone_high : undefined;
  const planAnchor = planValid ? setupAnchorIndex(chartBars, strategyData?.setup_session, market) : -1;

  const candleDatum=(b:DisplayCandle)=>({time:b.time as Time,open:b.open,high:b.high,low:b.low,close:b.close,
    ...(b.sampled?{color:b.close>=b.open?'#34d39999':'#fb718599',wickColor:'#fbbf24'}:{})});

  // Build Lightweight Chart instance
  useEffect(() => {
    if (!chartContainerRef.current || chartBars.length === 0) return;

    // Clean previous chart instance
    if (chartInstanceRef.current) {
      chartInstanceRef.current.remove();
      chartInstanceRef.current = null;
    }

    const container = chartContainerRef.current;
    const chartHeight = Math.max(1, container.clientHeight);

    const chart = createChart(container, {
      width: container.clientWidth || 800,
      height: chartHeight,
      layout: {
        background: { type: ColorType.Solid, color: '#090d16' },
        textColor: '#94a3b8',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: '#172033', style: LineStyle.SparseDotted },
        horzLines: { color: '#172033', style: LineStyle.SparseDotted },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          color: '#475569',
          width: 1,
          style: LineStyle.Dashed,
          labelBackgroundColor: '#1e293b',
        },
        horzLine: {
          color: '#475569',
          width: 1,
          style: LineStyle.Dashed,
          labelBackgroundColor: '#1e293b',
        },
      },
      rightPriceScale: {
        borderColor: '#1e293b',
        scaleMargins: {
          top: 0.1,
          bottom: prefs.showVolume ? 0.22 : 0.1,
        },
      },
      timeScale: {
        borderColor: '#1e293b',
        timeVisible: !['1d', '1w', '1mth'].includes(timeframe.toLowerCase()),
        secondsVisible: false,
        tickMarkFormatter: (time:Time, type:TickMarkType) => formatExchangeTick(time,type,market),
      },
      localization: { timeFormatter: (time:Time) => formatExchangeTime(time,market) },
      handleScale: {
        mouseWheel: true,
        pinch: true,
        axisPressedMouseMove: true,
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: true,
      },
    });

    chartInstanceRef.current = chart;

    const cleanBars = mergeCandles([], chartBars);
    // 1. Candlestick Series (Pane 0)
    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: '#10b981',
      downColor: '#f43f5e',
      borderVisible: false,
      wickUpColor: '#10b981',
      wickDownColor: '#f43f5e',
    });
    candleSeriesRef.current = candleSeries;

    const visibleCandles=displayBarsRef.current;
    candleSeries.setData(visibleCandles.map(candleDatum));
    renderedBarsRef.current=visibleCandles;

    // 2. Volume Series (Pane 0, Overlay scale)
    if (prefs.showVolume) {
      const volumeSeries = chart.addSeries(HistogramSeries, {
        priceScaleId: 'volume',
        priceFormat: { type: 'volume' },
      });
      volumeSeriesRef.current = volumeSeries;

      chart.priceScale('volume').applyOptions({
        scaleMargins: {
          top: 0.8,
          bottom: 0,
        },
      });

      const volumeData = cleanBars.filter(b => Number.isFinite(b.volume) && b.volume >= 0).map((b) => ({
        time: b.time as Time,
        value: b.volume,
        color: b.close >= b.open ? '#10b98144' : '#f43f5e44',
      }));
      volumeSeries.setData(volumeData);
    }

    // 3. Moving Average Series (Pane 0)
    const addMaSeries = (
      name: string,
      color: string,
      lineWidth: number,
      key: keyof CandleBar,
      enabled: boolean
    ) => {
      if (!enabled) return;
      const maSeries = chart.addSeries(LineSeries, {
        color,
        lineWidth: lineWidth as any,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      });
      const data = cleanBars
        .filter((b) => b[key] != null && !isNaN(Number(b[key])))
        .map((b) => ({
          time: b.time as Time,
          value: Number(b[key]),
        }));
      maSeries.setData(data);
    };

    addMaSeries('EMA 20', '#f59e0b', 1, 'ema20', prefs.showEma20);
    addMaSeries('EMA 50', '#3b82f6', 1, 'ema50', prefs.showEma50);
    addMaSeries('SMA 50', '#3b82f6', 1, 'sma50', prefs.showSma50);
    addMaSeries('SMA 150', '#14b8a6', 1, 'sma150', prefs.showSma150);
    addMaSeries('SMA 200', '#a855f7', 2, 'sma200', prefs.showSma200);

    // 4. Separate Indicator Panels: RSI 14 (Pane 1)
    if (prefs.showRsi) {
      try {
        const rsiPane = chart.addPane();
        rsiPane.setStretchFactor(0.24);
        const rsiSeries = rsiPane.addSeries(LineSeries, {
          color: '#c084fc',
          lineWidth: 1,
          priceLineVisible: false,
        });

        const rsiData = cleanBars
          .filter((b) => b.rsi14 != null && !isNaN(Number(b.rsi14)))
          .map((b) => ({
            time: b.time as Time,
            value: Number(b.rsi14),
          }));
        rsiSeries.setData(rsiData);

        // Overbought (70) and Oversold (30) reference levels
        rsiSeries.createPriceLine({
          price: 70,
          color: '#f43f5e88',
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: '70 OB',
        });
        rsiSeries.createPriceLine({
          price: 30,
          color: '#10b98188',
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: '30 OS',
        });
      } catch (paneErr) {
        console.warn('Could not initialize separate RSI pane:', paneErr);
      }
    }

    // 5. Separate Indicator Panels: ATR 14 (Pane 2)
    if (prefs.showAtr) {
      try {
        const atrPane = chart.addPane();
        atrPane.setStretchFactor(0.2);
        const atrSeries = atrPane.addSeries(LineSeries, {
          color: '#06b6d4',
          lineWidth: 1,
          priceLineVisible: false,
        });

        const atrData = cleanBars
          .filter((b) => b.atr14 != null && !isNaN(Number(b.atr14)))
          .map((b) => ({
            time: b.time as Time,
            value: Number(b.atr14),
          }));
        atrSeries.setData(atrData);
      } catch (paneErr) {
        console.warn('Could not initialize separate ATR pane:', paneErr);
      }
    }

    // Planned risk/reward is a bounded annotation, not full-width price lines
    // or a recorded entry marker. Monitoring/rejected states draw nothing.
    if (planValid && strategyData) {
      const primitive = plannedSetupPrimitive(chart, candleSeries, cleanBars, strategyData, market,
        {entry:prefs.showEntryTrigger,stop:prefs.showStopLoss,target:prefs.showTarget1});
      if (primitive) candleSeries.attachPrimitive(primitive);
    }

    // Render only events whose exact date/candle-start is actually present.
    if (tradeMarkers?.length) {
      const seriesMarkers = tradeMarkers.flatMap((m): SeriesMarker<Time>[] => {
        const time = markerTime(m, cleanBars);
        if (time == null) return [];
        if ((m.type === 'BUY' || m.type === 'SELL') && !marketPrice(m.price)) return [];
        return [{ time, position: m.type === 'SELL' || m.type === 'PLANNED_EXIT' ? 'aboveBar' : 'belowBar',
          color: m.color, shape: m.type === 'BUY' ? 'arrowUp' : m.type === 'SELL' ? 'arrowDown' : 'circle',
          text: m.label }];
      }).sort((a,b) => timeValue(a.time as string | number) - timeValue(b.time as string | number));
      if (seriesMarkers.length) createSeriesMarkers(candleSeries, seriesMarkers);
    }

    // Recorded price levels remain date-bounded. Numeric intraday Unix seconds
    // and daily ISO dates are handled without lexicographic time comparisons.
    for (const seg of tradeSegments || []) {
      if (!marketPrice(seg.price)) continue;
      const start = seg.startTime ?? seg.startDate;
      const end = seg.endTime ?? seg.endDate;
      if (start == null || end == null) continue;
      const lower = timeValue(start), upper = timeValue(end);
      if (!Number.isFinite(lower) || !Number.isFinite(upper)) continue;
      const segBars = cleanBars.filter(b => lower <= timeValue(b.time) && timeValue(b.time) <= upper);
      if (!segBars.length) continue;
      const segSeries = chart.addSeries(LineSeries, {
        color: seg.color, lineWidth: 1,
        lineStyle: seg.style === 'dashed' ? LineStyle.Dashed : LineStyle.Solid,
        crosshairMarkerVisible: false, lastValueVisible: false, priceLineVisible: false,
      });
      segSeries.setData(segBars.map(b => ({ time: b.time as Time, value: seg.price })));
    }

    if (auditMode && tradePosition) {
      const primitive = longPositionPrimitive(chart, candleSeries, cleanBars, tradeMarkers || [], tradePosition);
      if (primitive) candleSeries.attachPrimitive(primitive);
    }

    // 8. Crosshair hover inspection: constant-time lookups even on multi-year history.
    chart.subscribeCrosshairMove((param) => {
      if (!param.time || !param.seriesData) {
        setHoveredBar(displayBarsRef.current[displayBarsRef.current.length - 1] || null);
        return;
      }
      const bar = displayByTimeRef.current.get(timeKey(param.time as string | number));
      if (bar) {
        setHoveredBar(bar);
      }
    });

    // Restore the user's actual visible dates across updates and prepended pages.
    const scale = chart.timeScale();
    if (isInitialLoadRef.current) {
      scale.fitContent();
      const tradeRange = auditMode ? defaultTradeRange(tradeMarkers || [], cleanBars) : null;
      if (tradeRange && tradeRange.from !== tradeRange.to) scale.setVisibleRange(tradeRange);
      else if (planValid && strategyData) {
        const index = setupAnchorIndex(cleanBars,strategyData.setup_session,market);
        if(index>=0) scale.setVisibleLogicalRange({from:Math.max(0,index-42),to:index+14});
      }
      isInitialLoadRef.current = false;
    } else if (userPanRangeRef.current) {
      try { scale.setVisibleRange(userPanRangeRef.current); }
      catch { scale.fitContent(); }
    }
    userPanRangeRef.current = scale.getVisibleRange();
    const onLogicalChange = (range: { from: number; to: number } | null) => {
      if (range) {
        userPanRangeRef.current = scale.getVisibleRange();
        if (range.from < 8 && userInteracted.current) void loadOlderRef.current(true);
      }
      setRenderTick(t => t + 1);
    };
    scale.subscribeVisibleLogicalRangeChange(onLogicalChange);
    const onInteraction = () => { userInteracted.current = true; };
    container.addEventListener('wheel', onInteraction, { passive: true });
    container.addEventListener('pointerdown', onInteraction, { passive: true });
    container.addEventListener('touchstart', onInteraction, { passive: true });

    // Auto-resize observer
    const resizeObserver = new ResizeObserver((entries) => {
      if (!entries || entries.length === 0 || !chartInstanceRef.current) return;
      const { width, height } = entries[0].contentRect;
      if(width<1||height<1)return;
      const scale=chartInstanceRef.current.timeScale();
      const visible=scale.getVisibleRange();
      chartInstanceRef.current.resize(Math.floor(width),Math.floor(height));
      // Preserve panned dates during resize rather than resetting to the live edge.
      if(visible&&userInteracted.current)try{scale.setVisibleRange(visible);}catch{}

      setRenderTick((t) => t + 1);
    });
    resizeObserver.observe(container);

    // Expose test debug object if in test or trade-card mode
    if (typeof window !== 'undefined' && import.meta.env.DEV) {
      (window as any).__chartDebug = {
        bars: cleanBars,
        markers: tradeMarkers || [],
        segments: tradeSegments || [],
        position: tradePosition || null,
      };
    }
    setIsChartReady(true);
    setRenderTick(t => t + 1);

    return () => {
      container.removeEventListener('wheel', onInteraction);
      container.removeEventListener('pointerdown', onInteraction);
      container.removeEventListener('touchstart', onInteraction);
      scale.unsubscribeVisibleLogicalRangeChange(onLogicalChange);
      setIsChartReady(false);
      if (typeof window !== 'undefined') {
        delete (window as any).__chartDebug;
      }
      resizeObserver.disconnect();
      if (chartInstanceRef.current) {
        chartInstanceRef.current.remove();
        chartInstanceRef.current = null;
        candleSeriesRef.current = null;
        renderedBarsRef.current = [];
      }
    };
  }, [
    chartBars,
    prefs,
    timeframe,
    planValid,
    market,
    effectiveTrigger,
    effectiveStop,
    effectiveTarget,
    effectiveTarget2,
    effectiveEntryHigh,
    strategyData,
    initialBars,
    tradeMarkers,
    tradeSegments,
    tradePosition,
    auditMode,
  ]);

  // Sampling updates the existing canvas/series rather than destroying the
  // chart (and pan/zoom/drawings) on every quote. Reconciliation can remove
  // provisional bars, in which case replace the candle series data only.
  useEffect(()=>{
    const series=candleSeriesRef.current;
    const previous=renderedBarsRef.current;
    if(!series||previous===displayBars||!displayBars.length)return;
    const same=(a:DisplayCandle,b:DisplayCandle)=>timeKey(a.time)===timeKey(b.time)&&a.open===b.open&&a.high===b.high&&a.low===b.low&&a.close===b.close&&a.sampled===b.sampled;
    const tail=Math.max(0,previous.length-1);
    const scale=chartInstanceRef.current?.timeScale();
    const range=scale?.getVisibleRange();
    const millis=(value:Time)=>typeof value==='object'?Date.UTC(value.year,value.month-1,value.day):timeValue(value);
    const pannedBack=Boolean(userInteracted.current&&range&&previous.length&&millis(range.to)<timeValue(previous[tail].time));
    const incremental=previous.length>0&&displayBars.length>=previous.length&&previous.slice(0,tail).every((b,i)=>same(b,displayBars[i]))&&timeKey(previous[tail].time)===timeKey(displayBars[tail].time);
    if(incremental){for(let i=tail;i<displayBars.length;i++)series.update(candleDatum(displayBars[i]));}
    else series.setData(displayBars.map(candleDatum));
    // Explicitly keep a historical user range when streaming/reconciliation
    // inserts a bar. Only an already-live view may naturally follow the edge.
    if(pannedBack&&range&&scale){try{scale.setVisibleRange(range);}catch{ /* range may no longer exist on scope reset */ }}
    renderedBarsRef.current=displayBars;
  },[displayBars]);

  // Handle click on drawing overlay
  const handleOverlayClick = (e: React.MouseEvent<SVGSVGElement>) => {
    if (activeTool === 'cursor' || !chartInstanceRef.current || !candleSeriesRef.current) return;

    const rect = e.currentTarget.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;

    const chart = chartInstanceRef.current;
    const series = candleSeriesRef.current;

    const clickedPrice = series.coordinateToPrice(y);
    const clickedTime = chart.timeScale().coordinateToTime(x);

    if (clickedPrice == null) return;

    if (activeTool === 'hline') {
      const newDrawing: ChartDrawing = {
        id: `hline_${Date.now()}`,
        type: 'hline',
        price: Number(clickedPrice.toFixed(2)),
        color: '#f59e0b',
      };
      setDrawings((prev) => [...prev, newDrawing]);
      setActiveTool('cursor');
      return;
    }

    if (clickedTime == null) return;

    if (!pendingPoint) {
      setPendingPoint({ time: clickedTime, price: Number(clickedPrice.toFixed(2)) });
    } else {
      const newDrawing: ChartDrawing = {
        id: `${activeTool}_${Date.now()}`,
        type: activeTool,
        p1: pendingPoint,
        p2: { time: clickedTime, price: Number(clickedPrice.toFixed(2)) },
        color: activeTool === 'rect' ? '#6366f1' : '#38bdf8',
      };
      setDrawings((prev) => [...prev, newDrawing]);
      setPendingPoint(null);
      setActiveTool('cursor');
    }
  };

  const removeDrawing = (id: string) => {
    setDrawings((prev) => prev.filter((d) => d.id !== id));
  };

  const clearAllDrawings = () => {
    setDrawings([]);
    setPendingPoint(null);
  };

  const exportPineScript = () => {
    const pine = `//@version=5\nindicator("Swing Intel Strategy Lines · Visual Only", overlay=true)\n// Visual reference only. Swing Intel is the source of truth. No orders are placed.\ntrigger = ${Number(effectiveTrigger || 0)}\nstopLine = ${Number(effectiveStop || 0)}\ntarget1 = ${Number(effectiveTarget || 0)}\ntarget2 = ${Number(effectiveTarget2 || 0)}\nplot(trigger > 0 ? trigger : na, "Trigger", color=color.green, linewidth=2, style=plot.style_linebr)\nplot(stopLine > 0 ? stopLine : na, "Stop", color=color.red, linewidth=2, style=plot.style_linebr)\nplot(target1 > 0 ? target1 : na, "Target 1", color=color.aqua, linewidth=1, style=plot.style_linebr)\nplot(target2 > 0 ? target2 : na, "Target 2", color=color.teal, linewidth=1, style=plot.style_linebr)\n`;
    const blob = new Blob([pine], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `${symbol}-visual-lines.pine`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  // Compute screen coordinates for SVG drawings
  const renderedDrawings: RenderedDrawing[] = useMemo(() => {
    if (!chartInstanceRef.current || !candleSeriesRef.current) return [];
    const chart = chartInstanceRef.current;
    const series = candleSeriesRef.current;

    return drawings.map((d): RenderedDrawing => {
      if (d.type === 'hline' && d.price != null) {
        const y = series.priceToCoordinate(d.price);
        return { ...d, yCoord: y };
      }
      if (d.p1 && d.p2) {
        const x1 = chart.timeScale().timeToCoordinate(d.p1.time);
        const y1 = series.priceToCoordinate(d.p1.price);
        const x2 = chart.timeScale().timeToCoordinate(d.p2.time);
        const y2 = series.priceToCoordinate(d.p2.price);
        return { ...d, x1, y1, x2, y2 };
      }
      return { ...d };
    });
  }, [drawings, renderTick]);

  // Compute VCP Base box coordinates
  const vcpBaseBox = useMemo(() => {
    if (!planValid || !strategyData?.vcp_base || !chartInstanceRef.current || !candleSeriesRef.current) return null;
    const base = strategyData.vcp_base;
    const chart = chartInstanceRef.current;
    const series = candleSeriesRef.current;

    const x1 = chart.timeScale().timeToCoordinate(base.start_time as Time);
    const x2 = chart.timeScale().timeToCoordinate(base.end_time as Time);
    const yTop = series.priceToCoordinate(base.base_high);
    const yBottom = series.priceToCoordinate(base.base_low);

    if (x1 == null || x2 == null || yTop == null || yBottom == null) return null;

    return {
      x: Math.min(x1, x2),
      y: Math.min(yTop, yBottom),
      width: Math.max(10, Math.abs(x2 - x1)),
      height: Math.max(10, Math.abs(yBottom - yTop)),
      high: base.base_high,
      low: base.base_low,
      pivot: base.pivot,
      bars: base.base_bars,
    };
  }, [strategyData, renderTick]);

  const activeBar = (hoveredBar ? displayByTimeRef.current.get(timeKey(hoveredBar.time)) : null) || displayBars[displayBars.length - 1];

  const coverageLabel = chartBars.length
    ? `${typeof chartBars[0].time === 'number' ? new Date(chartBars[0].time * 1000).toISOString().slice(0,10) : chartBars[0].time} → ${typeof chartBars[chartBars.length - 1].time === 'number' ? new Date(Number(chartBars[chartBars.length - 1].time) * 1000).toISOString().slice(0,10) : chartBars[chartBars.length - 1].time}`
    : 'No verified bars';
  const selectRange = (days: number | 'YTD' | null) => {
    const scale = chartInstanceRef.current?.timeScale();
    if (!scale || !displayBars.length) return;
    userInteracted.current = false;
    if (days === null) { scale.fitContent(); return; }
    const last = displayBars[displayBars.length - 1];
    const cutoff = days === 'YTD'
      ? Date.UTC(new Date(timeValue(last.time)).getUTCFullYear(), 0, 1)
      : timeValue(last.time) - days * 86400000;
    const first = displayBars.find(bar => timeValue(bar.time) >= cutoff) || displayBars[0];
    if (first.time === last.time) scale.setVisibleLogicalRange({ from: Math.max(0, displayBars.length - 2), to: displayBars.length } as any);
    else scale.setVisibleRange({ from: first.time as Time, to: last.time as Time });
  };
  const focusTrade = () => {
    const scale = chartInstanceRef.current?.timeScale();
    const range = defaultTradeRange(tradeMarkers || [], chartBars);
    if (scale && range && range.from !== range.to) scale.setVisibleRange(range);
  };

  return (
    <div className={`chart-viewport-root bg-slate-900 border border-slate-800 rounded-2xl flex flex-col overflow-hidden font-sans w-full ${fullHeight ? 'chart-viewport-immersive' : ''}`}>
      {/* 1. Header Toolbar: Symbol, Market, Timeframe, Live Feed Status, Quote Ticker */}
      <div className="chart-primary-toolbar px-3 sm:px-5 py-2 sm:py-3 border-b border-slate-800/90 bg-slate-900/90 flex flex-wrap items-center justify-between gap-2 sm:gap-3">
        <div className="chart-primary-items flex flex-wrap items-center gap-2 sm:gap-3">
          <div className="flex items-center gap-1.5 shrink-0 pl-2 border-l border-slate-800">
            <span className="font-extrabold text-white text-base tracking-tight">{symbol}</span>
            <span data-testid="chart-header-exchange" className="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-800 text-slate-300 border border-slate-700">
              {recordedExchangeLabel ?? exchangeLabel(symbol, market)}
            </span>
          </div>

          {/* Live Price Flash Badge (Bloomberg / Brokerage Terminal Style) */}
          {!auditMode && currentPrice != null && (
            <div
              className={`flex items-center gap-1 font-mono font-bold text-sm px-2.5 py-0.5 rounded-lg border transition-all duration-300 ${
                priceFlash === 'UP'
                  ? 'bg-emerald-950 border-emerald-500 text-emerald-300 ring-2 ring-emerald-500/50'
                  : priceFlash === 'DOWN'
                  ? 'bg-rose-950 border-rose-500 text-rose-300 ring-2 ring-rose-500/50'
                  : 'bg-slate-950/90 border-slate-700 text-white'
              }`}
            >
              <span className="text-xs text-slate-400">{market === 'IN' ? '₹' : '$'}</span>
              <span data-testid="chart-live-price">{currentPrice.toFixed(2)}</span><span className="text-[9px] text-slate-400">QUOTE</span>
              {priceFlash === 'UP' && <span className="text-[10px] text-emerald-400">▲</span>}
              {priceFlash === 'DOWN' && <span className="text-[10px] text-rose-400">▼</span>}
            </div>
          )}

          {/* Timeframe Selector with Full Resolutions */}
          {!staticDataset ? <div className="flex items-center bg-slate-950/80 rounded-lg p-0.5 border border-slate-800">
            {(['1m', '5m', '15m', '1h', '1D', '1W'] as const).map((tf) => (
              <button
                key={tf}
                onClick={() => setTimeframe(tf)}
                className={`px-2.5 py-1 rounded-md text-xs font-semibold transition ${
                  timeframe === tf
                    ? 'bg-indigo-600 text-white shadow-sm'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {tf}
              </button>
            ))}
          </div> : <span className="text-xs rounded border border-slate-700 px-2 py-1 text-slate-300">{timeframe} recorded candles</span>}

          {/* Independent external reference, not the paper record. */}
          {!staticDataset && <a href={tradingViewChartUrl(symbol, market)} target="_blank" rel="noopener noreferrer" title="Open independent TradingView website; data may differ or be delayed" className="chart-secondary-link px-2.5 py-1 rounded-md border border-slate-800 text-xs text-slate-300 hover:text-white">TradingView site</a>}

          {/* Live / Feed Status Pill */}
          <div className="flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold border bg-slate-950/60 border-slate-800">
            <span
              className={`w-2 h-2 rounded-full ${
                feedStatus === 'LIVE'
                  ? 'bg-emerald-400 animate-pulse'
                  : feedStatus === 'DELAYED'
                  ? 'bg-amber-400'
                  : feedStatus === 'STALE'
                  ? 'bg-rose-500'
                  : 'bg-slate-500'
              }`}
            />
            <span
              className={
                feedStatus === 'LIVE'
                  ? 'text-emerald-400'
                  : feedStatus === 'DELAYED'
                  ? 'text-amber-400'
                  : feedStatus === 'STALE'
                  ? 'text-rose-400'
                  : 'text-slate-400'
              }
            >
              {auditMode ? 'RECORDED' : marketOpen===false ? 'MARKET CLOSED' : sampleStatus==='SAMPLED'?(quoteTransport==='STREAM'?'LIVE BROKER SAMPLED':'LIVE REST SAMPLED'):sampleStatus==='PROVIDER'?'LIVE PROVIDER CANDLES':sampleStatus==='QUOTE_ONLY'?'LIVE QUOTE ONLY':feedStatus==='LIVE'?'LIVE QUOTE / PROVIDER CANDLES':feedStatus}
            </span>
            <span className="text-slate-600">|</span>
            <span className="text-slate-400 text-[10px]">{providerName}</span>
          </div>

          {!auditMode && lastQuoteTime && (
            <span className="chart-secondary-link text-[10px] text-slate-500 hidden sm:inline">
              Updated: {new Date(lastQuoteTime).toLocaleTimeString()}
            </span>
          )}
          <button type="button" aria-label="Fit chart to loaded candles" title="Fit chart to loaded candles (reset zoom)" onClick={()=>selectRange(null)} disabled={!chartBars.length} className="chart-fit-control flex items-center gap-1 rounded border border-slate-700 px-2 py-1 text-xs text-slate-300 disabled:opacity-40"><ScanLine className="w-3.5 h-3.5"/>Fit</button>
          {fullHeight && <button type="button" aria-expanded={showFullscreenTools} aria-controls={secondaryToolsId} onClick={()=>setShowFullscreenTools(v=>!v)} className="text-xs rounded border border-slate-700 px-2 py-1 text-slate-300">Tools &amp; data {showFullscreenTools ? '−' : '+'}</button>}
        </div>
      </div>
      {fullHeight && feedStatus!=='LIVE' && !auditMode && <div className="chart-compact-warning text-[10px] text-amber-300 px-2 py-0.5">{marketOpen===false ? "Market closed — last available candles." : "Historical / delayed quotes — verify on your broker."}</div>}
      <div id={secondaryToolsId} data-expanded={showFullscreenTools} className="chart-secondary-tools">

      {/* ⚠ DELAYED DATA BANNER — always shown, prevents acting on stale chart prices */}
      {!auditMode && feedStatus !== 'LIVE' && (
        <div className="px-4 py-1.5 bg-amber-950/60 border-b border-amber-800/40 flex items-center gap-2 text-[10px] text-amber-400">
          <AlertCircle className="w-3.5 h-3.5 flex-shrink-0" />
          <span>
            <strong>{marketOpen===false?'MARKET CLOSED':'HISTORICAL / DELAYED DATA'}</strong> — {marketOpen===false?'Last available market candles and recorded quote.':'Candles may not reflect a current trade.'}
            {currentPrice != null && (
              <> Latest quote: <strong className="text-amber-200">{market === 'IN' ? '₹' : '$'}{currentPrice.toFixed(2)}</strong></>
            )}
            {' '}Always confirm on your broker before placing any trade.
          </span>
        </div>
      )}

      {!staticDataset && marketOpen!==false && <div data-testid="chart-live-sampling" className="border-b border-slate-800 px-4 py-1.5 text-[11px] text-slate-400">
        {sampleStatus==='SAMPLED'?(quoteTransport==='STREAM'?'Live sampled candles · authenticated broker stream; official matching OHLC and 60s provider-history reconciliation.':'Live sampled candles · REST fallback every ~10s; provider-history reconciliation every 60s.')+' Amber wicks indicate provisional prices. First observed quote is not an official opening; volume and indicators remain provider snapshots.':sampleStatus==='PROVIDER'?'Live provider OHLC for this exact interval; no synthesized prices or volume.':sampleStatus==='QUOTE_ONLY'?'Verified current quote; candle source/price basis is incompatible or unavailable. History remains unchanged.':sampleStatus==='PAUSED'?'Live sampling paused: no fresh verified quote. Previous observations retained, not live.':'Showing provider candles. Awaiting a verified current quote (no tick-by-tick claim).'}
        {market==='IN'&&<span data-testid="chart-stream-status" className="ml-2 text-slate-500">Broker stream: {streamStatus}</span>}
        {latency&&<span data-testid="chart-quote-latency" title="Provider frame minus last trade; browser arrival minus backend receipt (wall-clock skew possible); next animation frame is an approximate render opportunity, not confirmed pixel paint." className="block mt-0.5 text-slate-500">LTT {new Date(latency.ltt).toLocaleTimeString()} · {latency.frame!=null?`frame − LTT ${latency.frame-latency.ltt} ms · `:''}{latency.received!=null?`arrival − relay ${latency.browser-latency.received} ms (approx.) · `:''}{latency.paint!=null?`render ~${Math.round(latency.paint)} ms`:''}</span>}
      </div>}

      {/* History controls: range changes zoom the observed data, never synthesize candles. */}
      <div className="px-3 sm:px-5 py-2 bg-slate-950 border-b border-slate-800 flex items-center gap-2 flex-wrap text-xs">
        <span className="text-slate-400">Range</span>
        {planValid && <button type="button" aria-expanded={showSetupTools} onClick={()=>setShowSetupTools(v=>!v)} className="min-h-[36px] px-2 rounded border border-slate-700 text-slate-300">Chart tools {showSetupTools ? '▴' : '▾'}</button>}
        {([[1,'1D'],[5,'5D'],[30,'1M'],[90,'3M'],[180,'6M'],['YTD','YTD'],[365,'1Y'],[730,'2Y'],[1826,'5Y']] as const).map(([days,label]) =>
          <button key={label} type="button" onClick={() => selectRange(days)} disabled={!chartBars.length}
            className="px-2 py-1 rounded border border-slate-800 text-slate-300 hover:bg-slate-800 disabled:opacity-40" aria-label={`Zoom range ${label}`}>{label}</button>)}
        <button type="button" onClick={() => selectRange(null)} disabled={!chartBars.length} className="px-2 py-1 rounded border border-slate-800 text-slate-300 hover:bg-slate-800 disabled:opacity-40">All loaded</button>
        {auditMode && <button type="button" onClick={focusTrade} disabled={!chartBars.length} className="px-2 py-1 rounded border border-indigo-800 text-indigo-300 hover:bg-indigo-950 disabled:opacity-40">Focus trade</button>}
        {history?.has_more && history.next_before && <button type="button" onClick={() => void loadOlder()} disabled={loadingOlder}
          className="px-2 py-1 rounded bg-indigo-600 text-white disabled:opacity-50 flex items-center gap-1">
          {loadingOlder ? 'Loading older…' : 'Load older candles'}</button>}
        <span data-testid="chart-history-coverage" className="text-slate-400 font-mono text-[10px]">{chartBars.length} bars · {coverageLabel}</span>
        {history?.source && <span className="text-slate-400 text-[10px]">{history.source}{history.price_basis ? ` · ${history.price_basis}` : ''}</span>}
        {history?.has_more === false && <span className="text-slate-500 text-[10px]">No older page available</span>}
        <span className="text-slate-500 text-[10px]">Ranges zoom loaded candles; pan left or load older for additional history.</span>
        {history?.note && <p className="basis-full text-slate-400 text-[11px]">{history.note}</p>}
        {pageNotice && <p role="status" className="basis-full text-amber-300 text-[11px]">{pageNotice}</p>}
      </div>

      {/* 2. Advanced tools are available on demand; the planned chart defaults to a clear pane. */}
      {(!planValid || showSetupTools) && <div className="px-3 sm:px-5 py-2 bg-slate-950/70 border-b border-slate-800 flex items-center justify-between gap-2 text-xs overflow-x-auto scrollbar-none">
        {/* Moving Averages & Indicator Toggles */}
        <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
          <span className="text-slate-500 text-[11px] font-semibold flex items-center gap-1">
            <Layers className="w-3.5 h-3.5" /> Indicators:
          </span>

          <button
            onClick={() => togglePref('showEma20')}
            className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
              prefs.showEma20
                ? 'bg-amber-500/10 border-amber-500/40 text-amber-300'
                : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
            }`}
          >
            <span className="w-2 h-0.5 bg-amber-400 rounded"></span> EMA 20
          </button>

          <button
            onClick={() => togglePref('showEma50')}
            className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
              prefs.showEma50
                ? 'bg-orange-500/10 border-orange-500/40 text-orange-300'
                : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
            }`}
          >
            <span className="w-2 h-0.5 bg-orange-400 rounded"></span> EMA 50
          </button>

          <button
            onClick={() => togglePref('showSma50')}
            className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
              prefs.showSma50
                ? 'bg-blue-500/10 border-blue-500/40 text-blue-300'
                : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
            }`}
          >
            <span className="w-2 h-0.5 bg-blue-400 rounded"></span> SMA 50
          </button>

          <button
            onClick={() => togglePref('showSma150')}
            className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
              prefs.showSma150
                ? 'bg-teal-500/10 border-teal-500/40 text-teal-300'
                : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
            }`}
          >
            <span className="w-2 h-0.5 bg-teal-400 rounded"></span> SMA 150
          </button>

          <button
            onClick={() => togglePref('showSma200')}
            className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
              prefs.showSma200
                ? 'bg-purple-500/10 border-purple-500/40 text-purple-300'
                : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
            }`}
          >
            <span className="w-2 h-0.5 bg-purple-400 rounded"></span> SMA 200
          </button>

          <button
            onClick={() => togglePref('showVolume')}
            className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
              prefs.showVolume
                ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
                : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
            }`}
          >
            <span className="w-1.5 h-1.5 bg-emerald-400 rounded-sm"></span> Vol
          </button>

          <button
            onClick={() => togglePref('showRsi')}
            className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
              prefs.showRsi
                ? 'bg-purple-500/10 border-purple-500/40 text-purple-300'
                : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
            }`}
          >
            RSI Panel
          </button>

          <button
            onClick={() => togglePref('showAtr')}
            className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
              prefs.showAtr
                ? 'bg-cyan-500/10 border-cyan-500/40 text-cyan-300'
                : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
            }`}
          >
            ATR Panel
          </button>

          {/* Strategy Levels Hide/Show Toggles */}
          {planValid && (
            <div className="flex flex-wrap items-center gap-1.5 pl-2 border-l border-slate-800">
              <span className="text-slate-500 text-[11px] font-semibold flex items-center gap-1">
                <Target className="w-3.5 h-3.5 text-indigo-400" /> Levels:
              </span>

              <button
                onClick={() => togglePref('showEntryTrigger')}
                className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
                  prefs.showEntryTrigger
                    ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
                    : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
                }`}
                title="Toggle Entry / Buy Trigger Pivot Line"
              >
                <span className="w-2 h-0.5 bg-emerald-400 rounded"></span> Entry
              </button>

              <button
                onClick={() => togglePref('showStopLoss')}
                className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
                  prefs.showStopLoss
                    ? 'bg-rose-500/10 border-rose-500/40 text-rose-300'
                    : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
                }`}
                title="Toggle Stop Loss Risk Line"
              >
                <span className="w-2 h-0.5 bg-rose-400 rounded"></span> Stop Loss
              </button>

              <button
                onClick={() => togglePref('showTarget1')}
                className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
                  prefs.showTarget1
                    ? 'bg-cyan-500/10 border-cyan-500/40 text-cyan-300'
                    : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
                }`}
                title="Toggle Target 1"
              >
                <span className="w-2 h-0.5 bg-cyan-400 rounded"></span> Target 1
              </button>

              <button
                onClick={() => togglePref('showTarget2')}
                className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
                  prefs.showTarget2
                    ? 'bg-sky-500/10 border-sky-500/40 text-sky-300'
                    : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
                }`}
                title="Toggle Target 2"
              >
                <span className="w-2 h-0.5 bg-sky-400 rounded"></span> Target 2
              </button>

              <button
                onClick={() => togglePref('showVcpBase')}
                className={`px-2 py-0.5 rounded text-[11px] font-medium border transition flex items-center gap-1 ${
                  prefs.showVcpBase
                    ? 'bg-indigo-500/10 border-indigo-500/40 text-indigo-300'
                    : 'bg-slate-900 border-slate-800 text-slate-500 line-through'
                }`}
                title="Toggle VCP Consolidation Base Box"
              >
                <span className="w-1.5 h-1.5 bg-indigo-400 rounded-sm"></span> VCP Base
              </button>
            </div>
          )}
        </div>

        {/* Drawing Tools Toolbar */}
        <div className="flex items-center gap-2">
          <span className="text-slate-500 text-[11px] font-semibold">Draw:</span>

          <button
            onClick={() => {
              setActiveTool('cursor');
              setPendingPoint(null);
            }}
            title="Pan / Crosshair"
            className={`p-1.5 rounded border transition ${
              activeTool === 'cursor'
                ? 'bg-indigo-600 text-white border-indigo-500'
                : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-white'
            }`}
          >
            <Crosshair className="w-3.5 h-3.5" />
          </button>

          <button
            onClick={() => {
              setActiveTool('hline');
              setPendingPoint(null);
            }}
            title="Horizontal Price Line (Click on chart)"
            className={`p-1.5 rounded border transition ${
              activeTool === 'hline'
                ? 'bg-indigo-600 text-white border-indigo-500'
                : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-white'
            }`}
          >
            <Minus className="w-3.5 h-3.5" />
          </button>

          <button
            onClick={() => {
              setActiveTool('trendline');
              setPendingPoint(null);
            }}
            title="Trendline (Click 2 points)"
            className={`p-1.5 rounded border transition ${
              activeTool === 'trendline'
                ? 'bg-indigo-600 text-white border-indigo-500'
                : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-white'
            }`}
          >
            <TrendingUp className="w-3.5 h-3.5" />
          </button>

          <button
            onClick={() => {
              setActiveTool('rect');
              setPendingPoint(null);
            }}
            title="Rectangle / Base Area (Click 2 corners)"
            className={`p-1.5 rounded border transition ${
              activeTool === 'rect'
                ? 'bg-indigo-600 text-white border-indigo-500'
                : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-white'
            }`}
          >
            <Square className="w-3.5 h-3.5" />
          </button>

          <button
            onClick={() => { setActiveTool('fib'); setPendingPoint(null); }}
            title="Fibonacci retracement and extension (click two swing points)"
            className={`rounded border p-1.5 transition ${activeTool === 'fib' ? 'border-indigo-500 bg-indigo-600 text-white' : 'border-slate-800 bg-slate-900 text-slate-400 hover:text-white'}`}
          >
            <span className="px-0.5 text-[10px] font-bold">Fib</span>
          </button>

          {!auditMode && <button onClick={exportPineScript} title="Export current strategy lines to Pine Script (visual only)" className="rounded border border-slate-800 bg-slate-900 px-2 py-1.5 text-[10px] text-slate-400 hover:text-white">Export Pine · Visual only</button>}

          {drawings.length > 0 && (
            <button
              onClick={clearAllDrawings}
              title="Clear all manual drawings"
              className="p-1.5 rounded border bg-slate-900 border-slate-800 text-rose-400 hover:bg-rose-950/40 hover:border-rose-800 transition"
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          )}

        </div>
      </div>}

      {/* 3. Strategy Header Banner: VCP / Pullback Setup, Trigger, SL, Target & Trend Template */}
      {strategyData && (
        <div className="px-3 sm:px-5 py-2 bg-slate-950/90 border-b border-slate-800 flex items-center justify-between gap-2 text-xs flex-wrap">
          <div className="flex flex-wrap items-center gap-2 sm:gap-3 min-w-0">
            <div className="flex items-center gap-1.5">
              <span className="px-2 py-0.5 rounded font-bold bg-indigo-950 text-indigo-300 border border-indigo-800">
                {planValid ? strategyData.setup + ' PLAN' : 'MONITORING / NO ACTIVE PLAN'}
              </span>
              <span
                className={`px-2 py-0.5 rounded font-semibold text-[10px] ${
                  strategyData.state.includes('CONFIRMED')
                    ? 'bg-emerald-950 text-emerald-300 border border-emerald-800'
                    : strategyData.state === 'APPROACHING'
                    ? 'bg-amber-950 text-amber-300 border border-amber-800'
                    : 'bg-slate-800 text-slate-300 border border-slate-700'
                }`}
              >
                {strategyData.state}
              </span>
            </div>

            {planValid && <span data-testid="setup-position-preview" className="text-slate-400">Planned setup · not a fill{strategyData.setup_session ? ' · ' + strategyData.setup_session : ''}{planAnchor < 0 ? ' · exact setup candle unavailable' : ''}</span>}
            {effectiveTrigger && (
              <span className="font-mono text-emerald-400 font-semibold">
                Planned entry: ₹{effectiveTrigger.toFixed(2)}
              </span>
            )}
            {effectiveEntryHigh && (
              <span className="font-mono text-teal-400 text-slate-400">
                Entry ceiling: ₹{effectiveEntryHigh.toFixed(2)}
              </span>
            )}
            {effectiveStop && (
              <span className="font-mono text-rose-400 font-semibold">
                Stop Loss: ₹{effectiveStop.toFixed(2)}
              </span>
            )}
            {effectiveTarget && (
              <span className="font-mono text-cyan-400 font-semibold">
                Target: ₹{effectiveTarget.toFixed(2)}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {planAnchor >= 0 && <button className="min-h-[44px] px-3 rounded bg-slate-800 text-indigo-300" onClick={()=>chartInstanceRef.current?.timeScale().setVisibleLogicalRange({from:Math.max(0,planAnchor-42),to:planAnchor+14})}>Focus setup</button>}
            {/* Trend Template Pass/Fail badge */}
            {strategyData.trend_template && strategyData.trend_template.length > 0 && (
              <button
                onClick={() => setShowStrategyDrawer(!showStrategyDrawer)}
                className="flex items-center gap-1.5 px-2.5 py-1 rounded bg-slate-900 border border-slate-700 hover:border-indigo-500 text-slate-300 transition text-[11px]"
              >
                <Activity className="w-3.5 h-3.5 text-indigo-400" />
                <span>
                  Trend Template:{' '}
                  <span className="font-bold text-white">
                    {strategyData.trend_template.filter((r) => r.passed).length} /{' '}
                    {strategyData.trend_template.length}
                  </span>
                </span>
                {showStrategyDrawer ? (
                  <ChevronUp className="w-3.5 h-3.5 text-slate-400" />
                ) : (
                  <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
                )}
              </button>
            )}
          </div>
        </div>
      )}

      {/* 4. Strategy Details Dropdown: Minervini Trend Template & Strategy Rationale */}
      {showStrategyDrawer && strategyData && (
        <div className="px-5 py-4 bg-slate-950 border-b border-slate-800 text-xs flex flex-col gap-3 animate-fadeIn">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Trend Template Checklist */}
            {strategyData.trend_template && strategyData.trend_template.length > 0 && (
              <div className="bg-slate-900/80 p-3 rounded-xl border border-slate-800">
                <h4 className="font-bold text-white text-xs mb-2 flex items-center gap-1.5">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                  Minervini Stage 2 Trend Template Criteria
                </h4>
                <div className="space-y-1.5">
                  {strategyData.trend_template.map((rule, idx) => (
                    <div
                      key={idx}
                      className="flex items-center justify-between text-[11px] py-1 border-b border-slate-800/60 last:border-0"
                    >
                      <div className="flex items-center gap-2">
                        {rule.passed ? (
                          <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 flex-shrink-0" />
                        ) : (
                          <XCircle className="w-3.5 h-3.5 text-rose-400 flex-shrink-0" />
                        )}
                        <span className={rule.passed ? 'text-slate-300' : 'text-slate-400'}>
                          {rule.rule}
                        </span>
                      </div>
                      <div className="font-mono text-slate-400 text-[10px]">
                        {rule.actual} <span className="text-slate-600">({rule.expected})</span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Setup Rationale & VCP Details */}
            <div className="bg-slate-900/80 p-3 rounded-xl border border-slate-800 flex flex-col justify-between">
              <div>
                <h4 className="font-bold text-white text-xs mb-2 flex items-center gap-1.5">
                  <Zap className="w-4 h-4 text-amber-400" />
                  Pattern & Setup Rationale
                </h4>
                <ul className="space-y-1.5 text-slate-300 text-[11px]">
                  {strategyData.reasons.map((reason, idx) => (
                    <li key={idx} className="flex items-start gap-1.5">
                      <span className="text-indigo-400 font-bold">•</span>
                      <span>{reason}</span>
                    </li>
                  ))}
                </ul>
              </div>

              {strategyData.vcp_base && (
                <div className="mt-3 pt-3 border-t border-slate-800 text-[11px] text-slate-400 flex items-center justify-between font-mono">
                  <span>Base Sessions: {strategyData.vcp_base.base_bars}</span>
                  <span>Pivot: ₹{strategyData.vcp_base.base_high.toFixed(2)}</span>
                  <span>Base Low: ₹{strategyData.vcp_base.base_low.toFixed(2)}</span>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      </div>
      {/* 5. Chart Body: native Lightweight Charts and interactive drawing overlay */}
      <div className={`chart-canvas-region relative w-full ${fullHeight ? 'min-h-0 flex-1' : planValid ? 'min-h-[330px]' : 'min-h-[380px] sm:min-h-[560px] h-[400px] sm:h-[560px]'} bg-slate-950`}
        style={planValid && !fullHeight ? {height:'clamp(330px, calc(100dvh - 325px), 650px)',flex:'0 0 auto'} : undefined}>
            {loading && (
              <div className="absolute inset-0 z-30 flex flex-col items-center justify-center bg-slate-950/70 backdrop-blur-sm text-slate-400 text-sm gap-2">
                <RefreshCw className="w-6 h-6 animate-spin text-indigo-400" />
                <span>Loading {timeframe} candlestick bars...</span>
              </div>
            )}

            {error && (
              <div className="absolute inset-0 z-30 flex flex-col items-center justify-center bg-slate-950/90 text-rose-400 text-sm gap-3 p-6 text-center">
                <AlertCircle className="w-8 h-8 text-rose-400" />
                <span className="max-w-md">{error}</span>
                <div className="flex flex-wrap items-center justify-center gap-3 mt-2">
                  <button
                    onClick={() => fetchBarsData(false)}
                    className="px-3.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-white text-xs font-semibold transition"
                  >
                    Retry Load
                  </button>
                  {!staticDataset && <a href={tradingViewChartUrl(symbol, market)} target="_blank" rel="noopener noreferrer" className="px-3.5 py-1.5 rounded-lg border border-slate-600 text-white text-xs font-semibold">Open on TradingView</a>}
                </div>
              </div>
            )}

            {staticDataset && !chartBars.length && !loading && <div role="status" className="absolute inset-0 z-20 flex items-center justify-center p-6 text-sm text-slate-400 text-center">No verified candles for this recorded trade.</div>}
            {/* Lightweight Charts mounting DOM container */}
            <div
              ref={chartContainerRef}
              data-testid={isChartReady && !loading ? "chart-ready" : undefined}
              data-view-from={userPanRangeRef.current ? String(userPanRangeRef.current.from) : undefined}
              data-view-to={userPanRangeRef.current ? String(userPanRangeRef.current.to) : undefined}
              className={`w-full ${fullHeight ? "absolute inset-0 h-full min-h-0" : planValid ? "h-full min-h-[330px]" : "h-[400px] sm:h-[560px] min-h-[380px] sm:min-h-[560px]"}`}
            />

        {/* SVG Drawing Overlay */}
        <svg
          onClick={handleOverlayClick}
          className={`absolute inset-0 w-full h-full ${
            activeTool === 'cursor' ? 'pointer-events-none' : 'pointer-events-auto cursor-crosshair'
          }`}
        >
          {/* VCP Base Consolidation Area Highlight Box */}
          {prefs.showVcpBase && vcpBaseBox && (
            <g className="pointer-events-none">
              <rect
                x={vcpBaseBox.x}
                y={vcpBaseBox.y}
                width={vcpBaseBox.width}
                height={vcpBaseBox.height}
                fill="#6366f1"
                fillOpacity="0.08"
                stroke="#6366f1"
                strokeWidth="1.2"
                strokeDasharray="3 3"
                rx="3"
              />
              <text
                x={vcpBaseBox.x + 8}
                y={vcpBaseBox.y + 16}
                fill="#818cf8"
                fontSize="10"
                fontFamily="sans-serif"
                fontWeight="bold"
              >
                VCP BASE ({vcpBaseBox.bars} Bars)
              </text>
            </g>
          )}

          {/* Render User Manual Drawings */}
          {renderedDrawings.map((d) => {
            if (d.type === 'hline' && d.yCoord != null) {
              return (
                <g key={d.id} className="group cursor-pointer pointer-events-auto">
                  <line
                    x1="0"
                    y1={d.yCoord}
                    x2="100%"
                    y2={d.yCoord}
                    stroke={d.color}
                    strokeWidth="1.5"
                    strokeDasharray="4 4"
                  />
                  <text
                    x="8"
                    y={d.yCoord - 4}
                    fill={d.color}
                    fontSize="10"
                    fontFamily="monospace"
                    fontWeight="bold"
                  >
                    HL: {d.price?.toFixed(2)}
                  </text>
                </g>
              );
            }

            if (d.type === 'trendline' && d.x1 != null && d.y1 != null && d.x2 != null && d.y2 != null) {
              return (
                <g key={d.id} className="cursor-pointer pointer-events-auto">
                  <line
                    x1={d.x1}
                    y1={d.y1}
                    x2={d.x2}
                    y2={d.y2}
                    stroke={d.color}
                    strokeWidth="2"
                  />
                  <circle cx={d.x1} cy={d.y1} r="3" fill={d.color} />
                  <circle cx={d.x2} cy={d.y2} r="3" fill={d.color} />
                </g>
              );
            }

            if (d.type === 'fib' && d.p1 && d.p2 && d.x1 != null && d.x2 != null) {
              const levels = [0, 0.382, 0.5, 0.618, 0.786, 1, 1.272, 1.618];
              const delta = d.p2.price - d.p1.price;
              return <g key={d.id} className="pointer-events-auto">{levels.map((level) => {
                const price = d.p1!.price + delta * level;
                const y = candleSeriesRef.current?.priceToCoordinate(price);
                if (y == null) return null;
                return <g key={level}><line x1={Math.min(d.x1!, d.x2!)} y1={y} x2={Math.max(d.x1!, d.x2!)} y2={y} stroke={d.color} strokeWidth="1" strokeDasharray={level > 1 ? '2 4' : '4 3'} opacity="0.8"/><text x={Math.max(d.x1!, d.x2!) + 4} y={y - 2} fill={d.color} fontSize="9" fontFamily="monospace">{(level * 100).toFixed(1)}% · {price.toFixed(2)}</text></g>;
              })}</g>;
            }

            if (d.type === 'rect' && d.x1 != null && d.y1 != null && d.x2 != null && d.y2 != null) {
              const x = Math.min(d.x1, d.x2);
              const y = Math.min(d.y1, d.y2);
              const w = Math.abs(d.x2 - d.x1);
              const h = Math.abs(d.y2 - d.y1);
              return (
                <g key={d.id} className="cursor-pointer pointer-events-auto">
                  <rect
                    x={x}
                    y={y}
                    width={w}
                    height={h}
                    fill={d.color}
                    fillOpacity="0.12"
                    stroke={d.color}
                    strokeWidth="1.5"
                    strokeDasharray="3 3"
                    rx="2"
                  />
                </g>
              );
            }

            return null;
          })}
        </svg>
  </div>

      {/* 4. Bottom Status & Crosshair Bar: Live OHLCV, RSI, ATR, and Range Info */}
      <div className="chart-bottom-toolbar shrink-0 px-4 py-2.5 bg-slate-950/90 border-t border-slate-800/80 flex flex-wrap items-center justify-between gap-3 text-xs font-mono">
        {activeBar ? (
          <div data-testid="chart-active-candle" data-candle-time={String(activeBar.time)} data-sampled={activeBar.sampled?'true':'false'} className="flex flex-wrap items-center gap-3 text-slate-300">
            {activeBar.sampled&&<span className="text-amber-300">Sampled OHLC</span>}
            <span>
              O: <span className="text-slate-100 font-semibold">{activeBar.open.toFixed(2)}</span>
            </span>
            <span>
              H: <span className="text-emerald-400 font-semibold">{activeBar.high.toFixed(2)}</span>
            </span>
            <span>
              L: <span className="text-rose-400 font-semibold">{activeBar.low.toFixed(2)}</span>
            </span>
            <span>
              C: <span className="text-indigo-300 font-bold">{activeBar.close.toFixed(2)}</span>
            </span>
            {activeBar.volume > 0 && (
              <span className="text-slate-400">
                Vol: <span className="text-slate-200 font-semibold">{(activeBar.volume / 1000).toFixed(0)}k</span>
              </span>
            )}
            {activeBar.rsi14 && (
              <span>
                RSI: <span className="text-purple-400 font-semibold">{activeBar.rsi14.toFixed(1)}</span>
              </span>
            )}
            {activeBar.atr14 && (
              <span>
                ATR: <span className="text-cyan-400 font-semibold">{activeBar.atr14.toFixed(2)}</span>
              </span>
            )}
          </div>
        ) : (
          <div className="text-slate-500 text-[11px] flex items-center gap-2">
            <span>Hover / drag crosshair over any candle to inspect OHLCV, RSI & ATR</span>
          </div>
        )}
        <div className="chart-bottom-info flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
          <a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer" className="text-slate-400 hover:text-white">TradingView Lightweight Charts</a>
          <span>{chartBars.length} Provider Bars{samples.length?` · ${samples.length} sampled`:''}</span>
          <span>•</span>
          <span>{timeframe} Interval</span>
          <span data-testid="chart-timezone" className="shrink-0 font-semibold text-slate-300">{market === "IN" ? "IST (UTC+5:30)" : "New York time (ET)"}</span>
        </div>
      </div>
    </div>
  );
};
