import React, { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Activity, AlertCircle, Calendar, CheckCircle2, Compass, Database, Info, LineChart, Play, RefreshCw, Search, Shuffle, Sliders, XCircle } from 'lucide-react';
import { apiClient } from '../api/client';
import { BacktestMetrics, MonteCarloData, ScenarioLabResult } from '../types';
import { VIRTUAL_CAPITAL_INR } from '../constants/virtualCapital';
import { ChartModal } from '../components/ChartModal';
import { FnoBacktestPanel } from './FnoBacktestPanel';
import { BacktestTab } from './StrategyLabPage';
import { SwingBatchComparison } from './SwingBatchComparison';

interface BacktestsPageProps {
  currentMarket: 'IN' | 'US';
}

const TRADE_PAGE_SIZE = 20;

type ResearchTool = 'BACKTEST' | 'SCENARIO_LAB' | 'DATA_COVERAGE';

export const BacktestsPage: React.FC<BacktestsPageProps> = ({ currentMarket }) => {
  const [params,setParams] = useSearchParams();
  const module = params.get('market') === 'fno' ? 'FNO' : 'SWING';
  const setModule = (value: 'SWING' | 'FNO') => setParams(old => {const next=new URLSearchParams(old); if(value==='FNO')next.set('market','fno'); else next.delete('market'); return next;});
  const tool = params.get('tool');
  const customSwing = tool === 'custom' || params.has('variant');
  const advanced: ResearchTool | null = tool === 'legacy' ? 'BACKTEST' : tool === 'scenario' ? 'SCENARIO_LAB' : tool === 'coverage' ? 'DATA_COVERAGE' : null;
  // Keep existing research tools/data accessible via explicit diagnostic links,
  // but never clutter the main India strategy backtest workspace.
  if (advanced || (currentMarket !== 'IN' && module !== 'FNO')) return <LegacyResearchTools key={advanced ?? 'US'} currentMarket={currentMarket} initialTool={advanced ?? 'BACKTEST'} />;
  return <div className="flex min-w-0 flex-col gap-4">
    <div role="tablist" aria-label="Backtest strategy type" className="grid grid-cols-2 max-w-lg gap-2 rounded-xl border border-slate-800 bg-slate-900/60 p-1.5">
      <button role="tab" aria-selected={module === 'SWING'} onClick={() => setModule('SWING')} className={`min-h-[44px] rounded-lg px-3 text-sm font-semibold ${module === 'SWING' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'}`}>Swing strategies</button>
      <button role="tab" aria-selected={module === 'FNO'} onClick={() => setModule('FNO')} className={`min-h-[44px] rounded-lg px-3 text-sm font-semibold ${module === 'FNO' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'}`}>F&amp;O backtest</button>
    </div>
    <section role="tabpanel" aria-label={module === 'SWING' ? 'Swing strategies' : 'F&O backtest'} className="min-w-0">
      {module === 'SWING' ? <div className="space-y-4 min-w-0">{customSwing?<><header className="flex flex-wrap items-center justify-between gap-2"><div><h1 className="text-xl font-semibold text-white">Individual research backtests</h1><p className="text-sm text-slate-400">Custom holding periods, latest/frozen datasets and fine-tuned drafts. Separate from the 3-year comparison.</p></div><Link to="/backtests" className="rounded-lg bg-teal-600 px-3 py-2 text-sm font-semibold text-white">3-year batch comparison</Link></header><BacktestTab defaultDataWindow="latest" /></>:<><SwingBatchComparison/><div className="flex flex-wrap gap-2 pt-2 border-t border-slate-800 text-xs"><Link className="rounded-md border border-slate-700 px-3 py-2 text-slate-300 hover:text-white" to="/backtests?tool=custom">Individual runs &amp; saved results</Link><Link className="rounded-md border border-slate-700 px-3 py-2 text-slate-300 hover:text-white" to="/backtests?tool=coverage">Data coverage</Link><Link className="rounded-md border border-slate-700 px-3 py-2 text-slate-300 hover:text-white" to="/backtests?tool=scenario">Scenario research</Link></div></>}</div> : <FnoBacktestPanel />}
    </section>
  </div>;
};

