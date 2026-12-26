import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  BarChart3,
  CheckCircle,
  Clock,
  Eye,
  Layers,
  ListFilter,
  RefreshCw,
  Shield,
  Sparkles,
  TrendingUp,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { apiClient, type StrategyOverlay } from '../api/client';
import { AiResearchCard } from '../components/AiResearchCard';
import { ChartModal } from '../components/ChartModal';
import { validPlannedSetup } from '../components/chartTradeOverlay';
import { MarketPulseWidget } from '../components/MarketPulseWidget';
import { SignalCard } from '../components/SignalCard';
import { TakeTradeModal } from '../components/TakeTradeModal';
import { Signal, TradePlan } from '../types';
import { isTabVisible, isMarketOpenClient } from '../utils/polling';

interface DashboardPageProps {
  currentMarket: 'IN' | 'US';
  onMarketChange?: (market: 'IN' | 'US') => void;
}

export const DashboardPage: React.FC<DashboardPageProps> = ({ currentMarket, onMarketChange }) => {
  const [plan, setPlan] = useState<TradePlan | null>(null);
  const [planError, setPlanError] = useState<string | null>(null);
  const [valueError, setValueError] = useState(false);
  const [valueLoading, setValueLoading] = useState(true);
  const [scanError, setScanError] = useState<string | null>(null);
  const mounted = useRef(false);
  const planRequest = useRef(0);
  const valueRequest = useRef(0);
  const [valueIdeas, setValueIdeas] = useState<any[]>([]);
  const [valueRadarSummary, setValueRadarSummary] = useState<any>(null);
  const [valueRadarExplanation, setValueRadarExplanation] = useState<string>('');
  const [valueRadarAdded, setValueRadarAdded] = useState<Record<string, boolean>>({});

  const updateValueRadar = (res: any) => {
    if (Array.isArray(res)) {
      setValueIdeas(res);
      setValueRadarSummary(null);
      setValueRadarExplanation('');
    } else if (res && Array.isArray(res.ideas)) {
      setValueIdeas(res.ideas);
      setValueRadarSummary(res.summary);
      setValueRadarExplanation(typeof res.explanation === 'string' ? res.explanation : '');
    } else {
      throw new Error('Unknown Value Radar response');
    }
  };
  const [loading, setLoading] = useState(true);
  const [scanning, setScanning] = useState(false);
  const [selectedChartSymbol, setSelectedChartSymbol] = useState<string | null>(null);
  const [selectedSetup, setSelectedSetup] = useState<StrategyOverlay | null>(null);
  const [tradeModalSignal, setTradeModalSignal] = useState<Signal | null>(null);
  const [oppFilter, setOppFilter] = useState<'ALL' | 'SETUPS' | 'APPROACHING' | 'BLOCKED' | 'HELD' | 'TREND' | 'FUNDAMENTALS' | 'NEWS' | 'RISK' | 'PASS' | 'PRE_BREAKOUT'>('ALL');
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);

  const validatePlan = (data: TradePlan) => {
    if (!data || data.market !== currentMarket || !data.regime || !Array.isArray(data.signals)) throw new Error('Invalid trade plan response');
    return data;
  };

  const fetchValueRadar = async () => {
    const request = ++valueRequest.current;
    setValueLoading(true);
    setValueError(false);
    try {
      const res = await apiClient.getValueRadar(currentMarket);
      if (!mounted.current || request !== valueRequest.current) return;
      updateValueRadar(res);
    } catch {
      if (!mounted.current || request !== valueRequest.current) return;
      setValueIdeas([]);
      setValueRadarSummary(null);
      setValueRadarExplanation('');
      setValueError(true);
    } finally {
      if (mounted.current && request === valueRequest.current) setValueLoading(false);
    }
  };

  const fetchPlan = async (isSilent = false) => {
    const request = ++planRequest.current;
    if (!isSilent) setLoading(true);
    setPlanError(null);
    void fetchValueRadar();
    try {
      const data = validatePlan(await apiClient.getTradePlan(currentMarket));
      if (!mounted.current || request !== planRequest.current) return;
      setPlan(data);
      setLastUpdated(new Date());
    } catch {
      if (!mounted.current || request !== planRequest.current) return;
      setPlan(null);
      setLastUpdated(null);
      setPlanError('Trade plan unavailable. Market coverage could not be verified.');
    } finally {
      if (mounted.current && request === planRequest.current) setLoading(false);
    }
  };

  const handleRunScan = async () => {
    try {
      setScanning(true);
      setScanError(null);
      const res = await apiClient.runScan(currentMarket);
      if (!mounted.current) return;
      if (res && typeof res === 'object' && 'signals' in res) {
        planRequest.current++;
        setPlan(validatePlan(res as TradePlan));
        setLoading(false);
        setPlanError(null);
        setLastUpdated(new Date());
        void fetchValueRadar();
        return;
      }
      for (let i = 0; i < 60 && mounted.current; i++) {
        await new Promise(resolve => setTimeout(resolve, 3000));
        if (!mounted.current) return;
        const statusRes = await apiClient.getScanStatus(currentMarket);
        if (!mounted.current) return;
        if (statusRes.status === 'COMPLETED') {
          await fetchPlan(true);
          return;
        }
        if (statusRes.status === 'FAILED') throw new Error('Background scan failed');
      }
      if (mounted.current) setScanError('Scan is not yet confirmed complete. Refresh the trade plan to check again.');
    } catch {
      if (mounted.current) setScanError('Scan could not be confirmed. No new scan result is being claimed.');
    } finally {
      if (mounted.current) setScanning(false);
    }
  };

  useEffect(() => {
    mounted.current = true;
    void fetchPlan(false);
    const interval = setInterval(() => {
      if (isTabVisible() && isMarketOpenClient(currentMarket)) void fetchPlan(true);
    }, 60000);
    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible' && isMarketOpenClient(currentMarket)) void fetchPlan(true);
    };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      mounted.current = false;
      planRequest.current++;
      valueRequest.current++;
      clearInterval(interval);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [currentMarket]);

  const handleOpenChart = (symbol: string, candidate?: Signal) => {
    // Freeze the exact clicked row. A later scan or another setup for the same
    // symbol must not silently replace its planned prices.
    setSelectedSetup(candidate && candidate.symbol === symbol && candidate.market === currentMarket ? {
      signal_id: candidate.id, setup: candidate.setup, state: candidate.state,
      trigger: candidate.trigger, stop: candidate.stop, target1: candidate.target1,
      entry_zone_high: candidate.entry_zone_high, reasons: candidate.reasons || [],
      setup_session: plan?.session_date || null, valid_until: candidate.valid_until || null
    } : null);
    setSelectedChartSymbol(symbol);
  };

  const handleTakeTradeSubmit = async (data: any) => {
    try {
      await apiClient.createPosition(data);
      setTradeModalSignal(null);
      alert(`Position recorded successfully for ${data.symbol}! Remember to place your stop-loss order at your broker.`);
    } catch (e) {
      alert('Error creating position: ' + e);
    }
  };

  const handleAddValueIdea = async (symbol: string) => {
    try {
      const lists: any[] = await apiClient.getWatchlists(currentMarket);
      const target = lists.find((list) => list.is_default) || lists[0];
      if (!target) throw new Error('No watchlist is available for this market.');
      await apiClient.addWatchlistItem(target.id, { symbol, source: 'VALUE_RADAR', notes: 'Research idea; not a trade signal.' });
      setValueRadarAdded((previous) => ({ ...previous, [symbol]: true }));
    } catch (error) {
      alert(`Could not add ${symbol} to a watchlist: ${error}`);
    }
  };

  const actionableSignals = (plan?.signals || []).filter(
    (s) => s.state !== 'NO_SETUP' && s.state !== 'BLOCKED' && (s.trigger || 0) > 0 && s.setup !== 'MONITORING'
  );
  const candidates = plan?.candidate_opportunities || [];
  const funnel = (plan?.funnel && plan.funnel.length > 0) ? plan.funnel : [
    { key: 'ALL', label: 'Scanned', count: plan?.passed_filters ?? null, denominator: plan?.universe_size ?? null, tooltip: 'Passed data, liquidity ADV, price floor and volatility cap' },
    { key: 'TREND', label: 'Trend OK', count: null, denominator: plan?.passed_filters ?? null, tooltip: 'Minervini Stage 2 Trend Template pass' },
    { key: 'SETUPS', label: plan?.regime?.allows_entries ? 'Valid Setups' : 'Patterns (blocked by regime)', count: plan?.candidate_opportunities ? candidates.filter(s => s.setup !== 'MONITORING').length : null, denominator: null, tooltip: 'Consolidation base / pullback detected' },
    { key: 'FUNDAMENTALS', label: 'Fundamentals OK', count: null, denominator: null, tooltip: 'Fundamental health checks not RED' },
    { key: 'NEWS', label: 'News clear', count: null, denominator: null, tooltip: 'No earnings blackout or adverse disclosures' },
    { key: 'RISK', label: 'Risk OK', count: null, denominator: null, tooltip: 'Risk gates and regime filter pass' },
    { key: 'PASS', label: 'PASS', count: plan?.signals ? actionableSignals.length : null, denominator: null, tooltip: 'Approved actionable setups' },
  ];

  return (
    <div className="flex flex-col gap-5 min-w-0">
      <div>
        <h1 className="text-xl sm:text-2xl font-bold text-white">Trading workspace</h1>
        <p className="mt-1 text-xs sm:text-sm text-slate-400">Review market setups, configure strategies, and follow live-data paper results. No automated broker orders.</p>
      </div>
      <nav aria-label="Paper workflow shortcuts" className="grid grid-cols-2 xl:grid-cols-4 gap-2 sm:gap-3">
        {[
          { to: '/strategy-lab', label: 'Swing strategies', detail: 'Configure & test', icon: Activity },
          { to: '/strategy-lab?tab=paper', label: 'Swing paper results', detail: 'Review study performance', icon: BarChart3 },
          { to: '/strategy-lab?market=fno', label: 'F&O strategies', detail: 'Configure & test', icon: Layers },
          { to: '/fno-signals', label: 'F&O paper signals', detail: 'Monitor live-data signals', icon: Eye },
        ].map(item => <Link key={item.to} to={item.to} className="block min-w-0 min-h-[76px] rounded-xl bg-slate-900 hover:bg-slate-800 border border-slate-800 p-3 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400">
          <span className="flex items-start gap-1.5 text-xs sm:text-sm font-semibold text-indigo-200"><item.icon className="w-4 h-4 shrink-0" />{item.label}</span>
          <span className="block mt-1.5 text-[11px] leading-snug text-slate-400">{item.detail}</span>
        </Link>)}
      </nav>
      {/* Top Banner: Market Regime & Overview */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 mb-1">
            <span className="text-xs uppercase font-bold tracking-wider text-slate-400">
              {currentMarket === 'IN' ? 'NSE Nifty 50 Regime' : 'US S&P 500 Regime'}
            </span>
            <span
              className={`px-2 py-0.5 rounded text-xs font-bold ${
                plan?.regime.status === 'BULLISH'
                  ? 'bg-emerald-950 text-emerald-400 border border-emerald-800'
                  : plan?.regime.status === 'CAUTION'
                  ? 'bg-amber-950 text-amber-400 border border-amber-800'
                  : 'bg-rose-950 text-rose-400 border border-rose-800'
              }`}
            >
              {plan?.regime.status || (loading ? 'CHECKING...' : 'UNAVAILABLE')}
            </span>
          </div>
          <p className="text-sm text-slate-300 font-medium">
            {plan?.regime.detail || (loading ? 'Evaluating market trend conditions...' : 'Market regime could not be verified.')}
          </p>
          {plan?.regime && (
            <div className="flex flex-wrap items-center gap-2 sm:gap-4 text-xs font-mono text-slate-400 mt-2">
              <span>Close: <strong className="text-white">{plan.regime.last_close > 0 && Number.isFinite(plan.regime.last_close) ? plan.regime.last_close.toFixed(2) : 'Unavailable'}</strong></span>
              <span>50 SMA: <strong className="text-blue-400">{plan.regime.sma50 > 0 && Number.isFinite(plan.regime.sma50) ? plan.regime.sma50.toFixed(2) : 'Unavailable'}</strong></span>
              <span>200 SMA: <strong className="text-purple-400">{plan.regime.sma200 > 0 && Number.isFinite(plan.regime.sma200) ? plan.regime.sma200.toFixed(2) : 'Unavailable'}</strong></span>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {lastUpdated && (
            <span className="text-[11px] text-slate-400 font-mono">
              Updated: {lastUpdated.toLocaleTimeString()}
            </span>
          )}
          <button
            onClick={() => fetchPlan(false)}
            disabled={loading}
            className="flex items-center gap-1.5 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium border border-slate-700 transition"
            title="Refresh Trade Plan"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
          <button
            onClick={handleRunScan}
            disabled={scanning}
            className="flex items-center gap-2 px-4 py-2.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white font-semibold text-xs shadow-md transition-all"
          >
            <RefreshCw className={`w-4 h-4 ${scanning ? 'animate-spin' : ''}`} />
            {scanning ? 'Running Universe Scan...' : 'Run Scan Now'}
          </button>
        </div>
      </div>

      {scanError && <div role="alert" className="rounded-lg border border-amber-800 bg-amber-950/30 p-3 text-xs text-amber-300">{scanError}</div>}
      {/* Warnings Banner if any */}
      {plan?.data_warnings && plan.data_warnings.length > 0 && (
        <div className="bg-amber-950/40 border border-amber-800/80 rounded-xl p-4 text-xs text-amber-300 flex items-start gap-3">
          <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
          <div className="flex flex-col gap-1">
            <span className="font-bold">Data & Filter Warnings:</span>
            <ul className="list-disc pl-4 space-y-0.5">
              {plan.data_warnings.slice(0, 3).map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          </div>
        </div>
      )}

      {/* Open the selected setup in an accessible chart modal, rather than a
          panel above the table that is out of view when a row is clicked. */}
      {selectedChartSymbol && <ChartModal
        isOpen onClose={()=>{setSelectedChartSymbol(null);setSelectedSetup(null);}}
        symbol={selectedChartSymbol} market={currentMarket} setupContext={selectedSetup}/>}

      {/* Market Breadth & Sector Heatmap */}
      <MarketPulseWidget
        currentMarket={currentMarket}
        onMarketChange={onMarketChange}
        onSelectSymbol={handleOpenChart}
      />

      {/* Primary Section: Today's Ranked Trade Plan */}
      <div className="rounded-xl border border-slate-800 bg-slate-900 p-3">
        <div className="mb-2 text-[10px] font-bold uppercase tracking-wide text-slate-500">Research funnel · click a stage to filter candidates</div>
        <div className="flex flex-wrap items-center gap-2">
          {funnel.map((item: any, index: number) => <React.Fragment key={item.key}>
            {index > 0 && <span className="text-slate-600">›</span>}
            <button
              onClick={() => setOppFilter(item.key as any)}
              title={item.tooltip}
              className={`rounded-lg border px-3 py-2 text-left transition-all ${
                oppFilter === item.key ? 'border-indigo-500 bg-indigo-950/50 ring-1 ring-indigo-500/50' : 'border-slate-800 bg-slate-950/40 hover:border-slate-600'
              }`}
            >
              <span className="block text-[10px] text-slate-400 font-medium">{item.label}</span>
              <div className="flex items-baseline gap-1 mt-0.5">
                <span className="font-mono text-sm font-bold text-slate-100">{item.count ?? '—'}</span>
                {item.denominator != null && <span className="font-mono text-[10px] text-slate-500">/ {item.denominator}</span>}
              </div>
            </button>
          </React.Fragment>)}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-[10px] text-slate-400" aria-label="Signal state legend">
        <span className="font-bold uppercase tracking-wide text-slate-500">State legend</span>
        {[['WATCHLIST', 'Watching'], ['PRE_BREAKOUT_WATCHLIST', 'Pre-breakout'], ['APPROACHING', 'Approaching'], ['TRIGGERED_PROVISIONAL', 'Triggered / confirming'], ['TRIGGERED_CONFIRMED', 'Confirmed'], ['BROKE_OUT_TODAY', 'Extended / do not chase'], ['BLOCKED', 'Blocked with first failed gate'], ['INVALIDATED', 'Invalidated'], ['EXPIRED', 'Expired'], ['WAIT', 'Waiting for checks']].map(([key, label]) => <span key={key} className={`rounded border px-2 py-1 ${key === 'BLOCKED' || key === 'INVALIDATED' ? 'border-rose-900 text-rose-300' : key === 'APPROACHING' || key.includes('BREAKOUT') ? 'border-amber-800 text-amber-300' : key.includes('TRIGGERED') ? 'border-emerald-800 text-emerald-300' : 'border-slate-700 text-slate-400'}`}>{label}</span>)}
      </div>

      <section className="rounded-xl border border-slate-800 bg-slate-900 p-4">
        <div className="flex items-center justify-between"><div><h2 className="text-sm font-bold text-slate-100">Value Radar <span className="ml-1 rounded border border-amber-800 px-1.5 py-0.5 text-[9px] text-amber-300">RESEARCH IDEA</span></h2><p className="mt-1 text-[10px] text-slate-500">Cheap stocks can stay cheap. Every idea still goes through the normal pipeline and risk checks.</p></div><span className="font-mono text-xs text-slate-400">{valueLoading ? 'Checking…' : valueError ? 'Unavailable' : `${valueIdeas.length} ideas`}</span></div>
        {valueLoading ? <p role="status" className="mt-3 text-xs text-slate-400">Checking stored research ideas…</p>
          : valueError ? <div role="alert" className="mt-3 text-xs text-amber-300">Value Radar unavailable. <button onClick={() => void fetchValueRadar()} className="underline min-h-[44px] px-2">Retry research</button></div>
          : valueIdeas.length ? (
          <div className="mt-3 flex flex-wrap gap-2">
            {valueIdeas.map((idea) => (
              <div key={idea.symbol} className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 hover:border-amber-700/80 transition-all">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-bold text-slate-100">{idea.symbol}</span>
                  <span className="rounded bg-amber-950/80 border border-amber-800/60 px-1 text-[9px] text-amber-300 font-mono">VALUE_RADAR</span>
                </div>
                <div className="mt-1.5 text-[10px] space-y-0.5">
                  <span className="block text-slate-400">{idea.stabilizing} · Quality {idea.quality?.status || 'Unknown'}</span>
                  {idea.is_cyclical && <span className="block text-amber-400/90 font-medium">⚠️ Cyclical peak risk</span>}
                </div>
                <div className="mt-2 flex items-center justify-between gap-2 pt-1 border-t border-slate-800/60">
                  <a href={idea.detail_url || `https://www.screener.in/company/${idea.symbol}/`} target="_blank" rel="noreferrer" className="text-[10px] text-indigo-400 hover:text-indigo-300">
                    Screener ↗
                  </a>
                  <button
                    type="button"
                    onClick={() => handleAddValueIdea(idea.symbol)}
                    disabled={Boolean(valueRadarAdded[idea.symbol])}
                    className="rounded border border-slate-700 px-2 py-0.5 text-[10px] text-slate-300 hover:border-amber-700 disabled:text-emerald-400"
                  >
                    {valueRadarAdded[idea.symbol] ? '✓ Added' : '+ Watchlist'}
                  </button>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="mt-3 text-xs text-slate-400 bg-slate-950/40 border border-slate-800/80 rounded-lg p-3">
            <p className="font-medium text-slate-300">
              {valueRadarExplanation || 'No stored snapshots currently meet the research criteria.'}
            </p>
            {valueRadarSummary && (
              <div className="mt-2 flex flex-wrap gap-3 font-mono text-[10px] text-slate-500 border-t border-slate-800/60 pt-2">
                <span>Total Scanned: <strong className="text-slate-300">{valueRadarSummary.total_scanned}</strong></span>
                <span>With Fundamentals: <strong className="text-slate-300">{valueRadarSummary.with_fundamentals}</strong></span>
                <span>No Data: <strong className="text-slate-400">{valueRadarSummary.no_fundamentals}</strong></span>
                <span>Failed Valuation: <strong className="text-amber-400">{valueRadarSummary.excluded_valuation}</strong></span>
                <span>Failed Quality: <strong className="text-amber-400">{valueRadarSummary.excluded_quality}</strong></span>
                <span>Failed Growth: <strong className="text-rose-400">{valueRadarSummary.excluded_growth}</strong></span>
                <span>Not Stabilising: <strong className="text-slate-400">{valueRadarSummary.excluded_stabilizing}</strong></span>
              </div>
            )}
          </div>
        )}
      </section>

      <div>
        <div className="flex items-center justify-between mb-4">
          <div>
            <h2 className="text-lg font-bold text-white flex items-center gap-2">
              <Sparkles className="w-5 h-5 text-indigo-400" />
              Ranked Trade Plan {plan ? `(${actionableSignals.length} setups)` : ''}
            </h2>
            <p className="text-xs text-slate-400">
              Screened from {plan?.universe_size ?? 'unknown'} constituents ({plan?.passed_filters ?? 'unknown'} passed liquidity & data filters).
            </p>
          </div>
          <span className="text-xs text-slate-500 font-mono">
            Session: {plan?.session_date || 'Unavailable'}
          </span>
        </div>

        {loading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {[1, 2].map((i) => (
              <div key={i} className="h-64 bg-slate-900/50 border border-slate-800 rounded-xl animate-pulse"></div>
            ))}
          </div>
        ) : planError || !plan ? (
          <div role="alert" className="rounded-xl border border-amber-800/70 bg-amber-950/20 p-4 text-sm text-amber-300">{planError || 'Trade plan unavailable.'} <button onClick={() => void fetchPlan(false)} className="min-h-[44px] px-2 underline">Retry trade plan</button></div>
        ) : actionableSignals.length === 0 ? (
          <div className="bg-slate-900/60 border border-slate-800/80 rounded-xl p-8 text-center flex flex-col items-center justify-center gap-2">
            <Shield className="w-9 h-9 text-amber-500/80 mb-1" />
            <h3 className="text-base font-semibold text-slate-200">
              {plan?.regime.status === 'WEAK' ? 'Breakout Entries Paused (Market Regime WEAK)' : 'No Actionable Breakout Triggers Today'}
            </h3>
            <p className="text-xs text-slate-400 max-w-xl">
              {plan?.regime.status === 'WEAK'
                ? `Rule-Based Capital Protection Active: Nifty index is below SMA200 (${plan?.regime?.sma200 != null ? plan.regime.sma200.toFixed(2) : 'unavailable'}). All new breakout BUY orders are prudently halted. Stocks forming bases are being monitored in the Opportunity Radar below.`
                : '"Doing nothing is a valid trade." The market regime or trend template rules rejected extended or choppy stocks to protect your capital.'}
            </p>
          </div>
        ) : (
          <div className="space-y-5">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
              {actionableSignals.map((sig) => (
                <SignalCard
                  key={sig.id || sig.symbol}
                  signal={sig}
                  onOpenChart={(symbol)=>handleOpenChart(symbol,sig)}
                  onTakeTrade={(s) => setTradeModalSignal(s)}
                />
              ))}
            </div>

            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-bold text-slate-200 flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-violet-400" />
                  AI Research — Shortlisted Opportunities
                </h3>
                <span className="text-[11px] text-slate-500">Informational only · Cached assessments</span>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {Array.from(new Map(actionableSignals.map((s) => [s.symbol, s])).values())
                  .slice(0, 6)
                  .map((sig) => (
                    <AiResearchCard
                      key={`ai-${sig.symbol}`}
                      symbol={sig.symbol}
                      market={currentMarket}
                      variant="summary"
                    />
                  ))}
              </div>
            </div>
          </div>
        )}
      </div>

      {plan?.pre_breakout_watchlist && plan.pre_breakout_watchlist.length > 0 && (
        <section className="overflow-hidden rounded-xl border border-amber-800/70 bg-slate-900">
          <div className="border-b border-slate-800 p-4"><h3 className="text-sm font-bold text-amber-200">Pre-breakout watchlist ({plan.pre_breakout_watchlist.length})</h3><p className="mt-1 text-xs text-slate-400">Valid VCP base below its pivot. Trigger, stop and planned quantity are shown for review before a breakout.</p></div>
          <div className="overflow-x-auto"><table className="w-full text-left text-xs"><thead className="bg-slate-950 text-slate-400"><tr><th className="p-3">Symbol</th><th className="p-3">State</th><th className="p-3">Trigger</th><th className="p-3">Stop</th><th className="p-3">Qty</th><th className="p-3">Reason</th><th className="p-3">Chart</th></tr></thead><tbody className="divide-y divide-slate-800">{plan.pre_breakout_watchlist.map((item) => <tr key={item.id || item.symbol}><td className="p-3 font-semibold text-slate-100">{item.symbol}</td><td className="p-3 text-amber-300">PRE-BREAKOUT</td><td className="p-3 font-mono">{currentMarket === 'IN' ? '₹' : '$'}{item.trigger.toFixed(2)}</td><td className="p-3 font-mono text-rose-300">{currentMarket === 'IN' ? '₹' : '$'}{item.stop.toFixed(2)}</td><td className="p-3 font-mono">{item.qty || '—'}</td><td className="p-3 text-slate-400">{item.reasons?.[0] || 'Contraction and volume dry-up checks passed'}</td><td className="p-3"><button aria-label={`Open ${item.symbol} pre-breakout chart`} className="min-h-[44px] px-3 rounded bg-slate-800 text-indigo-200" onClick={()=>handleOpenChart(item.symbol,item)}>Chart</button></td></tr>)}</tbody></table></div>
        </section>
      )}

      {/* Opportunity & Candidate Watchlist Radar */}
      {plan?.candidate_opportunities && plan.candidate_opportunities.length > 0 && (
        <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-xl">
          <div className="p-4 border-b border-slate-800 flex items-center justify-between flex-wrap gap-3">
            <div>
              <h3 className="text-sm font-bold text-white flex items-center gap-2">
                <Layers className="w-4 h-4 text-cyan-400" />
                Candidate Opportunity Radar ({plan.candidate_opportunities.length} Stocks Tracked)
              </h3>
              <p className="text-xs text-slate-400">
                Universe & Watchlist stocks screened today with real-time opportunity states, setup patterns, and guardrail reasons.
              </p>
            </div>

            {/* Filter Tabs */}
            <div className="flex flex-wrap items-center gap-1.5 bg-slate-950 p-1 rounded-lg border border-slate-800 text-xs font-semibold">
              <button
                onClick={() => setOppFilter('ALL')}
                className={`px-2.5 py-1 rounded transition-colors ${oppFilter === 'ALL' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'}`}
              >
                All ({plan.candidate_opportunities.length})
              </button>
              <button
                onClick={() => setOppFilter('SETUPS')}
                className={`px-2.5 py-1 rounded transition-colors ${oppFilter === 'SETUPS' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'}`}
              >
                Setups ({plan.candidate_opportunities.filter((c) => c.setup !== 'MONITORING').length})
              </button>
              <button
                onClick={() => setOppFilter('APPROACHING')}
                className={`px-2.5 py-1 rounded transition-colors ${oppFilter === 'APPROACHING' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'}`}
              >
                Near Breakout ({plan.candidate_opportunities.filter((c) => c.state === 'APPROACHING').length})
              </button>
              <button
                onClick={() => setOppFilter('BLOCKED')}
                className={`px-2.5 py-1 rounded transition-colors ${oppFilter === 'BLOCKED' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'}`}
              >
                Blocked ({plan.candidate_opportunities.filter((c) => c.state === 'BLOCKED').length})
              </button>
              <button
                onClick={() => setOppFilter('HELD')}
                className={`px-2.5 py-1 rounded transition-colors ${oppFilter === 'HELD' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'}`}
              >
                Already Held ({plan.candidate_opportunities.filter((c) => c.state === 'ALREADY_HELD').length})
              </button>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950 text-slate-400 uppercase font-bold border-b border-slate-800 tracking-wider">
                <tr>
                  <th className="px-4 py-3">Symbol & Source</th>
                  <th className="px-4 py-3">Setup Pattern</th>
                  <th className="px-4 py-3">State</th>
                  <th className="px-4 py-3">RS Rank</th>
                  <th className="px-4 py-3">Trigger</th>
                  <th className="px-4 py-3">Stop</th>
                  <th className="px-4 py-3">Status Reason / Guardrail</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 font-mono">
                {plan.candidate_opportunities
                  .filter((cand) => {
                    if (oppFilter === 'TREND') return cand.decision_stages?.find((x) => x.stage_name === 'Setup Validator')?.checks?.filter((c) => c.name.includes('Trend Template')).every((c) => c.passed) || false;
                    if (oppFilter === 'FUNDAMENTALS') return cand.fundamentals?.red_count === 0 && cand.fundamentals?.unknown_count === 0;
                    if (oppFilter === 'NEWS') return cand.news_coverage?.status === 'CLEAR';
                    if (oppFilter === 'RISK') return cand.decision_stages?.find((x) => x.stage_name === 'Risk Validator')?.status === 'PASS';
                    if (oppFilter === 'PASS') return cand.decision_stages?.every((x) => x.status === 'PASS');
                    if (oppFilter === 'PRE_BREAKOUT') return cand.state === 'PRE_BREAKOUT_WATCHLIST';
                    if (oppFilter === 'SETUPS') return cand.setup !== 'MONITORING';
                    if (oppFilter === 'APPROACHING') return cand.state === 'APPROACHING';
                    if (oppFilter === 'BLOCKED') return cand.state === 'BLOCKED';
                    if (oppFilter === 'HELD') return cand.state === 'ALREADY_HELD';
                    return true;
                  })
                  .slice(0, 30)
                  .map((cand) => {
                    const isHeld = cand.state === 'ALREADY_HELD';
                    const isBlocked = cand.state === 'BLOCKED';
                    const isApproaching = cand.state === 'APPROACHING';
                    const isValidSetup = cand.state === 'VALID_SETUP';

                    return (
                      <tr key={cand.id || cand.symbol} className="hover:bg-slate-800/40 transition-colors">
                        <td className="px-4 py-3 font-bold text-white font-sans text-sm">
                          <div className="flex items-center gap-2">
                            <span>{cand.symbol}</span>
                            {cand.sources && cand.sources.map((src, i) => (
                              <span
                                key={i}
                                className={`text-[9px] px-1.5 py-0.5 rounded font-mono font-medium ${
                                  src.startsWith('WATCHLIST')
                                    ? 'bg-amber-950/80 text-amber-300 border border-amber-800/50'
                                    : 'bg-slate-800 text-slate-400'
                                }`}
                              >
                                {src.replace('WATCHLIST:', '')}
                              </span>
                            ))}
                          </div>
                          <div className="mt-1 flex flex-wrap gap-1 font-sans">
                            {[
                              ['Technical', cand.decision_stages?.find((x) => x.stage_name === 'Setup Validator')?.status || 'WAIT'],
                              ['Fundamental', cand.fundamentals?.red_count ? 'WARN' : cand.fundamentals?.unknown_count === 0 ? 'PASS' : 'UNKNOWN'],
                              ['News', cand.news_coverage?.status || 'UNKNOWN'],
                              ['Risk', cand.decision_stages?.find((x) => x.stage_name === 'Risk Validator')?.status || 'WAIT'],
                            ].map(([label, status]) => <span key={label} title={`${label}: ${status}`} className={`rounded border px-1 py-0.5 text-[8px] ${status === 'PASS' || status === 'CLEAR' ? 'border-emerald-900 text-emerald-300' : status === 'BLOCK' || status === 'BLOCKED' ? 'border-rose-900 text-rose-300' : status === 'UNKNOWN' ? 'border-dashed border-slate-700 text-slate-500' : 'border-amber-900 text-amber-300'}`}>{label}: {status}</span>)}
                          </div>
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex flex-col gap-1">
                            <span className={`px-2 py-0.5 rounded text-[11px] font-sans font-semibold inline-block w-fit ${
                              cand.setup === 'VCP'
                                ? 'bg-emerald-950/80 text-emerald-300 border border-emerald-800/60'
                                : cand.setup === 'PULLBACK'
                                ? 'bg-purple-950/80 text-purple-300 border border-purple-800/60'
                                : 'bg-slate-800 text-slate-400'
                            }`}>
                              {cand.setup === 'VCP' ? 'Setup V (VCP)' : cand.setup === 'PULLBACK' ? 'Setup P (Pullback)' : cand.setup}
                            </span>
                            {cand.setup === 'PULLBACK' && (
                              <span className="text-[9px] text-amber-400/90 font-sans" title="Strategy Lab task-9156 found no validated edge">
                                ⚠️ No validated edge
                              </span>
                            )}
                            {cand.setup === 'VCP' && (
                              <span className="text-[9px] text-amber-400/90 font-sans" title="Phase 2 verdict: INCONCLUSIVE (sample size n=7 < 150 required; net expectancy -0.64R). Discretionary pattern search only, not a statistically validated trading edge.">
                                ⚠️ Unvalidated heuristic
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-4 py-3 font-sans">
                          {cand.state === 'BROKE_OUT_TODAY' ? (
                            <span className="rounded border border-amber-800 bg-amber-950/50 px-2 py-0.5 text-[10px] font-bold text-amber-200">BROKE OUT TODAY · DO NOT CHASE</span>
                          ) : cand.state === 'PRE_BREAKOUT_WATCHLIST' ? (
                            <span className="rounded border border-amber-800 bg-amber-950/50 px-2 py-0.5 text-[10px] font-bold text-amber-200">PRE-BREAKOUT WATCHLIST</span>
                          ) : isHeld ? (
                            <span className="px-2 py-0.5 rounded bg-blue-950 text-blue-300 border border-blue-800 text-[10px] font-bold">
                              ALREADY HELD
                            </span>
                          ) : isApproaching ? (
                            <span className="px-2 py-0.5 rounded bg-amber-950 text-amber-300 border border-amber-800 text-[10px] font-bold">
                              NEAR BREAKOUT
                            </span>
                          ) : isValidSetup ? (
                            <span className="px-2 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-800 text-[10px] font-bold">
                              VALID SETUP
                            </span>
                          ) : isBlocked ? (
                            <span className="px-2 py-0.5 rounded bg-rose-950/60 text-rose-300 border border-rose-900/60 text-[10px] font-bold">
                              BLOCKED
                            </span>
                          ) : (
                            <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-400 text-[10px]">
                              NO SETUP
                            </span>
                          )}
                        </td>
                        <td className="px-4 py-3">
                          <span className={`font-bold ${
                            cand.rs_rank >= 0.70 ? 'text-emerald-400' : cand.rs_rank >= 0.50 ? 'text-amber-400' : 'text-slate-400'
                          }`}>
                            {(cand.rs_rank * 100).toFixed(0)}%
                          </span>
                        </td>
                        <td className="px-4 py-3 text-slate-200">
                          {validPlannedSetup(cand) && cand.trigger ? `${currentMarket === 'IN' ? '₹' : '$'}${cand.trigger.toFixed(2)}` : '—'}
                        </td>
                        <td className="px-4 py-3 text-rose-400">
                          {validPlannedSetup(cand) && cand.stop ? `${currentMarket === 'IN' ? '₹' : '$'}${cand.stop.toFixed(2)}` : '—'}
                        </td>
                        <td className="px-4 py-3 font-sans text-[11px] max-w-xs truncate" title={cand.blocked_reason?.note || cand.first_failing_check || cand.reasons?.[0] || 'Monitoring'}>
                          {cand.state === 'BLOCKED' && cand.blocked_reason ? <span className="text-rose-300"><strong>BLOCKED: {cand.blocked_reason.stage}</strong> / {cand.blocked_reason.check}: <span className="font-mono">{cand.blocked_reason.value}</span> vs <span className="font-mono">{cand.blocked_reason.threshold}</span></span> : <span className="text-slate-400">{cand.first_failing_check || cand.reasons?.[0] || 'Candidate monitored'}</span>}
                        </td>
                        <td className="px-4 py-3 text-right font-sans">
                          <button
                            onClick={() => handleOpenChart(cand.symbol,cand)}
                            aria-label={`Open ${cand.symbol} setup chart`} className="min-h-[44px] px-3 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded text-xs transition-colors"
                          >
                            📈 Chart
                          </button>
                        </td>
                      </tr>
                    );
                  })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Experimental / Shadow Mode Setups (Setup P) */}
      {plan?.shadow_signals && plan.shadow_signals.length > 0 && (
        <div className="pt-4 border-t border-slate-800">
          <div className="mb-3">
            <h3 className="text-sm font-bold text-slate-300 flex items-center gap-2">
              <Activity className="w-4 h-4 text-purple-400" />
              Experimental Setups (Shadow Mode: Pullback 20 EMA)
            </h3>
            <p className="text-xs text-slate-500">
              Running in shadow mode without live alerts to accumulate paper evidence before activation.
            </p>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 opacity-75">
            {plan.shadow_signals.map((sig) => (
              <SignalCard
                key={sig.id || sig.symbol}
                signal={sig}
                onOpenChart={(symbol)=>handleOpenChart(symbol,sig)}
              />
            ))}
          </div>
        </div>
      )}

      {/* Take Trade Modal */}
      {tradeModalSignal && (
        <TakeTradeModal
          signal={tradeModalSignal}
          onClose={() => setTradeModalSignal(null)}
          onSubmit={handleTakeTradeSubmit}
        />
      )}
    </div>
  );
};

