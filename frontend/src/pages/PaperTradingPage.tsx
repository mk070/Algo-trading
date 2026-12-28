import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowRight,
  BarChart3,
  CalendarDays,
  CheckCircle2,
  Clock,
  FlaskConical,
  Layers,
  Loader2,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import { API_BASE, fetchJson } from '../api/client';
import { ChartModal, type TradeChartContext } from '../components/ChartModal';
import { PaperActivityMonitor } from '../components/PaperActivityMonitor';
import { SwingPaperWatchlist } from '../components/SwingPaperWatchlist';
import { VIRTUAL_CAPITAL_INR, formatVirtualCapital } from '../constants/virtualCapital';

interface StudySummary {
  id: string;
  name: string;
  status: string;
  capital: number;
  legacy_capital?: boolean;
  is_test?: boolean;
}

interface StudyStrategy {
  strategy_id: string;
  holding_days: number;
  config_hash: string;
}

interface DailyRow {
  strategy_id: string;
  date: string;
  total_equity: number | null;
  cumulative_return_pct: number | null;
  drawdown_pct: number | null;
  realized_pnl: number | null;
  unrealized_pnl: number | null;
}

interface Holding {
  id?: number;
  symbol: string;
  strategy_id: string;
  qty: number;
  entry_date: string;
  entry_price: number;
  stop_price: number | null;
  planned_exit_date?: string | null;
  target_price?: number | null;
  unrealized_pnl: number | null;
  is_stale_data?: boolean;
}

interface PaperTrade {
  id: number;
  symbol: string;
  strategy_id: string;
  side: string;
  qty: number;
  exec_date: string;
  fill_price: number;
  signal_date?: string | null;
  entry_date?: string | null;
  entry_price?: number | null;
  stop_price?: number | null;
  target_price?: number | null;
  planned_exit_date?: string | null;
  net_pnl: number | null;
  exit_reason: string | null;
}

interface NextSessionSignal {
  symbol: string;
  strategy_id: string;
  planned_entry: number | null;
  stop_price: number | null;
  practical_qty: number | null;
  signal_date: string;
  signal_reason: string | null;
}

interface PaperDetail {
  study: {
    id: string;
    name: string;
    status: string;
    start_date: string;
    capital: number;
    risk_pct: number;
    max_positions: number;
    kill_switch_triggered: boolean;
    kill_switch_threshold_pct: number;
    is_test: boolean;
  };
  strategies: StudyStrategy[];
  holdings: Holding[];
  daily: DailyRow[];
  recent_trades: PaperTrade[];
  tomorrow_orders: NextSessionSignal[];
  staleness: {
    last_data_date: string | null;
    missed_sessions: number;
    is_stale: boolean;
    status: string;
    stale_symbols?: string[];
  };
  last_evaluation_id: string | number | null;
  last_evaluated_at: string | null;
  data_through_date: string | null;
}

const currency = (value: number | null | undefined) =>
  value == null || !Number.isFinite(value)
    ? '—'
    : value.toLocaleString('en-IN', { style: 'currency', currency: 'INR', minimumFractionDigits: 2, maximumFractionDigits: 2 });