const LegacyResearchTools: React.FC<BacktestsPageProps & { initialTool: ResearchTool }> = ({ currentMarket, initialTool }) => {
  const [activeTab, setActiveTab] = useState<'SWING_LAB' | 'BACKTEST' | 'FNO' | 'SCENARIO_LAB' | 'DATA_COVERAGE'>(initialTool);

  // Backtest state
  const [running, setRunning] = useState(false);
  const [metrics, setMetrics] = useState<BacktestMetrics | null>(null);
  const [monteCarlo, setMonteCarlo] = useState<MonteCarloData | null>(null);
  const [trades, setTrades] = useState<any[]>([]);
  const [tradeCount, setTradeCount] = useState<number | null>(null);
  const [tradePage, setTradePage] = useState(0);
  const [runMarket, setRunMarket] = useState<'IN' | 'US'>(currentMarket);
  const [chartSymbol, setChartSymbol] = useState<string | null>(null);
  const [dataCoverage, setDataCoverage] = useState<any>(null);
  const [setupFilter, setSetupFilter] = useState<'ALL' | 'VCP' | 'PULLBACK'>('ALL');
  const [capital, setCapital] = useState(VIRTUAL_CAPITAL_INR);

  // Scenario Lab state
  const [labSymbol, setLabSymbol] = useState(currentMarket === 'IN' ? 'RELIANCE' : 'AAPL');
  const [labTrigger, setLabTrigger] = useState(currentMarket === 'IN' ? 2500 : 180);
  const [labStop, setLabStop] = useState(currentMarket === 'IN' ? 2380 : 172);
  const [labSimulations, setLabSimulations] = useState(10000);
  const [labSeed, setLabSeed] = useState(42);
  const [labRunning, setLabRunning] = useState(false);
  const [labResult, setLabResult] = useState<ScenarioLabResult | null>(null);

  // Data Coverage state (Spec 12.8)
  const [coverageData, setCoverageData] = useState<any>(null);
  const [coverageLoading, setCoverageLoading] = useState(false);
  const [ingestionStatus, setIngestionStatus] = useState<any>(null);
  const [ingesting, setIngesting] = useState(false);
  const [coverageFilter, setCoverageFilter] = useState<'ALL' | 'AVAILABLE' | 'PARTIAL_INTERIM' | 'PARTIAL_MINIMUM' | 'INSUFFICIENT_DATA'>('ALL');
  const [searchSymbol, setSearchSymbol] = useState('');
  const [coverageMarket, setCoverageMarket] = useState<'ALL' | 'IN' | 'US'>(currentMarket);

  const fetchCoverage = async () => {
    try {
      setCoverageLoading(true);
      const data = await apiClient.getDataCoverage(coverageMarket === 'ALL' ? undefined : coverageMarket);
      setCoverageData(data);
      const status = await apiClient.getIngestionStatus();
      setIngestionStatus(status);
    } catch (e) {
      console.error('Failed to load coverage:', e);
    } finally {
      setCoverageLoading(false);
    }
  };

  useEffect(() => {
    if (activeTab === 'DATA_COVERAGE') {
      fetchCoverage();
    }
  }, [activeTab, coverageMarket]);

  const handleTriggerIngestion = async () => {
    try {
      setIngesting(true);
      const mkt = coverageMarket === 'ALL' ? 'IN' : coverageMarket;
      const res = await apiClient.triggerHistoricalIngestion({
        market: mkt,
        target_sessions: 1250,
      });
      alert(`Historical ingestion started for ${mkt} market (Run ID: ${res.run_id}). Checkpoints will resume and persist incrementally.`);
      fetchCoverage();
    } catch (e) {
      alert('Failed to trigger ingestion: ' + e);
    } finally {
      setIngesting(false);
    }
  };

  const handleRunBacktest = async () => {
    const submittedMarket = currentMarket;
    try {
      setRunning(true);
      setMetrics(null); setMonteCarlo(null); setTrades([]); setTradeCount(null); setDataCoverage(null);
      const res = await apiClient.runBacktest({
        market: submittedMarket,
        capital,
        setup_filter: setupFilter,
      });
      setMetrics(res.metrics);
      setMonteCarlo(res.monte_carlo);
      const returnedTrades = Array.isArray(res.trades) ? res.trades : [];
      setTrades(returnedTrades);
      setTradePage(0);
      setRunMarket(submittedMarket);
      setChartSymbol(null);
      const reportedTotal = res.trades_count ?? res.metrics?.total_trades;
      setTradeCount(typeof reportedTotal === 'number' && Number.isInteger(reportedTotal) && reportedTotal >= returnedTrades.length ? reportedTotal : null);
      setDataCoverage(res.data_coverage || null);
    } catch (e) {
      alert('Backtest execution error: ' + e);
    } finally {
      setRunning(false);
    }
  };

  const handleRunScenarioLab = async () => {
    try {
      setLabRunning(true);
      const res = await apiClient.runScenarioLab({
        symbol: labSymbol.trim().toUpperCase(),
        market: currentMarket,
        trigger: Number(labTrigger),
        stop: Number(labStop),
        n_simulations: Number(labSimulations),
        seed: Number(labSeed),
      });
      setLabResult(res);
    } catch (e) {
      alert('Scenario Lab simulation error: ' + e);
    } finally {
      setLabRunning(false);
    }
  };

  const pageCount = Math.max(1, Math.ceil(trades.length / TRADE_PAGE_SIZE));
  const pageStart = tradePage * TRADE_PAGE_SIZE;
  const visibleTrades = trades.slice(pageStart, pageStart + TRADE_PAGE_SIZE);

  return (
    <div className="flex min-w-0 flex-col gap-4 sm:gap-6">
      {currentMarket === "IN" && <Link to="/backtests" className="text-sm font-medium text-indigo-300">Back to strategy backtests</Link>}
      {/* Advanced research tools, separate from normal strategy work. */}
      <div className="flex flex-wrap items-center gap-2 border-b border-slate-800 pb-3">
        {currentMarket === 'IN' && <button onClick={() => setActiveTab('SWING_LAB')} className={`flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-semibold ${activeTab === 'SWING_LAB' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white bg-slate-900'}`}><Activity className="w-4 h-4" />Swing strategies</button>}
        <button
          onClick={() => setActiveTab('BACKTEST')}
          className={`flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-semibold transition-all ${
            activeTab === 'BACKTEST' ? 'bg-indigo-600 text-white shadow-md' : 'text-slate-400 hover:text-white bg-slate-900'
          }`}
        >
          <Activity className="w-4 h-4" />
          Legacy VCP / pullback
        </button>
        {currentMarket === 'IN' && <button onClick={() => setActiveTab('FNO')} className={`flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-semibold ${activeTab === 'FNO' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white bg-slate-900'}`}><Activity className="w-4 h-4" />F&amp;O backtest</button>}
        <button
          onClick={() => setActiveTab('SCENARIO_LAB')}
          className={`flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-semibold transition-all ${
            activeTab === 'SCENARIO_LAB' ? 'bg-indigo-600 text-white shadow-md' : 'text-slate-400 hover:text-white bg-slate-900'
          }`}
        >
          <Compass className="w-4 h-4" />
          Swing scenario lab
        </button>
        <button
          onClick={() => setActiveTab('DATA_COVERAGE')}
          className={`flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-semibold transition-all ${
            activeTab === 'DATA_COVERAGE' ? 'bg-indigo-600 text-white shadow-md' : 'text-slate-400 hover:text-white bg-slate-900'
          }`}
        >
          <Database className="w-4 h-4" />
          Data coverage
        </button>
      </div>

      {activeTab === 'SWING_LAB' && currentMarket === 'IN' ? <><header><h1 className="text-lg font-semibold text-white">Swing strategy backtests</h1><p className="text-sm text-slate-400">Run the registered strategies with current fixed virtual capital; results are historical research, separate from the forward paper study.</p></header><BacktestTab defaultDataWindow="latest" /></> : activeTab === 'FNO' && currentMarket === 'IN' ? <FnoBacktestPanel /> : activeTab === 'BACKTEST' || activeTab === 'FNO' || activeTab === 'SWING_LAB' ? (
        <>
          {/* Backtest Header & Controls */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
            <div>
              <h1 className="text-xl font-bold text-white flex items-center gap-2">
                <Activity className="w-5 h-5 text-indigo-400" />
                Swing strategy backtesting
              </h1>
              <p className="text-xs text-slate-400">
                Daily historical simulation with conservative fills and full trading costs. These legacy VCP/pullback rules are distinct from the current Strategy Lab paper cohort.
              </p>
              <p className="mt-1 text-[11px] text-amber-300">Max drawdown uses daily mark-to-market equity, includes open positions and liquidates remaining positions at the test end.</p>
            </div>

            <div className="flex items-center gap-3 flex-wrap">
              <div className="flex items-center gap-2 text-xs">
                <label className="text-slate-400">Setup:</label>
                <select
                  value={setupFilter}
                  onChange={(e) => setSetupFilter(e.target.value as any)}
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white"
                >
                  <option value="ALL">All (VCP + Pullback)</option>
                  <option value="VCP">Setup V (Tight-Base VCP)</option>
                  <option value="PULLBACK">Setup P (Pullback 20 EMA)</option>
                </select>
              </div>

              <div className="flex items-center gap-2 text-xs">
                <label className="text-slate-400" htmlFor="backtest-capital">Capital:</label>
                <input
                  id="backtest-capital"
                  type="number"
                  value={capital}
                  onChange={(e) => setCapital(Number(e.target.value))}
                  className="w-24 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white font-mono"
                />
              </div>

              <button
                onClick={handleRunBacktest}
                disabled={running}
                className="flex items-center gap-2 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white font-semibold text-xs shadow-md transition-all"
              >
                <Play className={`w-3.5 h-3.5 ${running ? 'animate-spin' : ''}`} />
                {running ? 'Simulating Strategy...' : 'Run Backtest'}
              </button>
            </div>
          </div>

          {/* Mandatory Survivorship Bias Notice */}
          <div className="p-3 bg-amber-950/40 border border-amber-800/80 rounded-lg text-xs text-amber-300 flex items-center gap-2.5">
            <AlertCircle className="w-4 h-4 text-amber-400 shrink-0" />
            <span>
              <strong>Honesty Notice (Section 12.3):</strong> Free data uses today's index constituents. Results carry survivorship bias. Treat performance as hypothetical decision support, never a guarantee of future profits.
            </span>
          </div>

          {/* Results View */}
          {metrics && (
            <div className="flex flex-col gap-6">
              {dataCoverage && (
                <div className={`rounded-lg border p-3 text-xs ${dataCoverage.warning ? 'border-amber-800 bg-amber-950/40 text-amber-300' : 'border-slate-700 bg-slate-900 text-slate-300'}`}>
                  Data coverage: requested {dataCoverage.requested_start}–{dataCoverage.requested_end}; available {dataCoverage.actual_start || 'none'}–{dataCoverage.actual_end || 'none'} ({dataCoverage.sessions} sessions, {dataCoverage.symbols_with_bars} symbols). {dataCoverage.warning || ''}
                </div>
              )}
              {/* Key Metrics */}
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
                <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
                  <span className="text-xs text-slate-400 block mb-1">Simulated Trades</span>
                  <span className="text-xl font-bold font-mono text-white">{metrics.total_trades}</span>
                  <span className="text-[10px] text-slate-500 block mt-1">{metrics.winning_trades}W / {metrics.losing_trades}L</span>
                </div>
                <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
                  <span className="text-xs text-slate-400 block mb-1">Win Rate</span>
                  <span className="text-xl font-bold font-mono text-emerald-400">{metrics.win_rate}%</span>
                  <span className="text-[10px] text-slate-500 block mt-1">Winning trades %</span>
                </div>
                <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
                  <span className="text-xs text-slate-400 block mb-1">Net Profit Factor</span>
                  <span className="text-xl font-bold font-mono text-indigo-300">{metrics.profit_factor}</span>
                  <span className="text-[10px] text-slate-500 block mt-1">Net wins / net losses, after costs</span>
                </div>
                <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
                  <span className="text-xs text-slate-400 block mb-1">Expectancy / Trade</span>
                  <span className={`text-xl font-bold font-mono ${metrics.expectancy_r >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                    {metrics.expectancy_r >= 0 ? '+' : ''}{metrics.expectancy_r}R
                  </span>
                  <span className="text-[10px] text-slate-500 block mt-1">Net after all fees</span>
                </div>
                <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
                  <span className="text-xs text-slate-400 block mb-1">Max Drawdown</span>
                  <span className="text-xl font-bold font-mono text-rose-400">-{metrics.max_drawdown_pct}%</span>
            <span className="text-[10px] text-slate-500 block mt-1">Daily marked-to-market peak-to-trough</span>
                </div>
              </div>

              {/* Section 12.4 Acceptance Gates Checklist */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-xl">
                <h2 className="text-base font-bold text-white mb-2 flex items-center gap-2">
                  <CheckCircle2 className="w-5 h-5 text-emerald-400" />
                  Out-of-Sample Acceptance Gates (Section 12.4)
                </h2>
                <p className="text-xs text-slate-400 mb-4">
                  All acceptance criteria must pass before considering live trading with real capital.
                </p>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {metrics.acceptance_gates.map((gate, i) => (
                    <div
                      key={i}
                      className="flex items-center justify-between p-3 rounded-lg bg-slate-950 border border-slate-800/80 text-xs"
                    >
                      <div className="flex items-center gap-2.5">
                        {gate.passed ? (
                          <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                        ) : (
                          <XCircle className="w-4 h-4 text-rose-400" />
                        )}
                        <div>
                          <span className="font-semibold text-slate-200 block">{gate.name}</span>
                          <span className="text-[11px] text-slate-500">Target: {gate.target}</span>
                        </div>
                      </div>
                      <div className="text-right">
                        <span className={`font-mono font-bold ${gate.passed ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {gate.actual}
                        </span>
                        <span className="text-[10px] text-slate-500 block">
                          {gate.passed ? 'PASSED' : 'FAILED'}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {/* Monte Carlo Simulation Breakdown */}
              {monteCarlo && (
                <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-xl">
                  <h2 className="text-base font-bold text-white mb-1 flex items-center gap-2">
                    <Shuffle className="w-5 h-5 text-purple-400" />
                    Monte Carlo Simulation ({monteCarlo.iterations} Shuffled Sequences)
                  </h2>
                  <p className="text-xs text-slate-400 mb-4">
                    Assesses sequencing risk and distribution of maximum drawdown.
                  </p>

                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                    <div className="bg-slate-950 p-3 rounded-lg border border-slate-800 text-xs">
                      <span className="text-slate-500 block">Median Ending Equity</span>
                      <span className="text-sm font-bold text-white font-mono">₹{monteCarlo.median_ending_equity?.toLocaleString('en-IN')}</span>
                    </div>
                    <div className="bg-slate-950 p-3 rounded-lg border border-slate-800 text-xs">
                      <span className="text-slate-500 block">5th - 95th Percentile Range</span>
                      <span className="text-sm font-bold text-indigo-300 font-mono">
                        ₹{monteCarlo.pct_5th_ending_equity?.toLocaleString('en-IN')} - ₹{monteCarlo.pct_95th_ending_equity?.toLocaleString('en-IN')}
                      </span>
                    </div>
                    <div className="bg-slate-950 p-3 rounded-lg border border-slate-800 text-xs">
                      <span className="text-slate-500 block">Worst-Case Drawdown</span>
                      <span className="text-sm font-bold text-rose-400 font-mono">-{monteCarlo.worst_case_max_drawdown_pct}%</span>
                    </div>
                    <div className="bg-slate-950 p-3 rounded-lg border border-slate-800 text-xs">
                      <span className="text-slate-500 block">Risk of Ruin (&gt; 30% DD)</span>
                      <span className="text-sm font-bold text-amber-400 font-mono">{monteCarlo.risk_of_ruin_pct}%</span>
                    </div>
                  </div>
                </div>
              )}

              {/* Trade Preview */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-xl">
                <div className="p-4 border-b border-slate-800">
                  <h3 className="text-sm font-bold text-white">Simulated Trades Preview</h3>
                  <p className="mt-1 text-xs text-slate-400">
                    {tradeCount === null ? `${trades.length} trade records returned; total generated not supplied.` : `${trades.length} of ${tradeCount} generated trades returned.`}
                    {tradeCount !== null && tradeCount > trades.length && ' The legacy backtest API returns a limited preview; additional trades cannot be browsed here.'}
                  </p>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-950 text-slate-400 uppercase font-bold border-b border-slate-800 tracking-wider">
                      <tr>
                        <th className="px-4 py-3">Symbol</th>
                        <th className="px-4 py-3">Setup</th>
                        <th className="px-4 py-3">Entry</th>
                        <th className="px-4 py-3">Exit</th>
                        <th className="px-4 py-3">Hold Days</th>
                        <th className="px-4 py-3">Exit Reason</th>
                        <th className="px-4 py-3">Net P&L</th>
                        <th className="px-4 py-3">R-Multiple</th>
                        <th className="px-4 py-3">Chart</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60 font-mono">
                      {visibleTrades.map((t, idx) => (
                        <tr key={pageStart + idx} className="hover:bg-slate-800/40">
                          <td className="px-4 py-2.5 font-bold text-white font-sans">{t.symbol}</td>
                          <td className="px-4 py-2.5 font-sans text-indigo-300">{t.setup}</td>
                          <td className="px-4 py-2.5 text-slate-300">{t.entry_price?.toFixed(2)}</td>
                          <td className="px-4 py-2.5 text-slate-300">{t.exit_price?.toFixed(2)}</td>
                          <td className="px-4 py-2.5 text-slate-400 font-sans">{t.holding_days}d</td>
                          <td className="px-4 py-2.5 font-sans text-slate-300">{t.exit_reason}</td>
                          <td className={`px-4 py-2.5 font-bold ${t.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                            {t.pnl >= 0 ? '+' : ''}{t.pnl?.toFixed(2)}
                          </td>
                          <td className={`px-4 py-2.5 font-bold ${t.r_multiple >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                            {t.r_multiple >= 0 ? '+' : ''}{t.r_multiple?.toFixed(2)}R
                          </td>
                          <td className="px-4 py-2.5">
                            {typeof t.symbol === 'string' && t.symbol.trim() ? (
                              <button type="button" onClick={() => setChartSymbol(t.symbol)} aria-label={`Open symbol chart for ${t.symbol}`} title="Symbol candles only; this preview lacks a chart-audit trade ID" className="inline-flex items-center gap-1 rounded-md border border-slate-700 px-2 py-1 text-xs text-indigo-300 hover:bg-slate-800 focus-visible:outline focus-visible:outline-indigo-400">
                                <LineChart className="h-3.5 w-3.5" aria-hidden="true" /> Symbol chart
                              </button>
                            ) : <span className="text-slate-500">Unavailable</span>}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <nav aria-label="Backtest trade preview pages" className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 px-4 py-3 text-xs">
                  <span className="text-slate-400" aria-live="polite">
                    {trades.length ? `Rows ${pageStart + 1}–${Math.min(trades.length, pageStart + TRADE_PAGE_SIZE)} of ${trades.length} returned` : 'No records returned.'}
                  </span>
                  <div className="flex items-center gap-2">
                    <button type="button" disabled={tradePage === 0} onClick={() => setTradePage((p) => Math.max(0, p - 1))} className="rounded-md border border-slate-700 px-3 py-1.5 text-slate-200 disabled:opacity-40">Previous</button>
                    <span className="text-slate-400">Page {tradePage + 1} of {pageCount}</span>
                    <button type="button" disabled={tradePage >= pageCount - 1} onClick={() => setTradePage((p) => Math.min(pageCount - 1, p + 1))} className="rounded-md border border-slate-700 px-3 py-1.5 text-slate-200 disabled:opacity-40">Next</button>
                  </div>
                </nav>
              </div>
            </div>
          )}
        </>
      ) : activeTab === 'SCENARIO_LAB' ? (
        /* Scenario Lab View (Spec 12.6) */
        <div className="flex flex-col gap-6">
          {/* Lab Setup Panel */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
            <div>
              <h1 className="text-xl font-bold text-white flex items-center gap-2">
                <Compass className="w-5 h-5 text-indigo-400" />
                Swing scenario lab
              </h1>
              <p className="text-xs text-slate-400">
                Point-in-time analogue matching + block bootstrap forward simulation. Informational research tool only.
              </p>
            </div>

            <div className="flex items-center gap-3 flex-wrap text-xs">
              <div>
                <label className="text-slate-400 block mb-1">Symbol:</label>
                <input
                  type="text"
                  value={labSymbol}
                  onChange={(e) => setLabSymbol(e.target.value.toUpperCase())}
                  className="w-24 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white font-bold"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Trigger Price:</label>
                <input
                  type="number"
                  value={labTrigger}
                  onChange={(e) => setLabTrigger(Number(e.target.value))}
                  className="w-24 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white font-mono"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Stop Loss:</label>
                <input
                  type="number"
                  value={labStop}
                  onChange={(e) => setLabStop(Number(e.target.value))}
                  className="w-24 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white font-mono"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Simulations (M):</label>
                <select
                  value={labSimulations}
                  onChange={(e) => setLabSimulations(Number(e.target.value))}
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white"
                >
                  <option value={1000}>1,000 runs (Fast)</option>
                  <option value={5000}>5,000 runs</option>
                  <option value={10000}>10,000 runs (Spec 12.6 Standard)</option>
                </select>
              </div>
              <div className="self-end pt-5">
                <button
                  onClick={handleRunScenarioLab}
                  disabled={labRunning}
                  className="flex items-center gap-2 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white font-semibold shadow-md transition-all"
                >
                  <Play className={`w-3.5 h-3.5 ${labRunning ? 'animate-spin' : ''}`} />
                  {labRunning ? 'Simulating...' : 'Run Scenario Lab'}
                </button>
              </div>
            </div>
          </div>

          {labResult && (
            <div className="flex flex-col gap-6">
              {/* Distinct N Observations vs M Simulations Counter Banner */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl flex items-center justify-between">
                  <div>
                    <span className="text-xs text-slate-400 uppercase font-semibold block">Observed Analogues (Point-in-Time)</span>
                    <span className="text-2xl font-bold font-mono text-cyan-400">N = {labResult.observed.sample_size_n}</span>
                    <span className="text-[11px] text-slate-400 block mt-0.5">
                      {labResult.observed.date_range ? `Range: ${labResult.observed.date_range[0]} to ${labResult.observed.date_range[1]}` : 'Zero future leakage enforced'}
                    </span>
                  </div>
                  <span className={`px-2.5 py-1 rounded-full text-xs font-bold border ${labResult.observed.status === 'OK' ? 'bg-emerald-950 text-emerald-400 border-emerald-800' : 'bg-amber-950 text-amber-300 border-amber-800'}`}>
                    {labResult.observed.status}
                  </span>
                </div>

                <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl flex items-center justify-between">
                  <div>
                    <span className="text-xs text-slate-400 uppercase font-semibold block">Bootstrap Monte Carlo</span>
                    <span className="text-2xl font-bold font-mono text-purple-400">M = {labResult.simulated.simulation_runs_m.toLocaleString()}</span>
                    <span className="text-[11px] text-slate-400 block mt-0.5">Block bootstrap (Seed {labResult.simulated.seed_used})</span>
                  </div>
                  <span className="px-2.5 py-1 rounded-full text-xs font-bold border bg-purple-950 text-purple-300 border-purple-800">
                    M &ne; N (Distinct)
                  </span>
                </div>
              </div>

              {/* Observed Analogues Section */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-xl">
                <h2 className="text-base font-bold text-white mb-2 flex items-center gap-2">
                  <Activity className="w-5 h-5 text-cyan-400" />
                  Observed Historical Analogues (N={labResult.observed.sample_size_n})
                </h2>
                {labResult.observed.status === 'INSUFFICIENT SAMPLE' ? (
                  <div className="p-3 bg-amber-950/40 border border-amber-800/80 rounded-lg text-xs text-amber-300">
                    <strong>INSUFFICIENT SAMPLE:</strong> {labResult.observed.note || 'Fewer than 10 historical point-in-time analogues found. Outcome percentages are strictly suppressed to avoid misleading inferences.'}
                  </div>
                ) : (
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                    {['5d', '10d', '20d'].map((hKey) => {
                      const h = labResult.observed.horizons[hKey];
                      if (!h) return null;
                      return (
                        <div key={hKey} className="bg-slate-950 p-4 rounded-xl border border-slate-800 text-xs flex flex-col gap-2">
                          <div className="flex items-center justify-between border-b border-slate-800 pb-2">
                            <span className="font-bold text-white text-sm">{h.horizon_sessions} Sessions Horizon</span>
                            <span className="font-mono text-slate-400">Median: {h.median_r !== null && h.median_r !== undefined ? (h.median_r >= 0 ? '+' : '') + h.median_r + 'R' : 'N/A'}</span>
                          </div>
                          <div className="flex items-center justify-between">
                            <span className="text-slate-400">First-Passage 1R:</span>
                            <span className="font-bold text-emerald-400 font-mono">
                              {h.first_passage_1r_pct}% {h.first_passage_1r_ci ? `[${h.first_passage_1r_ci[0]}%-${h.first_passage_1r_ci[1]}%]` : ''}
                            </span>
                          </div>
                          <div className="flex items-center justify-between">
                            <span className="text-slate-400">First-Passage 2R:</span>
                            <span className="font-bold text-cyan-400 font-mono">{h.first_passage_2r_pct}%</span>
                          </div>
                          <div className="flex items-center justify-between">
                            <span className="text-slate-400">Stop Hit First:</span>
                            <span className="font-bold text-rose-400 font-mono">
                              {h.stop_first_pct}% {h.stop_first_ci ? `[${h.stop_first_ci[0]}%-${h.stop_first_ci[1]}%]` : ''}
                            </span>
                          </div>
                          <div className="flex items-center justify-between">
                            <span className="text-slate-400">Neither (Holding):</span>
                            <span className="font-mono text-slate-300">{h.neither_pct}%</span>
                          </div>
                          <div className="flex items-center justify-between pt-1 border-t border-slate-800/60 text-[11px] text-slate-500">
                            <span>MAE: {h.median_mae_r}R</span>
                            <span>MFE: +{h.median_mfe_r}R</span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Simulated Bootstrap Section */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-xl">
                <h2 className="text-base font-bold text-white mb-2 flex items-center gap-2">
                  <Shuffle className="w-5 h-5 text-purple-400" />
                  Simulated Forward Block Bootstrap (M={labResult.simulated.simulation_runs_m.toLocaleString()} runs)
                </h2>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                  {['5d', '10d', '20d'].map((hKey) => {
                    const h = labResult.simulated.horizons[hKey];
                    if (!h) return null;
                    return (
                      <div key={hKey} className="bg-slate-950 p-4 rounded-xl border border-slate-800 text-xs flex flex-col gap-2">
                        <div className="flex items-center justify-between border-b border-slate-800 pb-2">
                          <span className="font-bold text-white text-sm">{h.horizon_sessions} Sessions Horizon</span>
                          <span className="font-mono text-slate-400">Median: {h.median_r !== null && h.median_r !== undefined ? (h.median_r >= 0 ? '+' : '') + h.median_r + 'R' : 'N/A'}</span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">First-Passage 1R:</span>
                          <span className="font-bold text-emerald-400 font-mono">{h.first_passage_1r_pct}%</span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">First-Passage 2R:</span>
                          <span className="font-bold text-cyan-400 font-mono">{h.first_passage_2r_pct}%</span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Stop Hit First:</span>
                          <span className="font-bold text-rose-400 font-mono">{h.stop_first_pct}%</span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Neither (Holding):</span>
                          <span className="font-mono text-slate-300">{h.neither_pct}%</span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Sensitivity Analysis Table */}
              {labResult.sensitivity_table && labResult.sensitivity_table.length > 0 && (
                <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-xl">
                  <div className="p-4 border-b border-slate-800 flex items-center gap-2">
                    <Sliders className="w-4 h-4 text-indigo-400" />
                    <h3 className="text-sm font-bold text-white">Sensitivity Analysis (Stop & Volatility Variations, 10d Horizon)</h3>
                  </div>
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-950 text-slate-400 uppercase font-bold border-b border-slate-800">
                      <tr>
                        <th className="px-4 py-3">Scenario</th>
                        <th className="px-4 py-3">Effective Stop</th>
                        <th className="px-4 py-3">Stop Hit First %</th>
                        <th className="px-4 py-3">Target 1R %</th>
                        <th className="px-4 py-3">Median Realized R</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60 font-mono">
                      {labResult.sensitivity_table.map((row, idx) => (
                        <tr key={idx} className="hover:bg-slate-800/40">
                          <td className="px-4 py-2.5 font-bold text-slate-200 font-sans">{row.scenario}</td>
                          <td className="px-4 py-2.5 text-slate-300">{row.stop_price}</td>
                          <td className="px-4 py-2.5 text-rose-400 font-bold">{row.stop_first_pct}%</td>
                          <td className="px-4 py-2.5 text-emerald-400 font-bold">{row.target_1r_pct}%</td>
                          <td className="px-4 py-2.5 text-slate-200">{row.median_r >= 0 ? '+' : ''}{row.median_r}R</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {/* Strict Limitations Box (Spec 12.6 Invariant d) */}
              <div className="p-4 bg-slate-950 border border-slate-800 rounded-xl text-xs text-slate-400 flex items-start gap-3">
                <Info className="w-5 h-5 text-indigo-400 shrink-0 mt-0.5" />
                <div>
                  <strong className="text-white block mb-1">Methodology & Limitations Notice (Spec 12.6):</strong>
                  {labResult.limitations_disclaimer}
                </div>
              </div>
            </div>
          )}
        </div>
      ) : (
        /* Historical Data Coverage & Research Readiness Tab (Spec 12.8) */
        <div className="flex flex-col gap-6">
          {/* Header & Controls Panel */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
            <div>
              <h1 className="text-xl font-bold text-white flex items-center gap-2">
                <Database className="w-5 h-5 text-indigo-400" />
                Historical Market Data & Research Readiness (Spec 12.8)
              </h1>
              <p className="text-xs text-slate-400 mt-0.5">
                Target: 1,250 actual trading sessions (~5 years) per symbol. Interim minimum: 750 sessions. Strict 300-session gate for backtests.
              </p>
              <div className="flex items-center gap-3 mt-2 text-[11px] text-slate-400">
                <span className="flex items-center gap-1.5 text-emerald-400 font-medium">
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  Split-Adjusted OHLC (Geometry Preserved)
                </span>
                <span className="text-slate-600">•</span>
                <span className="flex items-center gap-1.5 text-blue-400 font-medium">
                  <Calendar className="w-3.5 h-3.5" />
                  NSE & US Exchange Holiday Calendars Active
                </span>
              </div>
            </div>

            <div className="flex items-center gap-3 flex-wrap">
              {/* Market Filter */}
              <div className="flex items-center bg-slate-950 border border-slate-800 rounded-lg p-1 text-xs">
                <button
                  onClick={() => setCoverageMarket('ALL')}
                  className={`px-3 py-1 rounded-md font-semibold transition-all ${coverageMarket === 'ALL' ? 'bg-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'}`}
                >
                  All Markets
                </button>
                <button
                  onClick={() => setCoverageMarket('IN')}
                  className={`px-3 py-1 rounded-md font-semibold transition-all ${coverageMarket === 'IN' ? 'bg-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'}`}
                >
                  India (NSE)
                </button>
                <button
                  onClick={() => setCoverageMarket('US')}
                  className={`px-3 py-1 rounded-md font-semibold transition-all ${coverageMarket === 'US' ? 'bg-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'}`}
                >
                  United States
                </button>
              </div>

              <button
                onClick={fetchCoverage}
                disabled={coverageLoading}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-white text-xs font-semibold border border-slate-700 transition-all"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${coverageLoading ? 'animate-spin' : ''}`} />
                Refresh
              </button>

              <button
                onClick={handleTriggerIngestion}
                disabled={ingesting || (ingestionStatus && ingestionStatus.status === 'RUNNING')}
                className="flex items-center gap-2 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white font-semibold text-xs shadow-md transition-all"
              >
                <Play className={`w-3.5 h-3.5 ${ingesting ? 'animate-spin' : ''}`} />
                {ingesting ? 'Triggering Run...' : 'Trigger 5-Yr Ingestion (1,250 Bars)'}
              </button>
            </div>
          </div>

          {/* Active Ingestion Progress Banner */}
          {ingestionStatus && ingestionStatus.status === 'RUNNING' && (
            <div className="bg-indigo-950/40 border border-indigo-800/80 rounded-xl p-4 flex flex-col gap-2">
              <div className="flex items-center justify-between text-xs">
                <div className="flex items-center gap-2">
                  <div className="w-2.5 h-2.5 rounded-full bg-emerald-400 animate-pulse" />
                  <span className="font-bold text-white">Active Ingestion Run: {ingestionStatus.run_id}</span>
                  <span className="text-slate-400">({ingestionStatus.market} market, target {ingestionStatus.target_sessions} bars)</span>
                </div>
                <span className="font-mono text-indigo-300 font-bold">{ingestionStatus.progress_pct}%</span>
              </div>
              <div className="w-full bg-slate-900 h-2 rounded-full overflow-hidden border border-slate-800">
                <div
                  className="bg-indigo-500 h-full transition-all duration-300"
                  style={{ width: `${Math.min(100, Math.max(0, ingestionStatus.progress_pct))}%` }}
                />
              </div>
              <div className="flex items-center justify-between text-[11px] text-slate-400">
                <span>Completed: {ingestionStatus.completed} / {ingestionStatus.total_symbols} symbols</span>
                <span>Failed: {ingestionStatus.failed} | In Progress: {ingestionStatus.in_progress}</span>
              </div>
            </div>
          )}

          {/* Metric Summary Cards */}
          {coverageData && (
            <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
              {/* Card 1: Total Symbols & Bars */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex flex-col gap-1">
                <span className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Universe Stored Bars</span>
                <div className="flex items-baseline gap-2">
                  <span className="text-2xl font-bold font-mono text-white">
                    {coverageData.summary.total_bars.toLocaleString()}
                  </span>
                  <span className="text-xs text-slate-500 font-mono">bars</span>
                </div>
                <span className="text-[11px] text-slate-400">Across {coverageData.summary.total_symbols} eligible symbols</span>
              </div>

              {/* Card 2: 1250 Sessions Gate (5 Years) */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex flex-col gap-1">
                <div className="flex items-center justify-between">
                  <span className="text-xs text-slate-400 uppercase tracking-wider font-semibold">≥ 1,250 Sessions</span>
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-950 text-emerald-400 border border-emerald-800/80 font-bold">5-YR TARGET</span>
                </div>
                <div className="flex items-baseline gap-2">
                  <span className="text-2xl font-bold font-mono text-emerald-400">
                    {coverageData.summary.meets_1250_sessions}
                  </span>
                  <span className="text-xs text-slate-400 font-mono">
                    ({coverageData.summary.meets_1250_pct}%)
                  </span>
                </div>
                <span className="text-[11px] text-slate-400">Full 5-year statistical sample</span>
              </div>

              {/* Card 3: 750 Sessions Gate (3 Years) */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex flex-col gap-1">
                <div className="flex items-center justify-between">
                  <span className="text-xs text-slate-400 uppercase tracking-wider font-semibold">≥ 750 Sessions</span>
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-blue-950 text-blue-400 border border-blue-800/80 font-bold">INTERIM MIN</span>
                </div>
                <div className="flex items-baseline gap-2">
                  <span className="text-2xl font-bold font-mono text-blue-400">
                    {coverageData.summary.meets_750_sessions}
                  </span>
                  <span className="text-xs text-slate-400 font-mono">
                    ({coverageData.summary.meets_750_pct}%)
                  </span>
                </div>
                <span className="text-[11px] text-slate-400">Sufficient for 3-yr walk-forward</span>
              </div>

              {/* Card 4: 300 Sessions Gate (1.2 Years) */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex flex-col gap-1">
                <div className="flex items-center justify-between">
                  <span className="text-xs text-slate-400 uppercase tracking-wider font-semibold">≥ 300 Sessions</span>
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-950 text-amber-400 border border-amber-800/80 font-bold">RESEARCH GATE</span>
                </div>
                <div className="flex items-baseline gap-2">
                  <span className="text-2xl font-bold font-mono text-amber-400">
                    {coverageData.summary.meets_300_sessions}
                  </span>
                  <span className="text-xs text-slate-400 font-mono">
                    ({coverageData.summary.meets_300_pct}%)
                  </span>
                </div>
                <span className="text-[11px] text-slate-400">Strict minimum backtest eligibility</span>
              </div>
            </div>
          )}

          {/* Limitations and Data Provenance Notice Box */}
          {coverageData && coverageData.limitations && (
            <div className="p-4 bg-slate-950 border border-slate-800 rounded-xl text-xs flex flex-col gap-2">
              <div className="flex items-center gap-2 text-amber-400 font-bold">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>Data Integrity, Survivorship & Provider Disclaimers</span>
              </div>
              <ul className="list-disc list-inside text-slate-400 space-y-1 pl-1">
                {coverageData.limitations.map((lim: string, idx: number) => (
                  <li key={idx}>{lim}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Symbol Coverage Table with Search and Filters */}
          {coverageData && (
            <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col gap-4">
              <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3">
                <div className="flex items-center gap-2 text-xs">
                  <span className="text-slate-400">Filter Readiness:</span>
                  {(['ALL', 'AVAILABLE', 'PARTIAL_INTERIM', 'PARTIAL_MINIMUM', 'INSUFFICIENT_DATA'] as const).map((status) => (
                    <button
                      key={status}
                      onClick={() => setCoverageFilter(status)}
                      className={`px-2.5 py-1 rounded-md text-[11px] font-bold uppercase transition-all ${
                        coverageFilter === status
                          ? 'bg-slate-700 text-white shadow'
                          : 'bg-slate-950 text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      {status.replace('_', ' ')}
                    </button>
                  ))}
                </div>

                <div className="relative w-full sm:w-64">
                  <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
                  <input
                    type="text"
                    placeholder="Search symbol..."
                    value={searchSymbol}
                    onChange={(e) => setSearchSymbol(e.target.value)}
                    className="w-full bg-slate-950 border border-slate-800 rounded-lg pl-8 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500"
                  />
                </div>
              </div>

              {/* Table */}
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-950 text-slate-400 uppercase font-bold border-b border-slate-800">
                    <tr>
                      <th className="px-4 py-3">Symbol</th>
                      <th className="px-4 py-3">Market</th>
                      <th className="px-4 py-3">Daily Bars</th>
                      <th className="px-4 py-3">Date Range</th>
                      <th className="px-4 py-3">Missing Sessions</th>
                      <th className="px-4 py-3">Provider Feed</th>
                      <th className="px-4 py-3">Split Adj</th>
                      <th className="px-4 py-3">Research Readiness</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60 font-mono">
                    {coverageData.symbols
                      .filter((s: any) => coverageFilter === 'ALL' || s.readiness === coverageFilter)
                      .filter((s: any) => !searchSymbol || s.symbol.toLowerCase().includes(searchSymbol.toLowerCase()))
                      .map((s: any, idx: number) => {
                        const sessionsColor =
                          s.sessions >= 1250
                            ? 'text-emerald-400'
                            : s.sessions >= 750
                            ? 'text-blue-400'
                            : s.sessions >= 300
                            ? 'text-amber-400'
                            : 'text-rose-400';

                        const badgeColor =
                          s.readiness === 'AVAILABLE'
                            ? 'bg-emerald-950/80 text-emerald-400 border-emerald-800/80'
                            : s.readiness === 'PARTIAL_INTERIM'
                            ? 'bg-blue-950/80 text-blue-400 border-blue-800/80'
                            : s.readiness === 'PARTIAL_MINIMUM'
                            ? 'bg-amber-950/80 text-amber-400 border-amber-800/80'
                            : 'bg-rose-950/80 text-rose-400 border-rose-800/80';

                        return (
                          <tr key={idx} className="hover:bg-slate-800/40 transition-colors">
                            <td className="px-4 py-2.5 font-bold text-white font-sans">{s.symbol}</td>
                            <td className="px-4 py-2.5 text-slate-300 font-sans">{s.market}</td>
                            <td className={`px-4 py-2.5 font-bold ${sessionsColor}`}>
                              {s.sessions}
                            </td>
                            <td className="px-4 py-2.5 text-slate-400 text-[11px]">
                              {s.earliest_date && s.latest_date ? `${s.earliest_date} → ${s.latest_date}` : '—'}
                            </td>
                            <td className="px-4 py-2.5 text-slate-300">
                              {s.missing_sessions > 0 ? (
                                <span className="text-amber-400 font-bold">{s.missing_sessions} missing</span>
                              ) : (
                                <span className="text-emerald-400">0</span>
                              )}
                            </td>
                            <td className="px-4 py-2.5 text-slate-300 capitalize">{s.provider}</td>
                            <td className="px-4 py-2.5">
                              {s.split_adjusted ? (
                                <span className="text-emerald-400 font-sans font-bold">YES</span>
                              ) : (
                                <span className="text-slate-500 font-sans">RAW</span>
                              )}
                            </td>
                            <td className="px-4 py-2.5">
                              <span className={`inline-block px-2 py-0.5 rounded text-[10px] font-bold border font-sans uppercase ${badgeColor}`}>
                                {s.readiness.replace('_', ' ')}
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
      {chartSymbol && <ChartModal isOpen onClose={() => setChartSymbol(null)} symbol={chartSymbol} market={runMarket} />}
    </div>
  );
};
