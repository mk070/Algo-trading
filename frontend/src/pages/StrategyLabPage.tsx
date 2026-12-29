import React, { useCallback, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { VIRTUAL_CAPITAL_INR, formatVirtualCapital } from '../constants/virtualCapital';
import {
  Activity, AlertTriangle, ArrowUpDown, BarChart3, CheckCircle2, ChevronDown, ChevronRight,
  CircleDot, FlaskConical, LayoutList, Loader2, Play, RefreshCw, Send, Trophy, XCircle,
} from 'lucide-react';
import { fetchJson, API_BASE } from '../api/client';
import { HintPopover } from '../components/HintPopover';
import { TradeCardList } from '../components/TradeCardList';
import { ChartModal, type TradeChartContext } from '../components/ChartModal';
import { FnoStrategyLab } from './FnoStrategyLab';
import { SwingVariantResults, type SwingParameterSpec } from '../components/SwingFineTune';
import { SwingStrategyCatalog } from './SwingStrategyCatalog';

// ─── Types ───────────────────────────────────────────────────────────────────

interface LabStrategy {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  parameters: Record<string, any>;
  parameter_specs?: SwingParameterSpec[];
  config_hash: string;
  min_history_bars: number;
}

type DataWindow = "frozen" | "latest";

interface LabRun {
  data_window?: DataWindow | "variant";
  risk_pct?: number | null;
  max_positions?: number | null;
  id: string;
  strategy_id: string;
  holding_days: number;
  capital?: number | null;
  status: 'PENDING' | 'RUNNING' | 'DONE' | 'FAILED' | 'INTERRUPTED';
  progress_pct: number;
  submitted_at: string | null;
  completed_at: string | null;
  error_message: string | null;
}

interface LabResult {
  parameter_snapshot?: Record<string, unknown> | null;
  sample_diagnostics?: Record<string,number> | null;
  data_fingerprint?: string | null;
  data_window?: DataWindow | "variant";
  risk_pct?: number | null;
  max_positions?: number | null;
  id: number;
  run_id: string;
  strategy_id: string;
  holding_days: number;
  capital?: number | null;

  total_trades: number;
  win_rate: number | null;
  expectancy_r: number | null;
  median_net_expectancy: number | null;
  profit_factor: number | null;
  cagr_pct: number | null;
  max_drawdown_pct: number | null;
  sharpe_ratio: number | null;
  total_pnl: number | null;
  total_costs?: number | null;
  data_start_date?: string | null;
  data_end_date?: string | null;
  universe_symbols?: number | null;
  sample_ok: boolean;
  sample_min_trades?: number;
  sample_shortfall?: number;
  sample_label: string | null;
  rank?: number | null;
  auto_selected?: boolean;
  ranking_note?: string;
  created_at: string | null;
}

interface RankedResult extends LabResult {
  rank: number | null;
  auto_selected: boolean;
  ranking_note: string;
}

interface StudySummary {
  id: string;
  name: string;
  status: string;
  start_date: string;
  capital: number;
  is_test?: boolean;
  kill_switch_triggered: boolean;
  strategies: Array<{ strategy_id: string; holding_days: number }>;
}

interface DailyRow {
  strategy_id: string;
  date: string;
  total_equity: number;
  drawdown_pct: number;
  cumulative_return_pct: number;
  open_positions: number;
  trades_today: number;
}

interface StudyDetail extends StudySummary {
  daily: DailyRow[];
  holdings: any[];
  recent_trades: any[];
  promotion_checklists: Record<string, any>;
  disclaimer: string;
  last_evaluated_at?: string | null;
  data_through_date?: string | null;
  staleness?: {
    last_data_date?: string | null;
    missed_sessions: number;
    is_stale: boolean;
    status?: string | null;
    stale_symbols?: string[];
  };
}

// ─── Constants ───────────────────────────────────────────────────────────────

const HOLDING_OPTIONS = [4, 7, 10, 15];
const DEFAULT_CAPITAL = VIRTUAL_CAPITAL_INR;
const DEFAULT_RISK = 0.5;
const DEFAULT_MAX_POS = 5;

// ─── Helpers ─────────────────────────────────────────────────────────────────

const fmtPct = (v: number | null | undefined) =>
  v == null ? '—' : `${v > 0 ? '+' : ''}${v.toFixed(2)}%`;
const fmtR = (v: number | null | undefined) =>
  v == null ? '—' : `${v > 0 ? '+' : ''}${v.toFixed(3)}R`;
const fmtN = (v: number | null | undefined) =>
  v == null ? '—' : v.toLocaleString('en-IN', { maximumFractionDigits: 0 });
const fmtINR = (v: number | null | undefined) =>
  v == null ? '—' : `₹${v.toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;

function statusColor(s: string) {
  if (s === 'DONE') return 'text-emerald-400';
  if (s === 'RUNNING') return 'text-amber-400';
  if (s === 'FAILED' || s === 'INTERRUPTED') return 'text-red-400';
  return 'text-slate-400';
}

function sampleBadge(ok: boolean, total: number, required = 100) {
  const shortfall = Math.max(0, required - total);
  return <div className="space-y-1 max-w-52">
    <span className={`inline-block rounded px-1.5 py-0.5 text-xs ${ok ? 'bg-emerald-900/50 text-emerald-300' : 'bg-orange-900/50 text-orange-300'}`}>{total} / {required} trades · {ok ? 'Sample sufficient' : 'Insufficient sample'}</span>
    {!ok && <p className="text-xs text-slate-400">{shortfall > 0 ? `${shortfall} more samples needed` : 'Sample gate not met'}; not a run error.</p>}
    {ok && <p className="text-xs text-slate-400">Sample size only, not proof of profitability.</p>}
  </div>;
}

// ─── Disclaimer Banner ───────────────────────────────────────────────────────

const DisclaimerBanner: React.FC = () => (
  <div className="flex items-start gap-2 px-4 py-3 rounded-lg bg-amber-950/40 border border-amber-800/40 text-amber-300 text-xs">
    <AlertTriangle className="w-4 h-4 mt-0.5 flex-shrink-0" />
    <span>
      <strong>Survivorship Bias Warning:</strong> Backtest on current Nifty stocks may contain survivorship bias —
      delisted or failed companies are excluded from historical data. The historical sample gate is not an out-of-sample validation. Rankings screen ideas only;
      forward paper results provide prospective evidence.
    </span>
  </div>
);

// ─── Tab: Backtest ────────────────────────────────────────────────────────────

export const BacktestTab: React.FC<{ defaultDataWindow?: DataWindow }> = ({ defaultDataWindow = "frozen" }) => {
  const [dataWindow, setDataWindow] = useState<DataWindow>(defaultDataWindow);
  const [strategies, setStrategies] = useState<LabStrategy[]>([]);
  const [runs, setRuns] = useState<LabRun[]>([]);
  const [results, setResults] = useState<LabResult[]>([]);
  const [loading, setLoading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedHolding, setSelectedHolding] = useState<number[]>([7]);
  const capital = DEFAULT_CAPITAL;
  const [riskPct, setRiskPct] = useState(DEFAULT_RISK);
  const [maxPos, setMaxPos] = useState(DEFAULT_MAX_POS);
  const [runningAll, setRunningAll] = useState(false);
  const [runningId, setRunningId] = useState<string | null>(null);

  const [searchParams] = useSearchParams();
  const selectedVariantId = searchParams.get('variant');
  const [variantIssue, setVariantIssue] = useState<string | null>(null);
  const isActive = (r: LabRun) => r.status === 'PENDING' || r.status === 'RUNNING';

  // Status is the only recurring request. Registry metadata and summary metrics
  // are fetched on mount, explicit sync, or the transition to a finished batch.
  // The selected draft can be older than the ordinary latest-100 run list.
  const readRuns = useCallback(async () => {
    const recent = await fetchJson<LabRun[]>(`${API_BASE}/lab/runs?limit=100`);
    const owned = recent.filter(r => r.capital === DEFAULT_CAPITAL);
    setVariantIssue(null);
    if (selectedVariantId && !owned.some(r => r.id === selectedVariantId && r.data_window === 'variant')) {
      try {
        const exact = await fetchJson<LabRun>(`${API_BASE}/lab/runs/${encodeURIComponent(selectedVariantId)}`);
        if (exact.id !== selectedVariantId || exact.data_window !== 'variant' || exact.capital !== DEFAULT_CAPITAL) {
          setVariantIssue('Selected research draft was not found.');
        } else {
          return [exact, ...owned.filter(r => r.id !== exact.id)];
        }
      } catch (e: any) {
        setVariantIssue(e.message === 'Run not found' ? 'Selected research draft was not found.' : `Selected research draft is unavailable: ${e.message || 'Unable to load run'}`);
      }
    }
    return owned;
  }, [selectedVariantId]);

  const refreshData = useCallback(async (runsData: LabRun[]) => {
    const [strats, resData] = await Promise.all([
      fetchJson<LabStrategy[]>(`${API_BASE}/lab/strategies`),
      fetchJson<LabResult[]>(`${API_BASE}/lab/results`),
    ]);
    let owned = resData.filter(r => r.capital === DEFAULT_CAPITAL);
    const selected = runsData.find(r => r.id === selectedVariantId && r.data_window === 'variant');
    if (selected?.status === 'DONE') {
      // An exact query remains bounded even when the selected draft is no
      // longer included in a future paginated general-results endpoint.
      try {
        const exact = await fetchJson<LabResult[]>(`${API_BASE}/lab/results?run_id=${encodeURIComponent(selected.id)}`);
        const match = exact.find(r => r.run_id === selected.id && r.data_window === 'variant' && r.capital === DEFAULT_CAPITAL);
        if (match) owned = [match, ...owned.filter(r => r.run_id !== match.run_id)];
        else if (!owned.some(r => r.run_id === selected.id)) setVariantIssue('This completed draft has no saved result.');
      } catch (e: any) {
        if (!owned.some(r => r.run_id === selected.id)) setVariantIssue(`Draft results unavailable: ${e.message || 'Unable to load result'}`);
      }
    }
    setStrategies(strats);
    setResults(owned);
  }, [selectedVariantId]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const runsData = await readRuns();
      await refreshData(runsData);
      setRuns(runsData);
    } catch (e: any) {
      setError(e.message || 'Failed to load');
    } finally {
      setLoading(false);
    }
  }, [readRuns, refreshData]);

  useEffect(() => { void load(); }, [load]);

  const hasActiveRuns = runs.some(isActive);
  useEffect(() => {
    if (!hasActiveRuns) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const runsData = await readRuns();
        if (!active) return;
        const pending = runsData.some(isActive);
        // Complete the data refresh before publishing the terminal status;
        // this avoids a transient DONE badge with outdated saved metrics.
        if (!pending) await refreshData(runsData);
        if (active) {
          setRuns(runsData);
          setError(null);
          if (pending) timer = setTimeout(tick, 3000);
        }
      } catch (e: any) {
        if (active) {
          setError(`Backtest status could not be refreshed: ${e.message || 'Retrying'}`);
          timer = setTimeout(tick, 3000);
        }
      }
    };
    timer = setTimeout(tick, 3000);
    return () => { active = false; clearTimeout(timer); };
  }, [hasActiveRuns, readRuns, refreshData]);

  const afterSubmit = async () => {
    const runsData = await readRuns();
    if (!runsData.some(isActive)) await refreshData(runsData);
    setRuns(runsData);
  };

  const validSettings = Number.isFinite(riskPct) && riskPct >= 0.1 && riskPct <= 5 && Number.isInteger(maxPos) && maxPos >= 1 && maxPos <= 20;

  const syncRegistry = async () => {
    setSyncing(true);
    try {
      await fetchJson(`${API_BASE}/lab/strategies/sync`, { method: 'POST' });
      await load();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setSyncing(false);
    }
  };

  const runStrategy = async (strategyId: string, hd: number) => {
    if (runningId || runningAll) return;
    setRunningId(`${strategyId}-${hd}`);
    try {
      await fetchJson(`${API_BASE}/lab/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ strategy_id: strategyId, holding_days: hd, capital, risk_pct: riskPct, max_positions: maxPos, data_window: dataWindow }),
      });
      await afterSubmit();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setRunningId(null);
    }
  };

  const runAll = async () => {
    if (runningAll || runningId || hasActiveRuns) return;
    setRunningAll(true);
    try {
      await fetchJson(`${API_BASE}/lab/run-all`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ holding_days: selectedHolding, capital, risk_pct: riskPct, max_positions: maxPos, data_window: dataWindow }),
      });
      await afterSubmit();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setRunningAll(false);
    }
  };

  // Map result by strategy+holding
  const resultMap: Record<string, LabResult> = {};
  for (const r of results) {
    if ((r.data_window ?? "frozen") !== dataWindow) continue;
    const key = `${r.strategy_id}-${r.holding_days}`;
    const current = resultMap[key];
    const newer = !current || String(r.created_at || '') > String(current.created_at || '') || (r.created_at === current.created_at && r.id > current.id);
    if (newer) resultMap[key] = r;
  }
  const runMap: Record<string, LabRun> = {};
  for (const r of runs) {
    if ((r.data_window ?? "frozen") !== dataWindow) continue;
    const key = `${r.strategy_id}-${r.holding_days}`;
    const existing = runMap[key];
    if (!existing || new Date(r.submitted_at || '') > new Date(existing.submitted_at || '')) {
      runMap[key] = r;
    }
  }

  return (
    <div className="space-y-5">
      <SwingVariantResults runs={runs} results={results} strategies={strategies} issue={variantIssue} loading={loading} />
      <DisclaimerBanner />

      <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 space-y-2">
        <label className="text-xs text-slate-400">Research dataset <select aria-label="Research dataset" value={dataWindow} onChange={e => setDataWindow(e.target.value as DataWindow)} className="ml-2 max-w-full rounded border border-slate-700 bg-slate-950 p-2 text-white"><option value="latest">Latest verified NSE history</option><option value="frozen">Frozen research snapshot</option></select></label>
        <p className="text-xs text-slate-400">{dataWindow === "latest" ? "Current completed-session history (~400 sessions); only fresh, screened symbols. Results are separate from frozen rankings and paper study selection." : "Reproducible historical snapshot. Results may not cover the latest market session."}</p>
      </div>
      {/* Config row */}
      <div className="flex flex-wrap items-end gap-4 p-4 rounded-lg bg-slate-900/60 border border-slate-800">
        <div>
          <label className="block text-xs text-slate-400 mb-1">Holding Days</label>
          <div className="flex gap-2">
            {HOLDING_OPTIONS.map(hd => (
              <button
                key={hd}
                onClick={() => setSelectedHolding(prev => prev.includes(hd) ? prev.filter(x => x !== hd) : [...prev, hd])}
                className={`px-3 py-1.5 rounded text-sm font-medium transition-colors ${selectedHolding.includes(hd) ? 'bg-emerald-700 text-white' : 'bg-slate-800 text-slate-300 hover:bg-slate-700'}`}
              >{hd}d</button>
            ))}
          </div>
        </div>
        <div>
          <label className="block text-xs text-slate-400 mb-1">Fixed virtual capital per strategy (₹)</label>
          <input
            type="number"
            value={capital}
            readOnly
            aria-label="Fixed virtual capital per strategy"
            className="w-28 px-2 py-1.5 rounded bg-slate-800 border border-slate-700 text-white text-sm"
          />
        </div>
        <div>
          <label className="block text-xs text-slate-400 mb-1">Risk %</label>
          <input
            type="number"
            step="0.1"
            value={riskPct}
            onChange={e => setRiskPct(Number(e.target.value))}
            className="w-20 px-2 py-1.5 rounded bg-slate-800 border border-slate-700 text-white text-sm"
          />
        </div>
        <div>
          <label className="block text-xs text-slate-400 mb-1">Max Pos</label>
          <input
            type="number"
            value={maxPos}
            onChange={e => setMaxPos(Number(e.target.value))}
            className="w-16 px-2 py-1.5 rounded bg-slate-800 border border-slate-700 text-white text-sm"
          />
        </div>
        <div className="flex flex-wrap gap-2 w-full sm:w-auto sm:ml-auto">
          <button onClick={syncRegistry} disabled={syncing} className="flex items-center gap-1.5 px-3 py-1.5 rounded bg-slate-700 hover:bg-slate-600 text-white text-sm">
            <RefreshCw className={`w-3.5 h-3.5 ${syncing ? 'animate-spin' : ''}`} /> Sync Registry
          </button>
          <button onClick={runAll} disabled={loading || runningAll || !!runningId || hasActiveRuns || !validSettings || selectedHolding.length === 0 || !strategies.some(s => s.enabled)} className="flex items-center gap-1.5 px-4 py-1.5 rounded bg-emerald-700 hover:bg-emerald-600 text-white text-sm font-medium">
            {runningAll ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
            {hasActiveRuns ? 'Backtests running' : 'Run All'}
          </button>
        </div>
      </div>

      {error && <div className="px-4 py-3 rounded-lg bg-red-950/40 border border-red-800/40 text-red-300 text-sm">{error}</div>}
      {loading && strategies.length === 0 && <div className="text-center text-slate-400 py-8"><Loader2 className="w-6 h-6 animate-spin mx-auto mb-2" /> Loading strategies…</div>}

      {!validSettings && <p className="text-sm text-amber-300">Risk must be 0.1%-5%; max positions must be a whole number from 1-20.</p>}
      {!loading && !error && strategies.length === 0 && <p className="text-sm text-slate-400">No registered strategies. Use Sync Registry to load the configured research strategies.</p>}

      {/* Strategy grid */}
      <div className="space-y-2">
        {strategies.map(s => (
          <div key={s.id} className="rounded-lg bg-slate-900/60 border border-slate-800 overflow-hidden">
            <div className="grid grid-cols-[2rem_minmax(0,1fr)] sm:flex items-start sm:items-center gap-3 px-3 sm:px-4 py-3">
              <span className="text-xs font-mono text-indigo-400 w-8 flex-shrink-0">{s.id}</span>
              <div className="flex-1 min-w-0">
                <div className="font-medium text-sm text-white break-words">{s.name}</div>
                <div className="text-xs text-slate-400 break-words">{s.description?.split('\n')[0] || ''}</div>
              </div>
              <div className="col-span-2 flex gap-2 flex-wrap justify-start sm:justify-end min-w-0">
                {selectedHolding.map(hd => {
                  const key = `${s.id}-${hd}`;
                  const run = runMap[key];
                  const res = resultMap[key];
                  const isRunning = run && (run.capital == null || run.capital === DEFAULT_CAPITAL) && (run.status === 'RUNNING' || run.status === 'PENDING');
                  return (
                    <div key={hd} className="flex flex-col items-center gap-1">
                      <button
                        onClick={() => runStrategy(s.id, hd)}
                        data-testid={`run-${key}`}
                        disabled={loading || !s.enabled || !validSettings || !!isRunning || !!runningId || runningAll}
                        className={`flex items-center gap-1 px-2.5 py-1 min-h-[44px] rounded text-xs font-medium transition-colors ${isRunning ? 'bg-amber-900/50 text-amber-300' : 'bg-slate-700 hover:bg-slate-600 text-white'}`}
                      >
                        {isRunning ? <Loader2 className="w-3 h-3 animate-spin" /> : <Play className="w-3 h-3" />}
                        {hd}d
                      </button>
                      {run && <div data-testid={`run-status-${key}`} className={`text-[10px] ${statusColor(run.status)}`} title={run.error_message || undefined}>{run.status}{isRunning ? ` ${run.progress_pct}%` : ''}</div>}
                      {run?.error_message && (run.status === 'FAILED' || run.status === 'INTERRUPTED') && <p className="text-[10px] text-red-300 max-w-52 break-words">{run.error_message}</p>}
                      {res && (
                        <div className="text-center">
                          <div className={`text-[10px] font-medium ${(res.expectancy_r || 0) > 0 ? 'text-emerald-400' : 'text-red-400'}`}>
                            {fmtR(res.expectancy_r)}
                          </div>
                          <div className="text-[10px] text-slate-500">{res.total_trades}tr</div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
            {/* Expanded results row */}
            {selectedHolding.some(hd => resultMap[`${s.id}-${hd}`]) && (
              <div className="border-t border-slate-800 px-4 py-2 flex gap-6 flex-wrap">
                {selectedHolding.map(hd => {
                  const res = resultMap[`${s.id}-${hd}`];
                  if (!res) return null;
                  return (
                    <div key={hd} className="text-xs space-y-0.5">
                      <div className="text-slate-400 font-medium">{hd}d</div>
                      <div className="text-slate-400">Virtual capital: {formatVirtualCapital(DEFAULT_CAPITAL)}</div>
                      <div>Trades: <span className="text-white">{res.total_trades}</span></div>
                      <div>Win%: <span className="text-white">{res.win_rate != null ? `${(res.win_rate * 100).toFixed(1)}%` : '—'}</span></div>
                      <div>Exp R: <span className={`font-medium ${(res.expectancy_r || 0) > 0 ? 'text-emerald-400' : 'text-red-400'}`}>{fmtR(res.expectancy_r)}</span></div>
                      <div>Net P&amp;L: <span className="text-white">{res.total_trades > 0 ? fmtINR(res.total_pnl) : '—'}</span></div>
                      <div>Charges: <span className="text-white">{fmtINR(res.total_costs)}</span></div>
                      <div>Profit factor: <span className="text-white">{res.profit_factor == null ? '—' : res.profit_factor.toFixed(2)}</span></div>
                      <div className="text-slate-400">Historical data: {res.data_start_date ?? 'Unknown'} – {res.data_end_date ?? 'Unknown'} · {res.universe_symbols ?? 'Unknown'} symbols</div>
                      <div className="text-slate-400">Run: {res.created_at ? new Date(res.created_at).toLocaleDateString('en-IN') : 'Unknown'}</div>
                      <div>CAGR: <span className="text-white">{fmtPct(res.cagr_pct)}</span></div>
                      <div>MDD: <span className="text-red-400">{fmtPct(res.max_drawdown_pct)}</span></div>
                      <div>{sampleBadge(res.sample_ok, res.total_trades, res.sample_min_trades)}</div>
                      {res.sample_diagnostics && <details className="mt-1 text-slate-400"><summary>Why this trade count?</summary><div>Raw signals: {res.sample_diagnostics.raw_signal_count}</div><div>Position limit: {res.sample_diagnostics.position_limit_rejections}</div><div>Already held: {res.sample_diagnostics.already_held_rejections}</div><div>Whole-share size: {res.sample_diagnostics.zero_quantity_rejections}</div><div>Cost / cash limit: {res.sample_diagnostics.cost_cash_rejections}</div></details>}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
};

// ─── Tab: Rank & Send to Paper ────────────────────────────────────────────────

const RankTab: React.FC = () => {
  const [ranked, setRanked] = useState<RankedResult[]>([]);
  const [disclaimer, setDisclaimer] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [studyName, setStudyName] = useState('');
  const [duration, setDuration] = useState(7); // calendar days for new forward research study
  const capital = DEFAULT_CAPITAL;
  const [riskPct, setRiskPct] = useState(DEFAULT_RISK);
  const [maxPos, setMaxPos] = useState(DEFAULT_MAX_POS);
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState(false);
  const [sortField, setSortField] = useState<string>('rank');
  const [strategyFilter,setStrategyFilter]=useState('all');
  const [holdFilter,setHoldFilter]=useState('all');
  const [sampleFilter,setSampleFilter]=useState('all');
  const [strategyNames,setStrategyNames]=useState<Record<string,string>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchJson<{ ranked: RankedResult[]; disclaimer: string; legacy_results_count?: number }>(`${API_BASE}/lab/rank`);
      setRanked(data.ranked || []);
      const catalog=await fetchJson<LabStrategy[]>(`${API_BASE}/lab/strategies`).catch(()=>[]);
      setStrategyNames(Object.fromEntries((Array.isArray(catalog)?catalog:[]).map(r=>[r.id,r.name])));
      setDisclaimer("Backtests may contain survivorship bias. Rankings screen ideas; forward paper results provide prospective evidence.");
      // Saved rankings never pre-select a paper study. The owner chooses manually.
      setSelected(new Set());
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const toggleSelect = (key: string) => {
    setSelected(prev => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else {
        // Paper records are keyed by strategy ID: do not select two holding
        // horizons of the same strategy for the same study.
        const sid = key.split('-')[0];
        for (const existing of next) if (existing.split('-')[0] === sid) next.delete(existing);
        if (next.size < 5) next.add(key);
      }
      return next;
    });
  };

  const sendToPaper = async () => {
    if (!studyName.trim()) { setError('Enter a study name'); return; }
    if (selected.size === 0) { setError('Select at least 1 strategy'); return; }
    if (!Number.isInteger(duration)||duration<1||duration>365) { setError('Choose 1–365 calendar days'); return; }
    setSending(true);
    setError(null);
    try {
      const strategies = [...selected].map(key => {
        const [sid, hd] = key.split('-');
        return { strategy_id: sid, holding_days: parseInt(hd) };
      });
      const endDate = new Date();
      endDate.setDate(endDate.getDate() + duration - 1);
      await fetchJson(`${API_BASE}/lab/study`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: studyName,
          strategies,
          capital,
          risk_pct: riskPct,
          max_positions: maxPos,
          planned_end_date: endDate.toISOString().slice(0, 10),
        }),
      });
      setSent(true);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setSending(false);
    }
  };

  const ids=[...new Set(ranked.map(r=>r.strategy_id))].sort();
  const horizons=[...new Set(ranked.map(r=>r.holding_days))].sort((a,b)=>a-b);
  const eligibleIds=new Set(ranked.filter(r=>r.sample_ok).map(r=>r.strategy_id));
  const rankIds=new Set(ranked.filter(r=>r.rank!=null).map(r=>r.strategy_id));
  const visible=ranked.filter(r=>(strategyFilter==='all'||r.strategy_id===strategyFilter)
    &&(holdFilter==='all'||String(r.holding_days)===holdFilter)
    &&(sampleFilter==='all'||(sampleFilter==='ranked'&&r.rank!=null)||(sampleFilter==='sample'&&r.sample_ok)||(sampleFilter==='insufficient'&&!r.sample_ok)));
  const sortedRanked=[...visible].sort((a,b)=>{
    if(sortField==='rank')return (a.rank??Infinity)-(b.rank??Infinity)||a.strategy_id.localeCompare(b.strategy_id)||a.holding_days-b.holding_days;
    if(sortField==='drawdown')return (a.max_drawdown_pct==null?Infinity:Math.abs(a.max_drawdown_pct))-(b.max_drawdown_pct==null?Infinity:Math.abs(b.max_drawdown_pct))||a.strategy_id.localeCompare(b.strategy_id);
    if(sortField==='hold')return a.holding_days-b.holding_days||a.strategy_id.localeCompare(b.strategy_id);
    const metric=sortField==='expectancy'?'median_net_expectancy':sortField==='trades'?'total_trades':sortField==='win'?'win_rate':sortField==='pf'?'profit_factor':'cagr_pct';
    return (b[metric]??-Infinity)-(a[metric]??-Infinity)||a.strategy_id.localeCompare(b.strategy_id)||a.holding_days-b.holding_days;
  });

  if (loading) return <div className="text-center py-10 text-slate-400"><Loader2 className="w-6 h-6 animate-spin mx-auto mb-2" /> Loading rankings…</div>;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap justify-between items-center gap-2 rounded-lg border border-slate-800 p-3"><div><h2 className="font-semibold text-white">Saved research rankings</h2><p className="text-xs text-slate-400">These are existing separate runs, not the new 3-year comparison.</p></div><Link to="/backtests" className="rounded-lg bg-emerald-700 px-3 py-2 text-xs font-semibold text-white">Compare same dataset</Link></div>
      <DisclaimerBanner />
      {error && <div className="px-4 py-3 rounded-lg bg-red-950/40 border border-red-800/40 text-red-300 text-sm">{error}</div>}
      {sent && <div className="px-4 py-3 rounded-lg bg-emerald-950/40 border border-emerald-800/40 text-emerald-300 text-sm flex items-center gap-2"><CheckCircle2 className="w-4 h-4" /> Paper study created successfully. View it in the Paper tab.</div>}

      <div className="text-sm text-slate-400">Ranking compares {formatVirtualCapital(DEFAULT_CAPITAL)} per strategy only. {disclaimer}</div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3 space-y-3">
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs" aria-label="Ranking counts">
          {[['Unique strategies',ids.length],['Tested combinations',ranked.length],['Sample-qualified strategies',eligibleIds.size],['Ranked strategies',rankIds.size]].map(([label,count])=>
            <div key={label} className="rounded-lg border border-slate-700 p-2"><p className="text-slate-400">{label}</p><p className="mt-1 text-white font-semibold text-lg tabular-nums">{count}</p></div>)}
        </div>
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 text-xs">
          <label className="text-slate-400">Strategy<select aria-label="Filter strategy" className="mt-1 block w-full rounded-lg bg-slate-950 border border-slate-700 p-2 text-white" value={strategyFilter} onChange={e=>setStrategyFilter(e.target.value)}><option value="all">All strategies</option>{ids.map(id=><option key={id} value={id}>{id} · {strategyNames[id]||id}</option>)}</select></label>
          <label className="text-slate-400">Holding sessions<select aria-label="Filter holding sessions" className="mt-1 block w-full rounded-lg bg-slate-950 border border-slate-700 p-2 text-white" value={holdFilter} onChange={e=>setHoldFilter(e.target.value)}><option value="all">All combinations</option>{horizons.map(h=><option key={h} value={h}>{h} sessions</option>)}</select></label>
          <label className="text-slate-400">Evidence<select aria-label="Filter evidence" className="mt-1 block w-full rounded-lg bg-slate-950 border border-slate-700 p-2 text-white" value={sampleFilter} onChange={e=>setSampleFilter(e.target.value)}><option value="all">All results</option><option value="ranked">One ranked horizon / strategy</option><option value="sample">Sample-qualified</option><option value="insufficient">Insufficient sample</option></select></label>
          <label className="text-slate-400">Sort<select aria-label="Sort rankings" className="mt-1 block w-full rounded-lg bg-slate-950 border border-slate-700 p-2 text-white" value={sortField} onChange={e=>setSortField(e.target.value)}>{[['rank','Existing rank'],['win','Win rate'],['trades','Trades'],['expectancy','Expectancy'],['pf','Profit factor'],['cagr','CAGR'],['drawdown','Drawdown (lower first)'],['hold','Holding sessions']].map(([v,label])=><option key={v} value={v}>{label}</option>)}</select></label>
        </div>
        <div className="flex flex-wrap gap-2 items-center justify-between text-xs"><p className="text-slate-300">Showing {visible.length} combinations · {new Set(visible.map(r=>r.strategy_id)).size} strategies</p><span className="text-slate-400">{selected.size}/5 selected</span><HintPopover label="How ranking counts work">Each row is the latest saved result for a strategy and holding period. Only the best eligible horizon receives the original research rank. Sorting does not change rank or prove profitability.</HintPopover></div>
      </div>

      {/* Results table */}
      <div role="region" aria-label="Ranked strategy results, scroll horizontally" tabIndex={0} className="overflow-x-auto rounded-lg border border-slate-800 max-w-full focus-visible:outline focus-visible:outline-indigo-400">
        <table className="w-full text-sm text-slate-200">
          <thead>
            <tr className="border-b border-slate-800 bg-slate-900/80 text-xs text-slate-400">
              <th className="px-3 py-2.5 text-left w-8"></th>
              <th className="px-3 py-2.5 text-left">Rank</th>
              <th className="px-3 py-2.5 text-left">Strategy</th>
              <th className="px-3 py-2.5 text-center">Hold</th>
              <th className="px-3 py-2.5 text-right">Trades</th>
              <th className="px-3 py-2.5 text-right">Win%</th>
              <th className="px-3 py-2.5 text-right">Exp R</th>
              <th className="px-3 py-2.5 text-right">PF</th>
              <th className="px-3 py-2.5 text-right">CAGR</th>
              <th className="px-3 py-2.5 text-right">MDD</th>
              <th className="px-3 py-2.5 text-left">Sample</th>
            </tr>
          </thead>
          <tbody>
            {sortedRanked.length === 0 && (
              <tr><td colSpan={11} className="px-4 py-8 text-center text-slate-500">No results yet. Run backtests in the Backtest tab.</td></tr>
            )}
            {sortedRanked.map(r => {
              const key = `${r.strategy_id}-${r.holding_days}`;
              const isSel = selected.has(key);
              return (
                <tr key={key}
                  onClick={() => r.sample_ok && toggleSelect(key)}
                  className={`border-b border-slate-800/60 transition-colors cursor-pointer
                    ${isSel ? 'bg-indigo-950/40' : 'hover:bg-slate-800/40'}
                    ${!r.sample_ok ? 'opacity-50 cursor-not-allowed' : ''}`}>
                  <td className="px-3 py-2.5 text-center">
                    {isSel ? <CheckCircle2 className="w-4 h-4 text-indigo-400" /> : <CircleDot className="w-4 h-4 text-slate-600" />}
                  </td>
                  <td className="px-3 py-2.5 text-slate-400">
                    {r.rank ? <span className="flex items-center gap-1">{r.rank === 1 && <Trophy className="w-3.5 h-3.5 text-amber-400" />}#{r.rank}</span> : '—'}
                    {r.auto_selected && <span className="ml-1 text-[10px] text-indigo-400">●auto</span>}
                  </td>
                  <td className="px-3 py-2.5">
                    <span className="text-indigo-400 font-mono text-xs">{r.strategy_id}</span>
                    <span className="text-slate-300 ml-2">{strategyNames[r.strategy_id]||'Registered strategy'}</span>
                  </td>
                  <td className="px-3 py-2.5 text-center text-slate-300">{r.holding_days}d</td>
                  <td className="px-3 py-2.5 text-right">{fmtN(r.total_trades)}</td>
                  <td className="px-3 py-2.5 text-right">{r.win_rate!=null ? `${(r.win_rate * 100).toFixed(1)}%` : '—'}</td>
                  <td className={`px-3 py-2.5 text-right font-medium ${(r.expectancy_r || 0) > 0 ? 'text-emerald-400' : 'text-red-400'}`}>{fmtR(r.expectancy_r)}</td>
                  <td className="px-3 py-2.5 text-right">{r.profit_factor?.toFixed(2) || '—'}</td>
                  <td className={`px-3 py-2.5 text-right ${(r.cagr_pct || 0) > 0 ? 'text-emerald-400' : 'text-red-400'}`}>{fmtPct(r.cagr_pct)}</td>
                  <td className="px-3 py-2.5 text-right text-red-400">{fmtPct(r.max_drawdown_pct)}</td>
                  <td className="px-3 py-2.5">{sampleBadge(r.sample_ok, r.total_trades, r.sample_min_trades)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* Send to paper */}
      <div className="p-4 rounded-lg bg-slate-900/60 border border-slate-800 space-y-4">
        <h3 className="font-semibold text-white flex items-center gap-2"><Send className="w-4 h-4 text-indigo-400" /> Freeze & Send to Forward Paper</h3>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          <div className="col-span-2">
            <label className="block text-xs text-slate-400 mb-1">Study Name *</label>
            <input
              value={studyName}
              onChange={e => setStudyName(e.target.value)}
              placeholder="e.g. Swing Lab 2027-Q1"
              className="w-full px-3 py-2 rounded bg-slate-800 border border-slate-700 text-white text-sm"
            />
          </div>
          <div>
            <label className="block text-xs text-slate-400 mb-1">Duration (calendar days)</label>
            <div className="flex flex-wrap gap-1 mb-1">{[7,14,30].map(d=><button key={d} type="button" onClick={()=>setDuration(d)} className={`rounded px-2 py-1 text-xs ${duration===d?'bg-emerald-900 text-emerald-200':'bg-slate-800 text-slate-300'}`}>{d}d</button>)}</div>
            <input aria-label="Study calendar days" type="number" min={1} max={365} step={1} value={duration} onChange={e => setDuration(Number(e.target.value))}
              className="w-full px-3 py-2 rounded bg-slate-800 border border-slate-700 text-white text-sm" />
          </div>
          <div>
            <label className="block text-xs text-slate-400 mb-1">Fixed virtual capital per strategy (₹)</label>
            <input type="number" value={capital} readOnly aria-label="Fixed virtual capital per strategy"
              className="w-full px-3 py-2 rounded bg-slate-800 border border-slate-700 text-white text-sm" />
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="text-sm text-slate-400">
            {selected.size > 0 ? (
              <span>Selected: {[...selected].join(', ')} · {formatVirtualCapital(DEFAULT_CAPITAL)} independent virtual capital each (not pooled)</span>
            ) : (
              <span className="text-orange-400">Select strategies from the table above (max 5)</span>
            )}
          </div>
          <button
            onClick={sendToPaper}
            disabled={sending || selected.size === 0 || !studyName.trim()}
            className="flex items-center gap-2 px-5 py-2 rounded bg-emerald-700 hover:bg-emerald-600 text-white font-medium text-sm disabled:opacity-50"
          >
            {sending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
            Freeze & Create Study
          </button>
        </div>
      </div>
    </div>
  );
};

// ─── Tab: Paper & Manual Plan ─────────────────────────────────────────────────

const PaperTab: React.FC = () => {
  const [studies, setStudies] = useState<StudySummary[]>([]);
  const [selectedStudyId, setSelectedStudyId] = useState<string | null>(null);
  const [studyDetail, setStudyDetail] = useState<StudyDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [plan, setPlan] = useState<any[]>([]);
  const [planLoading, setPlanLoading] = useState(false);
  const [refreshDetail, setRefreshDetail] = useState(0);
  const [chart, setChart] = useState<{symbol: string; context: TradeChartContext} | null>(null);
  const openPaperTradeChart = (t: StudyDetail['recent_trades'][number]) => {
    if (t.id == null || !t.symbol) return;
    setChart({symbol: t.symbol, context: {
      tradeId: t.id, tradeType: 'paper',
      chartPath: '/lab/trade/paper/' + encodeURIComponent(String(t.id)) + '/chart',
      signal_date: t.signal_date, entry_date: t.entry_date ?? (t.side === 'BUY' ? t.exec_date : null),
      entry_price: t.entry_price ?? (t.side === 'BUY' ? t.fill_price : null),
      exit_date: t.side === 'SELL' ? t.exec_date : null, exit_price: t.side === 'SELL' ? t.fill_price : null,
      stop_price: t.stop_price, target_price: t.target_price, planned_exit_date: t.planned_exit_date,
      reason_text: t.exit_reason,
    }});
  };

  const loadStudies = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchJson<StudySummary[]>(`${API_BASE}/lab/study`);
      const currentStudies = data.filter(study => study.capital === DEFAULT_CAPITAL && study.is_test !== true).sort((a,b) => Number(b.status === "ACTIVE") - Number(a.status === "ACTIVE"));
      setStudies(currentStudies);
      setSelectedStudyId(current => currentStudies.some(study => study.id === current) ? current : (currentStudies[0]?.id || null));
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { loadStudies(); }, [loadStudies]);

  useEffect(() => {
    setStudyDetail(null);
    setChart(null);
    if (!selectedStudyId) { setDetailLoading(false); return; }
    const controller = new AbortController();
    setDetailLoading(true);
    fetchJson<StudyDetail>(`${API_BASE}/lab/study/${selectedStudyId}`, { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted && value.capital === DEFAULT_CAPITAL && value.is_test !== true) setStudyDetail(value); })
      .catch(e => { if (!controller.signal.aborted) setError(e.message); })
      .finally(() => { if (!controller.signal.aborted) setDetailLoading(false); });
    return () => controller.abort();
  }, [selectedStudyId, refreshDetail]);

  useEffect(() => {
    setPlanLoading(true);
    fetchJson<{ items: any[] }>(`${API_BASE}/lab/plan`)
      .then(d => setPlan(d.items || []))
      .catch(e => setError(e.message || 'Could not load the manual plan'))
      .finally(() => setPlanLoading(false));
  }, []);

  const executeItem = async (id: number, price: number, qty: number) => {
    try {
      await fetchJson(`${API_BASE}/lab/plan/${id}/execute`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ executed_price: price, executed_qty: qty }),
      });
      const d = await fetchJson<{ items: any[] }>(`${API_BASE}/lab/plan`);
      setPlan(d.items || []);
    } catch (e: any) {
      setError(e.message);
    }
  };

  const skipItem = async (id: number) => {
    try {
      await fetchJson(`${API_BASE}/lab/plan/${id}/skip`, { method: 'POST' });
      const d = await fetchJson<{ items: any[] }>(`${API_BASE}/lab/plan`);
      setPlan(d.items || []);
    } catch (e: any) {
      setError(e.message);
    }
  };

  if (loading) return <div className="text-center py-10 text-slate-400"><Loader2 className="w-6 h-6 animate-spin mx-auto mb-2" /></div>;

  return (
    <div className="space-y-5">
      <DisclaimerBanner />
      {error && <div className="px-4 py-3 rounded-lg bg-red-950/40 border border-red-800/40 text-red-300 text-sm">{error}</div>}

      <div className="flex justify-end"><button type="button" onClick={() => { void loadStudies(); setRefreshDetail(n => n + 1); }} className="flex items-center gap-1.5 px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-sm text-slate-200"><RefreshCw className="w-3.5 h-3.5" /> Refresh paper status</button></div>
      {/* Study selector */}
      {studies.length === 0 ? (
        <div className="text-center py-10 text-slate-400 space-y-2">
          <FlaskConical className="w-10 h-10 mx-auto text-slate-600" />
          <p>No forward paper studies yet.</p>
          <p className="text-sm">Complete backtests and use the <strong>Rank & Send</strong> tab to create a study.</p>
        </div>
      ) : (
        <>
          <div className="flex items-center gap-3 flex-wrap">
            {studies.map(s => (
              <button
                key={s.id}
                onClick={() => setSelectedStudyId(s.id)}
                className={`flex items-center gap-2 px-3 py-2 rounded-lg text-sm transition-colors ${selectedStudyId === s.id ? 'bg-emerald-700 text-white' : 'bg-slate-800 hover:bg-slate-700 text-slate-300'}`}
              >
                <span className={`w-2 h-2 rounded-full ${s.status === 'ACTIVE' ? 'bg-emerald-400' : 'bg-slate-400'}`} />
                {s.name}
                <span className="text-[10px] text-slate-300">{formatVirtualCapital(DEFAULT_CAPITAL)} each</span>
                {s.kill_switch_triggered && <AlertTriangle className="w-3.5 h-3.5 text-red-400" />}
              </button>
            ))}
          </div>

          {detailLoading && <div className="text-center py-6 text-slate-400"><Loader2 className="w-5 h-5 animate-spin mx-auto" /></div>}

          {studyDetail && !detailLoading && (
            <div className="space-y-5">
              {/* Stale data warning banner */}
              {studyDetail.staleness?.is_stale && (
                <div className="flex items-start gap-2.5 p-3 rounded-lg bg-amber-950/40 border border-amber-800/80 text-amber-300 text-xs">
                  <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0 text-amber-400" />
                  <div>
                    <strong>Stale Market Data Notice:</strong> Market data is through{' '}
                    <span className="font-mono font-bold text-white">{studyDetail.staleness.last_data_date || 'N/A'}</span>{' '}
                    ({studyDetail.staleness.missed_sessions < 0 ? 'no successful evaluation yet' : `${studyDetail.staleness.missed_sessions} missed trading session${studyDetail.staleness.missed_sessions !== 1 ? 's' : ''}`}). Forward paper evaluation is suspended until market bars are refreshed.
                  </div>
                </div>
              )}

              {/* Partial stale symbol notice */}
              {studyDetail.staleness?.stale_symbols && studyDetail.staleness.stale_symbols.length > 0 && (
                <div data-testid="partial-stale-banner" className="flex items-start gap-2.5 p-3 rounded-lg bg-amber-950/50 border border-amber-700/80 text-amber-300 text-xs">
                  <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0 text-amber-400" />
                  <div>
                    <strong>Partial Stale Data Notice:</strong> Missing latest session bar for symbol(s):{' '}
                    <span className="font-mono font-bold text-white">{studyDetail.staleness.stale_symbols.join(', ')}</span>.
                    Exits are not marked as checked and are safely held.
                  </div>
                </div>
              )}

              {/* Study summary */}
              <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
                {[
                  { label: 'Status', value: studyDetail.status },
                  { label: 'Start Date', value: studyDetail.start_date },
                  { label: 'Virtual capital / strategy', value: fmtINR(studyDetail.capital) },
                  { label: 'Kill Switch', value: studyDetail.kill_switch_triggered ? '🛑 TRIGGERED' : '✓ OK' },
                  { label: 'Data Through', value: studyDetail.data_through_date || '—' },
                  { label: 'Last Evaluated', value: studyDetail.last_evaluated_at ? new Date(studyDetail.last_evaluated_at).toLocaleDateString() : '—' },
                ].map(({ label, value }) => (
                  <div key={label} className="p-3 rounded-lg bg-slate-900/60 border border-slate-800">
                    <div className="text-xs text-slate-400 mb-1">{label}</div>
                    <div className="font-semibold text-white text-sm">{value}</div>
                  </div>
                ))}
              </div>

              {/* Equity curves per strategy */}
              {studyDetail.strategies.map(entry => {
                const sid = entry.strategy_id;
                const dailyRows = studyDetail.daily.filter(d => d.strategy_id === sid);
                const checklist = studyDetail.promotion_checklists?.[sid];
                const lastRow = dailyRows[dailyRows.length - 1];
                return (
                  <div key={sid} className="rounded-lg bg-slate-900/60 border border-slate-800 overflow-hidden">
                    <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-b border-slate-800">
                      <div>
                        <span className="text-indigo-400 font-mono text-sm mr-2">{sid}</span>
                        <span className="text-white text-sm">{entry.holding_days}d hold</span>
                      </div>
                      {lastRow && (
                        <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
                          <span className="text-slate-400">Equity: <span className="text-white">{fmtINR(lastRow.total_equity)}</span></span>
                          <span className={lastRow.cumulative_return_pct >= 0 ? 'text-emerald-400' : 'text-red-400'}>
                            {fmtPct(lastRow.cumulative_return_pct)}
                          </span>
                          <span className="text-red-400">MDD: {fmtPct(lastRow.drawdown_pct)}</span>
                        </div>
                      )}
                    </div>
                    <div className="px-4 py-3">
                      {dailyRows.length === 0 ? (
                        <p className="text-slate-500 text-sm">No daily data yet — waiting for first EOD evaluation.</p>
                      ) : (
                        <div className="text-xs text-slate-400">{dailyRows.length} sessions tracked</div>
                      )}
                      {/* Promotion checklist */}
                      {checklist && (
                        <div className="mt-3 space-y-1.5">
                          <div className="flex items-center gap-2">
                            <span className="text-xs font-semibold text-slate-300">Promotion Checklist:</span>
                            <span className={`text-xs px-2 py-0.5 rounded font-bold
                              ${checklist.overall === 'GREEN' ? 'bg-emerald-900/50 text-emerald-300' :
                                checklist.overall === 'AMBER' ? 'bg-amber-900/50 text-amber-300' :
                                'bg-red-900/50 text-red-300'}`}>
                              {checklist.overall}
                            </span>
                            <span className="text-xs text-slate-500">(owner can override)</span>
                          </div>
                          {Object.entries(checklist.gates || {}).map(([k, g]: [string, any]) => (
                            <div key={k} className="flex items-center gap-2 text-xs">
                              {g.passed === true ? <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 flex-shrink-0" /> :
                               g.passed === false ? <XCircle className="w-3.5 h-3.5 text-red-400 flex-shrink-0" /> :
                               <CircleDot className="w-3.5 h-3.5 text-slate-500 flex-shrink-0" />}
                              <span className="text-slate-300">{g.label}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}

              {/* Recent trades */}
              {studyDetail.recent_trades.length > 0 && (
                <div className="rounded-lg bg-slate-900/60 border border-slate-800 overflow-hidden">
                  <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-b border-slate-800">
                    <h3 className="font-semibold text-sm text-white">Recent Paper Trades</h3><span className="text-[11px] text-slate-400">Select a symbol to audit its saved trade.</span>
                  </div>
                  <div role="region" aria-label="Recent paper trades, scroll horizontally" tabIndex={0} className="overflow-x-auto max-w-full focus-visible:outline focus-visible:outline-indigo-400">
                    <table className="w-full text-xs">
                      <thead>
                        <tr className="border-b border-slate-800 text-slate-400">
                          <th className="px-3 py-2 text-left">Date</th>
                          <th className="px-3 py-2 text-left">Strategy</th>
                          <th className="px-3 py-2 text-left">Symbol</th>
                          <th className="px-3 py-2 text-center">Side</th>
                          <th className="px-3 py-2 text-right">Qty</th>
                          <th className="px-3 py-2 text-right">Fill</th>
                          <th className="px-3 py-2 text-right">PnL</th>
                          <th className="px-3 py-2 text-right">R</th>
                          <th className="px-3 py-2 text-left">Exit</th>
                        </tr>
                      </thead>
                      <tbody>
                        {studyDetail.recent_trades.slice(0, 20).map((t, i) => (
                          <tr key={t.id ?? i} onClick={t.id != null ? () => openPaperTradeChart(t) : undefined}
                            className={`border-b border-slate-800/40 hover:bg-slate-800/20 ${t.id != null ? 'cursor-pointer' : ''}`}>
                            <td className="px-3 py-2 text-slate-400">{t.exec_date}</td>
                            <td className="px-3 py-2 text-indigo-400 font-mono">{t.strategy_id}</td>
                            <td className="px-3 py-2 text-white font-medium">{t.id != null
                              ? <button type="button" className="inline-flex items-center gap-1.5 min-h-[44px] text-indigo-300 hover:text-indigo-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400 rounded"
                                  aria-label={`View ${t.side} paper trade chart for ${t.symbol}, ${t.strategy_id}, ${t.exec_date}`}
                                  onClick={event => {event.stopPropagation();openPaperTradeChart(t);}}>
                                  <BarChart3 className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />{t.symbol}
                                </button>
                              : <>{t.symbol}<span className="text-[10px] block text-slate-500">Chart identity unavailable</span></>}</td>
                            <td className={`px-3 py-2 text-center font-medium ${t.side === 'BUY' ? 'text-emerald-400' : 'text-red-400'}`}>{t.side}</td>
                            <td className="px-3 py-2 text-right text-slate-300">{t.qty}</td>
                            <td className="px-3 py-2 text-right text-slate-300">{fmtINR(t.fill_price)}</td>
                            <td className={`px-3 py-2 text-right font-medium ${(t.realized_pnl || 0) >= 0 ? 'text-emerald-400' : 'text-red-400'}`}>{fmtINR(t.realized_pnl)}</td>
                            <td className={`px-3 py-2 text-right font-medium ${(t.r_multiple || 0) >= 0 ? 'text-emerald-400' : 'text-red-400'}`}>{fmtR(t.r_multiple)}</td>
                            <td className="px-3 py-2 text-slate-400">{t.exit_reason}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}
        </>
      )}

      {/* Today's Manual Plan */}
      <div className="rounded-lg bg-slate-900/60 border border-slate-800 overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2">
          <span className="font-semibold text-sm text-white">Today's Manual Trading Plan</span>
          <span className="text-xs text-orange-400 flex items-center gap-1"><AlertTriangle className="w-3.5 h-3.5" /> Manual execution only. No broker orders.</span>
        </div>
        {planLoading ? (
          <div className="px-4 py-6 text-center text-slate-400"><Loader2 className="w-5 h-5 animate-spin mx-auto" /></div>
        ) : plan.length === 0 ? (
          <div className="px-4 py-6 text-center text-slate-500 text-sm">No plan items for today. Items are added by the system when signals trigger.</div>
        ) : (
          <div role="region" aria-label="Manual trading plan, scroll horizontally" tabIndex={0} className="overflow-x-auto max-w-full focus-visible:outline focus-visible:outline-indigo-400">
          <table className="w-full min-w-[640px] text-sm">
            <thead>
              <tr className="border-b border-slate-800 text-xs text-slate-400">
                <th className="px-3 py-2 text-left">Strategy</th>
                <th className="px-3 py-2 text-left">Symbol</th>
                <th className="px-3 py-2 text-center">Action</th>
                <th className="px-3 py-2 text-right">Entry</th>
                <th className="px-3 py-2 text-right">Stop</th>
                <th className="px-3 py-2 text-right">Qty</th>
                <th className="px-3 py-2 text-center">Status</th>
                <th className="px-3 py-2 text-center">Actions</th>
              </tr>
            </thead>
            <tbody>
              {plan.map(item => (
                <tr key={item.id} className="border-b border-slate-800/40 hover:bg-slate-800/20">
                  <td className="px-3 py-2.5 text-indigo-400 font-mono text-xs">{item.strategy_id}</td>
                  <td className="px-3 py-2.5 font-semibold text-white">{item.symbol}</td>
                  <td className={`px-3 py-2.5 text-center font-medium ${item.action === 'BUY' ? 'text-emerald-400' : item.action === 'SELL' ? 'text-red-400' : 'text-amber-400'}`}>{item.action}</td>
                  <td className="px-3 py-2.5 text-right text-slate-300">{fmtINR(item.suggested_entry)}</td>
                  <td className="px-3 py-2.5 text-right text-red-400">{fmtINR(item.suggested_stop)}</td>
                  <td className="px-3 py-2.5 text-right text-slate-300">{item.suggested_qty || '—'}</td>
                  <td className="px-3 py-2.5 text-center">
                    <span className={`text-xs px-2 py-0.5 rounded ${item.status === 'EXECUTED' ? 'bg-emerald-900/50 text-emerald-300' : item.status === 'SKIPPED' ? 'bg-slate-800 text-slate-500' : 'bg-amber-900/50 text-amber-300'}`}>
                      {item.status}
                    </span>
                  </td>
                  <td className="px-3 py-2.5 text-center">
                    {item.status === 'PENDING' && (
                      <div className="flex items-center gap-2 justify-center">
                        <button onClick={() => { const p = prompt('Fill price?'); const q = prompt('Qty?'); if (p && q) executeItem(item.id, parseFloat(p), parseInt(q)); }} className="text-xs px-3 py-1 min-h-[44px] rounded bg-emerald-800 hover:bg-emerald-700 text-white">Execute</button>
                        <button onClick={() => skipItem(item.id)} className="text-xs px-3 py-1 min-h-[44px] rounded bg-slate-700 hover:bg-slate-600 text-slate-300">Skip</button>
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}
      </div>
      {chart && <ChartModal isOpen onClose={() => setChart(null)} symbol={chart.symbol} market="IN" tradeContext={chart.context} />}
    </div>
  );
};

// ─── Main Page ────────────────────────────────────────────────────────────────


type TabId = 'catalog' | 'rank' | 'paper' | 'cards';

const TABS: Array<{ id: TabId; label: string; icon: React.ReactNode }> = [
  { id: 'catalog', label: 'Strategies', icon: <FlaskConical className="w-4 h-4" /> },
  { id: 'rank', label: 'Saved rankings', icon: <ArrowUpDown className="w-4 h-4" /> },
  { id: 'paper', label: 'Paper performance', icon: <FlaskConical className="w-4 h-4" /> },
  { id: 'cards', label: 'Trade Cards', icon: <LayoutList className="w-4 h-4" /> },
];

export const StrategyLabPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const fno = searchParams.get('market') === 'fno';
  const requestedTab = searchParams.get('tab');
  const tab: TabId = TABS.some(t => t.id === requestedTab) ? requestedTab as TabId : 'catalog';

  return (
    <div className="space-y-5">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-bold text-white flex items-center gap-2">
          <FlaskConical className="w-6 h-6 text-indigo-400" />
          {fno ? "F&O Strategy Master" : "Swing Strategy Master"}
        </h1>
        <p className="text-sm text-slate-400 mt-1">
          {fno ? 'Configure and test Indian F&O strategies. Activate saved rules for paper signals; no broker execution.' : <>Review rules, saved rankings and forward paper evidence. Run historical comparisons in Backtests.</>}
        </p>
      </div>

      <div role="group" aria-label="Strategy market" className="flex gap-2">
        <button aria-pressed={!fno} onClick={() => setSearchParams({ tab })} className={`px-4 py-2 min-h-[44px] rounded-lg text-sm font-semibold ${!fno ? 'bg-emerald-700 text-white' : 'bg-slate-800 text-slate-300'}`}>Swing</button>
        <button aria-pressed={fno} onClick={() => setSearchParams({ market: 'fno', tab })} className={`px-4 py-2 min-h-[44px] rounded-lg text-sm font-semibold ${fno ? 'bg-emerald-700 text-white' : 'bg-slate-800 text-slate-300'}`}>F&O</button>
      </div>
      {fno ? <FnoStrategyLab /> : <>
      {/* Tabs */}
      <div role="group" aria-label="Swing Strategy Lab views" className="grid grid-cols-2 sm:flex sm:flex-wrap gap-1 p-1 rounded-lg bg-slate-900/60 border border-slate-800 w-full sm:w-fit max-w-full">
        {TABS.map(t => (
          <button
            key={t.id}
            onClick={() => setSearchParams({ tab: t.id })}
            aria-pressed={tab === t.id}
            className={`flex items-center justify-center gap-1.5 px-2 sm:px-4 py-2 min-h-[44px] rounded-md text-sm font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400
              ${tab === t.id ? 'bg-emerald-700 text-white shadow' : 'text-slate-400 hover:text-white hover:bg-slate-800'}`}
          >
            {t.icon}
            {t.label}
          </button>
        ))}
      </div>

      {/* Tab content */}
      <div>
        {tab === 'catalog' && <SwingStrategyCatalog />}
        {tab === 'rank' && <RankTab />}
        {tab === 'paper' && <PaperTab />}
        {tab === 'cards' && <TradeCardList />}
      </div>
      </>}
    </div>
  );
};