const pct = (value: number | null | undefined) =>
  value == null || !Number.isFinite(value) ? '—' : `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;

const tone = (value: number | null | undefined) =>
  value == null ? 'text-slate-400' : value >= 0 ? 'text-emerald-300' : 'text-rose-300';

const isCurrentStudy = (study: StudySummary) =>
  study.status === 'ACTIVE' && study.capital === VIRTUAL_CAPITAL_INR && study.legacy_capital !== true && study.is_test !== true;

const isCurrentDetail = (detail: PaperDetail, id: string) =>
  detail.study.id === id &&
  detail.study.status === 'ACTIVE' &&
  detail.study.capital === VIRTUAL_CAPITAL_INR &&
  detail.study.is_test === false;

function indiaToday(): string {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(new Date());
  const getPart = (kind: Intl.DateTimeFormatPartTypes) => parts.find(part => part.type === kind)?.value;
  return `${getPart('year')}-${getPart('month')}-${getPart('day')}`;
}

function Metric({ label, value, color = 'text-white' }: { label: string; value: React.ReactNode; color?: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-slate-800 bg-slate-950/50 p-3">
      <div className="text-xs text-slate-400 mb-1">{label}</div>
      <div className={`text-sm font-semibold tabular-nums break-words ${color}`}>{value}</div>
    </div>
  );
}

function EmptyRow({ children }: { children: React.ReactNode }) {
  return <p className="text-sm text-slate-400 px-4 py-7 text-center">{children}</p>;
}

type PaperChartSelection = { symbol: string; context: TradeChartContext };

function ChartAction({ symbol, description, onClick }: { symbol: string; description: string; onClick: () => void }) {
  return <button type="button" onClick={event => { event.stopPropagation(); onClick(); }}
    aria-label={description}
    className="inline-flex max-w-full items-center gap-1.5 text-left font-medium text-indigo-300 hover:text-indigo-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400 rounded">
    <BarChart3 className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
    <span>{symbol}</span>
  </button>;
}

function StudyDashboard({ detail, names, showLegacySignals }: { detail: PaperDetail; names: Record<string, string>; showLegacySignals: boolean }) {
  const { study, strategies, holdings, daily, recent_trades: trades, tomorrow_orders: signals, staleness } = detail;
  const [chart, setChart] = useState<PaperChartSelection | null>(null);
  const openHolding = (h: Holding) => {
    if (h.id == null) return;
    setChart({symbol: h.symbol, context: {tradeId: h.id, tradeType: 'holding',
      chartPath: '/lab/trade/holding/' + encodeURIComponent(String(h.id)) + '/chart',
      entry_date: h.entry_date, entry_price: h.entry_price, stop_price: h.stop_price,
      target_price: h.target_price, planned_exit_date: h.planned_exit_date}});
  };
  const openTrade = (t: PaperTrade) => {
    if (t.id == null) return;
    setChart({symbol: t.symbol, context: {tradeId: t.id, tradeType: 'paper',
      chartPath: '/lab/trade/paper/' + encodeURIComponent(String(t.id)) + '/chart',
      signal_date: t.signal_date, entry_date: t.entry_date ?? (t.side === 'BUY' ? t.exec_date : null),
      entry_price: t.entry_price ?? (t.side === 'BUY' ? t.fill_price : null),
      exit_date: t.side === 'SELL' ? t.exec_date : null, exit_price: t.side === 'SELL' ? t.fill_price : null,
      stop_price: t.stop_price, target_price: t.target_price,
      planned_exit_date: t.planned_exit_date, reason_text: t.exit_reason}});
  };
  const notStarted = study.start_date > indiaToday() && !detail.last_evaluation_id;
  const status = study.kill_switch_triggered
    ? 'Risk limit triggered'
    : notStarted
      ? 'Scheduled start'
      : detail.last_evaluation_id == null
        ? 'Waiting for first evaluation'
        : staleness.is_stale
          ? 'Market data stale'
          : 'Tracking paper performance';

  return (
    <div className="space-y-5" data-testid="active-paper-study">
      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-4">
        <div className="flex flex-wrap justify-between items-start gap-3">
          <div>
            <h2 className="font-semibold text-white text-base">{study.name}</h2>
            <p className="flex items-center gap-1 text-xs text-slate-400 mt-1">
              <CalendarDays className="w-3.5 h-3.5" /> Study start: {study.start_date} (India)
            </p>
          </div>
          <span className="rounded-full border border-emerald-800 bg-emerald-950/30 px-2.5 py-1 text-xs font-semibold text-emerald-300 inline-flex items-center gap-1.5">
            <CheckCircle2 className="w-3.5 h-3.5" /> Active
          </span>
        </div>
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
          <Metric label="Virtual starting capital / strategy" value={formatVirtualCapital(study.capital)} />
          <Metric label="Independent strategies" value={strategies.length} />
          <Metric label="Open paper holdings" value={holdings.length} />
          <Metric label="Study status" value={status} />
          <Metric label="Risk / trade" value={pct(study.risk_pct)} />
          <Metric label="Max positions / strategy" value={study.max_positions} />
          <Metric label="Data through" value={detail.data_through_date || 'Not evaluated yet'} />
          <Metric label="Last evaluation" value={detail.last_evaluated_at ? new Date(detail.last_evaluated_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }) + ' IST' : 'Not evaluated yet'} />
        </div>
        {study.kill_switch_triggered && (
          <p role="alert" className="rounded-lg border border-rose-800 bg-rose-950/40 p-3 text-xs text-rose-300 flex gap-2"><AlertTriangle className="w-4 h-4 shrink-0" /> Risk limit triggered. No new paper entries should be assumed.</p>
        )}
        {notStarted ? (
          <p className="rounded-lg border border-indigo-800 bg-indigo-950/30 p-3 text-xs text-indigo-200 flex gap-2"><Clock className="w-4 h-4 shrink-0" /> This active study starts on {study.start_date}. No performance history exists before its first recorded evaluation.</p>
        ) : detail.last_evaluation_id == null ? (
          <p className="rounded-lg border border-slate-700 bg-slate-950/40 p-3 text-xs text-slate-300 flex gap-2"><Clock className="w-4 h-4 shrink-0" /> First paper evaluation has not been recorded. Balances and P&amp;L will appear only after persisted results are available.</p>
        ) : staleness.is_stale && (
          <p role="alert" className="rounded-lg border border-amber-800 bg-amber-950/40 p-3 text-xs text-amber-300 flex gap-2"><AlertTriangle className="w-4 h-4 shrink-0" /> Market observations are stale or incomplete. Displayed results are historical, not live. {staleness.stale_symbols?.length ? `Missing latest bars: ${staleness.stale_symbols.join(', ')}.` : ''}</p>
        )}
      </section>

      <section aria-label="Independent paper strategies" className="space-y-3">
        <h2 className="font-semibold text-white flex items-center gap-2"><Layers className="w-4 h-4 text-indigo-400" /> Per-strategy paper accounts</h2>
        <p className="text-xs text-slate-400">Each strategy starts with its own virtual capital. Results are never pooled as your live account balance.</p>
        {strategies.length === 0 ? <EmptyRow>No strategy configuration is recorded for this study.</EmptyRow> : (
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
            {strategies.map(strategy => {
              const id = strategy.strategy_id;
              const rows = daily.filter(row => row.strategy_id === id).sort((a, b) => a.date.localeCompare(b.date));
              const last = rows[rows.length - 1];
              return (
                <article key={id} data-testid={`paper-account-${id}`} className="border border-slate-800 rounded-xl bg-slate-900/60 overflow-hidden">
                  <div className="p-3 border-b border-slate-800 flex flex-wrap justify-between gap-2">
                    <div>
                      <h3 className="font-semibold text-sm text-white">{names[id] || id}</h3>
                      <p className="text-xs text-slate-400 mt-0.5"><span className="text-indigo-300 font-mono">{id}</span> · {strategy.holding_days} session target</p>
                    </div>
                    <span className="self-start text-xs rounded bg-indigo-950/50 border border-indigo-800 text-indigo-300 px-2 py-1">Paper only</span>
                  </div>
                  <div className="p-3 grid grid-cols-2 sm:grid-cols-3 gap-2">
                    <Metric label="Starting capital" value={formatVirtualCapital(study.capital)} />
                    <Metric label="Recorded equity" value={currency(last?.total_equity)} />
                    <Metric label="Net return" value={pct(last?.cumulative_return_pct)} color={tone(last?.cumulative_return_pct)} />
                    <Metric label="Realized P&L" value={currency(last?.realized_pnl)} color={tone(last?.realized_pnl)} />
                    <Metric label="Unrealized P&L" value={currency(last?.unrealized_pnl)} color={tone(last?.unrealized_pnl)} />
                    <Metric label="Drawdown" value={pct(last?.drawdown_pct)} />
                  </div>
                  <div className="px-3 pb-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-400">
                    <span>{holdings.filter(h => h.strategy_id === id).length} open holdings</span>
                    <span>{rows.length} recorded sessions</span>
                    <span>{last ? `Last record: ${last.date}` : 'No recorded valuation yet'}</span>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      <section className="rounded-xl border border-slate-800 bg-slate-900/60 overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-b border-slate-800">
          <h2 className="text-sm text-white font-semibold">Open paper holdings</h2>
          <span className="text-[11px] text-slate-400">Select a symbol to audit the trade chart.</span>
        </div>
        {holdings.length === 0 ? <EmptyRow>No open paper holdings recorded.</EmptyRow> : (
          <div role="region" aria-label="Open paper holdings, scroll horizontally" tabIndex={0} className="overflow-x-auto max-w-full focus-visible:outline focus-visible:outline-indigo-400"><table className="w-full text-xs">
            <thead className="text-slate-400 text-left border-b border-slate-800"><tr>{['Strategy', 'Symbol', 'Quantity', 'Entry date', 'Entry price', 'Stop', 'Unrealized P&L'].map(n => <th className="px-3 py-2 whitespace-nowrap" key={n}>{n}</th>)}</tr></thead>
            <tbody>{holdings.map((h, i) => (
              <tr key={h.id ?? `${h.strategy_id}-${h.symbol}-${i}`}
                onClick={h.id != null ? () => openHolding(h) : undefined}
                className={`border-b border-slate-800/60 text-slate-300 ${h.id != null ? 'cursor-pointer hover:bg-slate-800/50' : ''}`}>
                <td className="px-3 py-2 text-indigo-300">{h.strategy_id}</td><td className="px-3 py-2 text-white">{h.id != null
                  ? <ChartAction symbol={h.symbol} description={`View holding chart for ${h.symbol}, ${h.strategy_id}`} onClick={() => openHolding(h)} />
                  : <>{h.symbol}<span className="block text-[10px] text-slate-500">Chart identity unavailable</span></>}{h.is_stale_data && <span className="text-amber-400 ml-1">Stale</span>}</td>
                <td className="px-3 py-2">{h.qty}</td><td className="px-3 py-2 whitespace-nowrap">{h.entry_date}</td>
                <td className="px-3 py-2">{currency(h.entry_price)}</td><td className="px-3 py-2">{currency(h.stop_price)}</td><td className={`px-3 py-2 ${tone(h.unrealized_pnl)}`}>{currency(h.unrealized_pnl)}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </section>

      {showLegacySignals&&<section className="rounded-xl border border-slate-800 bg-slate-900/60 overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-b border-slate-800">
          <h2 className="text-sm text-white font-semibold">Next-session recorded signals</h2>
          <span className="text-xs text-slate-400">{staleness.is_stale && signals.length ? "Saved historical records · Not current instructions" : "Observation only · No broker orders"}</span>
        </div>
        {signals.length === 0 ? <EmptyRow>No next-session signals recorded.</EmptyRow> : (
          <div role="region" aria-label="Recorded paper signals, scroll horizontally" tabIndex={0} className="overflow-x-auto max-w-full focus-visible:outline focus-visible:outline-indigo-400"><table className="w-full text-xs">
            <thead className="text-slate-400 text-left border-b border-slate-800"><tr>{['Strategy', 'Symbol', 'Signal date', 'Planned entry', 'Stop', 'Paper quantity', 'Reason'].map(n => <th className="px-3 py-2 whitespace-nowrap" key={n}>{n}</th>)}</tr></thead>
            <tbody>{signals.map((s, i) => (
              <tr key={`${s.strategy_id}-${s.symbol}-${s.signal_date}-${i}`} className="border-b border-slate-800/60 text-slate-300">
                <td className="px-3 py-2 text-indigo-300">{s.strategy_id}</td><td className="px-3 py-2 text-white">{s.symbol}</td><td className="px-3 py-2 whitespace-nowrap">{s.signal_date}</td>
                <td className="px-3 py-2">{currency(s.planned_entry)}</td><td className="px-3 py-2">{currency(s.stop_price)}</td><td className="px-3 py-2">{s.practical_qty ?? '—'}</td><td className="px-3 py-2">{s.signal_reason || '—'}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </section>}

      <section className="rounded-xl border border-slate-800 bg-slate-900/60 overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-b border-slate-800">
          <h2 className="text-sm text-white font-semibold">Recent paper trades</h2>
          <span className="text-[11px] text-slate-400">Select a trade for observed fills, risk levels and recorded exits.</span>
        </div>
        {trades.length === 0 ? <EmptyRow>No paper fills recorded.</EmptyRow> : (
          <div role="region" aria-label="Recent paper trades, scroll horizontally" tabIndex={0} className="overflow-x-auto max-w-full focus-visible:outline focus-visible:outline-indigo-400"><table className="w-full text-xs">
            <thead className="text-slate-400 text-left border-b border-slate-800"><tr>{['Date', 'Strategy', 'Symbol', 'Side', 'Quantity', 'Simulated fill', 'Net P&L', 'Exit reason'].map(n => <th className="px-3 py-2 whitespace-nowrap" key={n}>{n}</th>)}</tr></thead>
            <tbody>{trades.map(t => (
              <tr key={t.id} onClick={t.id != null ? () => openTrade(t) : undefined} className={`border-b border-slate-800/60 text-slate-300 ${t.id != null ? 'cursor-pointer hover:bg-slate-800/50' : ''}`}>
                <td className="px-3 py-2 whitespace-nowrap">{t.exec_date}</td><td className="px-3 py-2 text-indigo-300">{t.strategy_id}</td><td className="px-3 py-2 text-white">{t.id != null
                  ? <ChartAction symbol={t.symbol} description={`View ${t.side} paper trade chart for ${t.symbol}, ${t.strategy_id}, ${t.exec_date}`} onClick={() => openTrade(t)} />
                  : <>{t.symbol}<span className="block text-[10px] text-slate-500">Chart identity unavailable</span></>}</td><td className="px-3 py-2">{t.side}</td><td className="px-3 py-2">{t.qty}</td>
                <td className="px-3 py-2">{currency(t.fill_price)}</td><td className={`px-3 py-2 ${tone(t.net_pnl)}`}>{currency(t.net_pnl)}</td><td className="px-3 py-2">{t.exit_reason || '—'}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </section>
      {chart && <ChartModal isOpen onClose={() => setChart(null)} symbol={chart.symbol} market="IN" tradeContext={chart.context} />}
    </div>
  );
}

export const PaperTradingPage: React.FC = () => {
  const [details, setDetails] = useState<PaperDetail[]>([]);
  const [names, setNames] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [watchlistAvailable,setWatchlistAvailable] = useState(false);
  const [activityRequest,setActivityRequest] = useState<{day:string;key:number}|null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    setLoading(true);
    setError(null);
    setDetails([]);
    async function load() {
      try {
        const summaries = await fetchJson<StudySummary[]>(`${API_BASE}/lab/study`, options);
        const eligible = summaries.filter(isCurrentStudy);
        const results = await Promise.allSettled(eligible.map(s =>
          fetchJson<PaperDetail>(`${API_BASE}/lab/study/${encodeURIComponent(s.id)}/paper`, options)));
        if (controller.signal.aborted) return;
        const valid = results.flatMap((result, i) =>
          result.status === 'fulfilled' && isCurrentDetail(result.value, eligible[i].id)
            ? [result.value] : []);
        const failures = results.filter(result => result.status === 'rejected');
        setDetails(valid);
        setSelected(current => valid.some(d => d.study.id === current) ? current : valid[0]?.study.id ?? null);
        if (failures.length) setError(`${failures.length} current study detail request(s) failed. Unverified records are not displayed.`);
        // Labels are optional: fall back to the persisted strategy ID when the registry is unavailable.
        if (valid.length) {
          try {
            const registry = await fetchJson<Array<{ id: string; name: string }>>(`${API_BASE}/lab/strategies`, options);
            if (!controller.signal.aborted) setNames(Object.fromEntries(registry.map(s => [s.id, s.name])));
          } catch {
            if (!controller.signal.aborted) setNames({});
          }
        }
      } catch (e: unknown) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Could not load paper studies.');
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void load();
    return () => controller.abort();
  }, [refresh]);

  const detail = details.find(d => d.study.id === selected);
  const openActivity=(date:string)=>{setActivityRequest(previous=>({day:date,key:(previous?.key||0)+1}));document.getElementById("swing-paper-activity")?.scrollIntoView({behavior:"smooth",block:"start"});};
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap gap-3 items-start justify-between">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center gap-2"><FlaskConical className="w-5 h-5 text-indigo-400" /> Paper Trading Lab</h1>
          <p className="text-sm text-slate-400 mt-1">Active Indian swing studies · {formatVirtualCapital(VIRTUAL_CAPITAL_INR)} virtual capital independently per strategy</p>
        </div>
        <button type="button" onClick={() => setRefresh(n => n + 1)} disabled={loading} className="inline-flex items-center gap-2 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-50 px-3 py-2 min-h-[44px] text-sm text-slate-200"><RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} /> Refresh records</button>
      </div>
      <SwingPaperWatchlist refreshKey={refresh} names={names} onActivity={openActivity} onAvailable={setWatchlistAvailable}/>
      <div id="swing-paper-activity" className="scroll-mt-20"><PaperActivityMonitor mode="swing" refreshKey={refresh} requestedDay={activityRequest}/></div>
      <div className="flex flex-wrap gap-2 items-center">
        <Link to="/strategy-lab" className="inline-flex gap-1.5 items-center rounded-lg bg-indigo-950/50 hover:bg-indigo-900/50 border border-indigo-800 px-3 py-2 min-h-[44px] text-indigo-200 text-xs font-medium">Manage swing strategies <ArrowRight className="w-3.5 h-3.5" /></Link>
        <Link to="/strategy-lab?tab=paper" className="inline-flex gap-1.5 items-center rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 min-h-[44px] px-3 py-2 text-slate-200 text-xs font-medium">Review swing paper performance <ArrowRight className="w-3.5 h-3.5" /></Link>
        <Link to="/fno-signals" className="inline-flex gap-1.5 items-center rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 px-3 py-2 min-h-[44px] text-slate-200 text-xs font-medium">F&amp;O paper signals <ArrowRight className="w-3.5 h-3.5" /></Link>
      </div>
      <p className="flex items-start gap-2 bg-slate-900/60 p-3 rounded-lg border border-slate-800 text-xs text-slate-300"><ShieldCheck className="w-4 h-4 text-indigo-400 shrink-0" /> Simulated paper research only. No broker orders or real funds. Market values and performance reflect recorded evaluations, not predictions or guaranteed returns.</p>
      {error && <p role="alert" className="bg-rose-950/40 border border-rose-800 text-rose-300 rounded-lg p-3 text-sm">{error}</p>}
      {loading ? <p role="status" className="text-sm text-slate-400 text-center py-10"><Loader2 className="w-5 h-5 animate-spin inline mr-2" /> Loading active paper studies...</p> : (
        <>
          {details.length > 1 && (
            <label className="flex flex-wrap gap-2 items-center text-sm text-slate-300">
              Active study
              <select value={selected ?? ''} onChange={event => setSelected(event.target.value)} className="bg-slate-900 border border-slate-700 rounded-md p-2 text-white">
                {details.map(d => <option key={d.study.id} value={d.study.id}>{d.study.name}</option>)}
              </select>
            </label>
          )}
          {detail ? <StudyDashboard key={detail.study.id} detail={detail} names={names} showLegacySignals={!watchlistAvailable} /> : !error && <div className="rounded-xl border border-slate-800 bg-slate-900/60 py-10 px-4 text-center text-slate-400"><FlaskConical className="w-8 h-8 mx-auto mb-2 text-slate-600" /><h2 className="font-medium text-slate-200">No active {formatVirtualCapital(VIRTUAL_CAPITAL_INR)} study found</h2><p className="text-sm mt-1">Create a study through the Swing Strategy Lab. No paper account or performance records have been invented.</p></div>}
        </>
      )}
    </div>
  );
};
