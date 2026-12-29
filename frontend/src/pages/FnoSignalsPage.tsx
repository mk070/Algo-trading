import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle, ArrowRight, BookOpen, Clock3, FlaskConical, LineChart,
  Loader2, Play, RefreshCw, ShieldCheck, Wallet,
} from 'lucide-react';
import { apiClient } from '../api/client';
import { ChartModal, type TradeChartContext } from '../components/ChartModal';
import { HintPopover } from '../components/HintPopover';
import { PaperActivityMonitor } from '../components/PaperActivityMonitor';
import type { FnoAccount, FnoCandidate, FnoContract, FnoEvent, FnoPosition, FnoStatus } from '../types/fno';

const finite = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v);
const number = (v: number | null | undefined, digits = 2) => finite(v)
  ? v.toLocaleString('en-IN', { maximumFractionDigits: digits }) : '—';
const money = (v: number | null | undefined) => finite(v)
  ? new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 }).format(v) : '—';
const label = (v: string | null | undefined) => (v || 'UNKNOWN').replace(/_/g, ' ');
const providerName = (source: string | null | undefined) => source?.toLowerCase() === 'upstox' ? 'Upstox' : source?.toLowerCase() === 'angelone' || source?.toLowerCase() === 'angel_one' ? 'Angel One' : source || 'Not observed';
const timestamp = (v: string | null | undefined) => {
  if (!v) return 'Not observed';
  const d = new Date(v);
  return Number.isNaN(d.valueOf()) ? 'Unknown timestamp' : `${new Intl.DateTimeFormat('en-IN', {
    dateStyle: 'medium', timeStyle: 'medium', timeZone: 'Asia/Kolkata',
  }).format(d)} IST`;
};
const title = (contract?: FnoContract | null) => contract
  ? `${contract.option_type || 'Option'} · ${number(contract.strike, 0)} · ${contract.expiry || 'Expiry unknown'}` : 'No contract selected';

function StatusBadge({ status }: { status?: string | null }) {
  const color = status === 'READY' || status === 'OK' ? 'text-cyan-300 bg-cyan-950/50 border-cyan-800/50'
    : ['DATA_UNAVAILABLE', 'STALE_DATA', 'STALE_RECORDS', 'API_UNAVAILABLE', 'ERROR', 'REVIEW_REQUIRED'].includes(status || '')
      ? 'text-amber-300 bg-amber-950/50 border-amber-800/50'
      : 'text-slate-300 bg-slate-800/60 border-slate-700';
  return <span className={`inline-flex items-center px-2 py-1 rounded-md border font-semibold text-[11px] tracking-wide ${color}`}>{label(status)}</span>;
}

function Metric({ name, value, hint }: { name: string; value: React.ReactNode; hint?: string }) {
  return <div className="rounded-lg bg-slate-950/50 border border-slate-800 px-3 py-3 min-w-0">
    <div className="text-[11px] uppercase tracking-wider text-slate-400">{name}</div>
    <div className="mt-1 text-white text-sm font-semibold break-words tabular-nums">{value}</div>
    {hint && <p className="mt-1 text-[11px] leading-relaxed text-slate-500">{hint}</p>}
  </div>;
}

type FnoChartSelection = { symbol: string; context: TradeChartContext };

function FnoChartAction({ label: buttonLabel, onClick }: { label: string; onClick: () => void }) {
  return <button type="button" aria-label={buttonLabel} onClick={e => { e.stopPropagation(); onClick(); }}
    className="inline-flex items-center gap-1.5 rounded-md border border-indigo-800 bg-indigo-950/30 px-2.5 py-1.5 min-h-[44px] text-[11px] font-medium text-indigo-300 hover:bg-indigo-950 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400">
    <LineChart className="w-3.5 h-3.5 shrink-0" aria-hidden="true" /> View option chart
  </button>;
}

const hasEventIdentity = (event?: FnoEvent | null): event is FnoEvent & {event_id: string} =>
  !!(event?.event_id && event.contract?.instrument_key);

function matchingSignalEvent(candidate: FnoCandidate | null | undefined, events: FnoEvent[]) {
  if (!candidate?.signal_key || !candidate.contract?.instrument_key) return undefined;
  return events.find(event => hasEventIdentity(event) &&
    event.strategy_id === candidate.strategy_id &&
    (event as FnoEvent & {signal_key?: string}).signal_key === candidate.signal_key &&
    event.contract?.instrument_key === candidate.contract?.instrument_key &&
    (event.event_type === 'SIGNAL' || event.event_type === 'REJECTED'));
}

function AccountCard({ account, defaultCapital, events, onPositionChart, onEventChart }: {
  account: FnoAccount; defaultCapital: number; events: FnoEvent[];
  onPositionChart: (account: FnoAccount, position: FnoPosition) => void;
  onEventChart: (event: FnoEvent) => void;
}) {
  const position = account.open_position;
  const pendingEvent = matchingSignalEvent(account.pending_signal, events);
  return <article className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-4" data-testid={`fno-account-${account.strategy_id}`}>
    <div className="flex flex-wrap gap-2 items-center justify-between">
      <div><span className="text-xs font-mono text-indigo-400">{account.strategy_id}</span><h3 className="text-sm text-white font-semibold">{account.strategy_name || account.strategy_id}</h3></div>
      <div className="flex items-center gap-1"><StatusBadge status={account.last_status || 'NOT_STARTED'} /><HintPopover label={'Why this status: '+(account.strategy_name || account.strategy_id)}>{account.last_reason || 'No further recorded reason.'}</HintPopover></div>
    </div>
    <div className="grid grid-cols-2 gap-2">
      <Metric name="Starting virtual capital" value={money(account.initial_capital ?? defaultCapital)} hint="Independent paper account" />
      <Metric name="Paper cash" value={money(account.cash)} hint={finite(account.cash) ? 'Recorded virtual cash' : 'Not initialized'} />
      <Metric name="Paper equity" value={money(account.equity)} hint={finite(account.equity) ? 'Last recorded paper mark' : 'Not verified / uninitialized'} />
      <Metric name="Realized paper P&L" value={money(account.realized_pnl)} hint="From simulated exits only" />
    </div>
    {account.pending_signal && <div className="rounded-lg border border-indigo-800/50 bg-indigo-950/20 p-3 text-xs text-indigo-200">
      Pending research setup: {title(account.pending_signal.contract)}. Awaiting a genuine observed executable quote; not a paper fill yet.
      {pendingEvent && <div className="mt-2"><FnoChartAction label={`View pending option signal chart for ${account.strategy_name || account.strategy_id}`} onClick={() => onEventChart(pendingEvent)} /></div>}
    </div>}
    {position ? <div className="rounded-lg border border-slate-700 p-3 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs text-slate-300 font-semibold">Recorded simulated position</span>
        <span className="flex flex-wrap items-center gap-2"><StatusBadge status={position.status || 'PAPER_OPEN'} />
          {position.contract.instrument_key && position.signal_key
            ? <FnoChartAction label={`View open option position chart for ${account.strategy_name || account.strategy_id}`} onClick={() => onPositionChart(account, position)} />
            : <span className="text-[10px] text-slate-500">Chart identity unavailable</span>}
        </span>
      </div>
      <p className="text-sm text-white font-semibold">{title(position.contract)}</p>
      <div className="grid grid-cols-2 text-xs gap-2 text-slate-400 tabular-nums">
        <span>Observed paper entry: <b className="text-slate-200">{money(position.entry_price)} / unit</b></span>
        <span>Quantity: <b className="text-slate-200">{number(position.quantity, 0)} units</b></span>
        <span>Entry cost: <b className="text-slate-200">{money(position.entry_cost)}</b></span>
        <span>Entry fees: <b className="text-slate-200">{money(position.entry_fees)}</b></span>
        <span>Last recorded mark: <b className="text-slate-200">{money(position.last_mark_price)} / unit</b></span>
        <span>Risk at entry: <b className="text-slate-200">{money(position.total_risk)}</b></span>
      </div>
      <p className="text-[11px] text-slate-500">Entry: {timestamp(position.entered_at)} · Last mark: {timestamp(position.last_mark_at)} · Planned paper close: {timestamp(position.planned_exit_at)}</p>
      {!finite(account.equity) && <p className="text-xs text-amber-300">A fresh mark is not available. Equity is unknown; no price or exit has been invented.</p>}
    </div> : <p className="text-xs text-slate-500">No recorded open paper position.</p>}
    {finite(account.worst_case_equity) && <div className="text-[11px] text-slate-400">Worst-case remaining paper equity if the option becomes worthless: {money(account.worst_case_equity)}</div>}
  </article>;
}

function CandidateCard({ candidate, budget, events, onEventChart }: {
  candidate: FnoCandidate; budget?: number | null; events: FnoEvent[]; onEventChart: (event: FnoEvent) => void;
}) {
  const c = candidate.contract;
  const event = matchingSignalEvent(candidate, events);
  const status = candidate.status === 'REJECTED' ? 'NO_ELIGIBLE_CONTRACT' : candidate.status;
  const premium = finite(candidate.estimated_entry) && finite(candidate.quantity) ? candidate.estimated_entry * candidate.quantity : null;
  return <article className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3" data-testid={`fno-candidate-${candidate.strategy_id}`}>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div><span className="text-[11px] text-indigo-400 font-mono">{candidate.strategy_id}</span><h3 className="font-semibold text-sm text-white">{candidate.strategy_name || candidate.strategy_id}</h3></div>
      <div className="flex items-center gap-1"><StatusBadge status={status} /><HintPopover label={'Why this candidate: '+(candidate.strategy_name || candidate.strategy_id)}>{candidate.reason || 'No further details supplied by the evaluation.'}</HintPopover></div>
    </div>
    {candidate.direction && <div className="text-[11px] text-slate-400">Research direction: {label(candidate.direction)}</div>}
    {c ? <>
      <div className="rounded-lg border border-slate-800 bg-slate-950/40 p-3">
        <div className="flex flex-wrap justify-between items-center gap-2">
          <p className="text-sm font-semibold text-white">{title(c)}</p>
          {event && <FnoChartAction label={`View recorded option signal chart for ${candidate.strategy_name || candidate.strategy_id}`} onClick={() => onEventChart(event)} />}
        </div>
        {c.instrument_key && <p className="text-[11px] font-mono text-slate-500 mt-1 break-all">{c.instrument_key}</p>}
        <p className="text-[11px] text-slate-400 mt-1">Quote observed: {timestamp(c.quote_timestamp)}</p>
      </div>
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
        <Metric name="Bid / unit" value={money(c.bid)} hint={`Bid size: ${number(c.bid_size, 0)}`} />
        <Metric name="Ask / unit" value={money(c.ask)} hint={`Ask size: ${number(c.ask_size, 0)}`} />
        <Metric name="Actual lot size" value={`${number(c.lot_size, 0)} units`} hint="Exchange contract metadata" />
        <Metric name="Estimated entry / unit" value={money(candidate.estimated_entry)} hint="Observed ask adjusted for simulated slippage" />
        <Metric name="Simulated quantity" value={`${number(candidate.quantity, 0)} units`} hint={finite(c.lot_size) && candidate.quantity === c.lot_size ? 'One complete contract lot' : 'Whole-lot constraint'} />
        <Metric name="Estimated premium" value={money(premium)} hint="Estimated per-unit entry × quantity" />
        <Metric name="Estimated charges" value={money(candidate.estimated_cost)} hint="Estimated entry + exit transaction fees" />
        <Metric name="Estimated total risk" value={money(candidate.total_risk)} hint="Full paid premium + estimated charges" />
        <Metric name="Risk budget" value={money(budget)} hint="Configured maximum premium risk per setup" />
      </div>
      <div className="flex flex-wrap gap-x-5 gap-y-1 text-[11px] text-slate-500">
        <span>Volume: {number(c.volume, 0)}</span><span>Open interest: {number(c.oi, 0)}</span><span>Tick size: {money(c.tick_size)}</span>
      </div>
      <p className="text-[11px] text-slate-500">Reference estimates only, not a recorded paper fill. Signal time: {timestamp(candidate.signal_timestamp)}.</p>
    </> : <div className="rounded-lg border border-dashed border-slate-700 bg-slate-950/30 p-4 text-xs text-slate-400">
      {status === 'NO_ELIGIBLE_CONTRACT' ? 'NO ELIGIBLE CONTRACT' : 'No contract selected'}. No premium, quantity or return has been fabricated.
    </div>}
  </article>;
}

function EventHistory({ events, onEventChart }: { events: FnoEvent[]; onEventChart: (event: FnoEvent) => void }) {
  return <section className="rounded-xl border border-slate-800 bg-slate-900/60 overflow-hidden">
    <div className="p-4 border-b border-slate-800"><h2 className="font-semibold text-white text-sm">Signal and paper history</h2><p className="text-xs text-slate-400 mt-1">Research decisions, rejected setups and simulated fills. A signal is not a filled position. Select a recorded contract to inspect its trade chart.</p></div>
    {events.length === 0 ? <p className="p-6 text-center text-sm text-slate-500">No recorded paper activity yet. The dashboard will never generate placeholder trades.</p> : <div role="region" aria-label="F&O signal history, scroll horizontally" tabIndex={0} className="overflow-x-auto max-w-full focus-visible:outline focus-visible:outline-indigo-400">
      <table className="w-full min-w-[850px] text-xs text-slate-300" data-testid="fno-event-history">
        <thead className="bg-slate-950/80 text-slate-400"><tr>{['Type / observed', 'Strategy', 'Contract', 'Qty (units)', 'Price / unit', 'Fees', 'Paper P&L', 'Reason'].map(h => <th key={h} scope="col" className="px-3 py-2.5 text-left font-medium">{h}</th>)}</tr></thead>
        <tbody>{events.map((event, index) => {
          const filled = event.event_type === 'ENTRY' || event.event_type === 'EXIT';
          const chartable = hasEventIdentity(event);
          return <tr key={event.event_id || `${event.strategy_id}-${event.observed_at}-${index}`}
            onClick={chartable ? () => onEventChart(event) : undefined}
            className={`border-t border-slate-800/60 ${chartable ? 'cursor-pointer hover:bg-slate-800/40' : ''}`}>
            <td className="p-3"><StatusBadge status={filled ? `PAPER_${event.event_type}` : event.event_type} /><div className="mt-1 text-[11px] text-slate-500">{timestamp(event.observed_at)}</div></td>
            <td className="p-3 font-mono text-indigo-400">{event.strategy_id}</td>
            <td className="p-3"><div>{title(event.contract)}</div>
              {chartable ? <div className="mt-1.5"><FnoChartAction label={`View ${event.event_type} option event chart for ${event.strategy_id}, ${title(event.contract)}, ${timestamp(event.observed_at)}`} onClick={() => onEventChart(event)} /></div>
                : event.contract ? <span className="text-[10px] text-slate-500">Chart identity unavailable</span> : null}
            </td>
            <td className="p-3 tabular-nums">{number(event.quantity, 0)}</td>
            <td className="p-3 tabular-nums">{money(event.price)}{finite(event.price) && <div className="text-[10px] text-slate-500">{filled ? 'Simulated fill' : 'Reference estimate'}</div>}</td>
            <td className="p-3">{money(event.fees)}</td>
            <td className="p-3">{event.event_type === 'EXIT' ? money(event.net_pnl) : '—'}</td>
            <td className="p-3 text-slate-400 max-w-xs break-words">{event.reason || '—'}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>}
  </section>;
}

export function FnoSignalsPage() {
  const [data, setData] = useState<FnoStatus | null>(null);
  const [runResult, setRunResult] = useState<FnoStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusUnavailable, setStatusUnavailable] = useState(false);
  const [lastStatusRead, setLastStatusRead] = useState<string | null>(null);
  const [chart, setChart] = useState<FnoChartSelection | null>(null);
  const [monitorRefresh, setMonitorRefresh] = useState(0);
  const [monitorAvailable, setMonitorAvailable] = useState(false);
  const openEventChart = (event: FnoEvent) => {
    if (!hasEventIdentity(event)) return;
    setChart({symbol: `NIFTY ${title(event.contract)}`, context: {
      tradeId: event.event_id, tradeType: 'fno',
      chartPath: '/fno/events/' + encodeURIComponent(event.event_id) + '/chart',
      entry_date: event.event_type === 'ENTRY' ? event.observed_at : null,
      entry_price: event.event_type === 'ENTRY' ? event.price : null,
      exit_date: event.event_type === 'EXIT' ? event.observed_at : null,
      exit_price: event.event_type === 'EXIT' ? event.price : null,
      reason_text: event.reason,
    }});
  };
  const openPositionChart = (account: FnoAccount, position: FnoPosition) => {
    if (!position.signal_key || !position.contract.instrument_key) return;
    setChart({symbol: `NIFTY ${title(position.contract)}`, context: {
      tradeId: position.signal_key, tradeType: 'fno',
      chartPath: '/fno/positions/' + encodeURIComponent(account.strategy_id) + '/chart?signal_key=' + encodeURIComponent(position.signal_key),
      entry_date: position.entered_at, entry_price: position.entry_price,
      planned_exit_date: position.planned_exit_at,
    }});
  };

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const result = await apiClient.getFnoStatus(signal);
      if (!signal?.aborted) {
        if (!result || typeof result !== 'object' || typeof result.status !== 'string') throw new Error('The backend did not return a valid paper status.');
        setData(result);
        setLastStatusRead(new Date().toISOString());
        setStatusUnavailable(false);
      }
    } catch (err) {
      if (!signal?.aborted) {
        setStatusUnavailable(true);
        setError(err instanceof Error ? err.message : 'Unable to read F&O paper status.');
      }
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const run = async () => {
    if (running || loading || statusUnavailable || data?.run_allowed !== true) return;
    setRunning(true); setError(null); setRunResult(null);
    try {
      const result = await apiClient.runFnoPaper();
      setRunResult(result);
      // A paper evaluation is explicitly requested by the owner, never by UI polling.
      // Refresh the saved state after the run; any current result remains visible separately.
      await load();
    } catch (err) {
      setStatusUnavailable(true);
      setError((err instanceof Error ? err.message : 'Paper evaluation could not be confirmed.') + ' Refresh paper status before requesting another evaluation.');
    } finally { setRunning(false); setMonitorRefresh(n => n + 1); }
  };

  const accounts = data?.strategy_accounts || data?.accounts || [];
  const candidates = data?.candidates || [];
  const events = data?.recent_events || data?.events || [];
  const defaultCapital = data?.settings?.virtual_capital_per_strategy ?? 20_000;
  const budget = data?.settings?.max_premium_risk ?? 2_000;
  const quoteAge = data?.snapshot_age_seconds;

  return <div className="space-y-5">
    <header className="flex items-start justify-between gap-4 flex-wrap">
      <div className="max-w-4xl"><div className="flex flex-wrap items-center gap-2"><LineChart className="w-6 h-6 text-indigo-400" /><h1 className="text-2xl font-bold text-white tracking-tight">F&O paper signals</h1><span className="rounded-md border border-amber-800/60 bg-amber-950/40 text-amber-300 px-2 py-1 text-[10px] font-bold uppercase">Experimental</span></div>
        <p className="mt-2 text-sm text-slate-400">Private NIFTY long-options research. Intraday only by default. Evidence is forward paper observation, not verified profitability or trading advice.</p>
      </div>
      <div className="flex gap-2 items-center flex-wrap">
        <Link to="/strategy-lab?market=fno" className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 min-h-[44px] inline-flex items-center text-xs font-semibold text-slate-200 hover:bg-slate-800">Manage strategies in Strategy Lab</Link>
        <button type="button" onClick={() => { void load(); setMonitorRefresh(n => n + 1); }} disabled={loading || running} className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 min-h-[44px] inline-flex text-xs font-semibold text-slate-200 hover:bg-slate-800 disabled:opacity-40 items-center gap-1.5"><RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh record</button>
        <button type="button" onClick={() => void run()} disabled={loading || running || statusUnavailable || data?.run_allowed !== true} className="rounded-lg bg-indigo-600 px-4 py-2 min-h-[44px] text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-40 flex items-center gap-1.5">{running ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />} Evaluate paper signals</button>
      </div>
    </header>

    <PaperActivityMonitor mode="fno" refreshKey={monitorRefresh} onAvailable={setMonitorAvailable} />
    <div className="flex items-start gap-3 rounded-xl border border-indigo-800/50 bg-indigo-950/25 p-4"><ShieldCheck className="w-5 h-5 text-indigo-300 flex-shrink-0" /><div><p className="text-sm font-semibold text-indigo-200">Paper only — no broker orders or real funds</p><p className="text-xs text-slate-400 mt-1 leading-relaxed">The module uses read-only market observations and separate virtual accounts. It will reject stale data or contracts beyond the risk budget, and never replace missing prices with synthetic fills. A no-signal session is a valid outcome.</p></div></div>
    {error && <div role="alert" className="rounded-lg border border-red-800/60 bg-red-950/30 text-sm text-red-300 p-3">{error === 'Not Found' ? 'F&O API is not available on this backend version. Update or restart the local backend, or open the deployed app.' : error}</div>}
    {statusUnavailable && data && <div role="status" data-testid="fno-stale-records" className="rounded-lg border border-amber-800 bg-amber-950/40 p-3 text-xs text-amber-200">
      Current paper status could not be verified. Showing the last successfully read saved records only ({timestamp(lastStatusRead)} browser read time), not current market data. Refresh successfully before evaluating again.
    </div>}
    {runResult && <div role="status" className="rounded-lg border border-slate-700 bg-slate-900/60 p-3 flex items-start gap-3"><StatusBadge status={runResult.status} /><div className="text-xs text-slate-300"><b>Requested paper evaluation</b>{runResult.reason && <p className="text-slate-400 mt-1">{runResult.reason}</p>}</div></div>}
    {loading && !data && <div className="py-10 text-center text-sm text-slate-400"><Loader2 className="w-5 h-5 animate-spin mx-auto mb-2" /> Loading persisted F&O data…</div>}

    <details open={!monitorAvailable} className="rounded-xl border border-slate-800 bg-slate-900/40">
      <summary className="cursor-pointer min-h-[44px] px-4 py-3 text-sm text-slate-300 font-semibold">Market and data diagnostics</summary>
    <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3" aria-label="F&O market and provider status">
      <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="text-sm font-semibold text-white flex items-center gap-2"><Clock3 className="w-4 h-4 text-indigo-400" /> Market & data status</h2><StatusBadge status={statusUnavailable ? (data ? 'STALE_RECORDS' : 'API_UNAVAILABLE') : data?.status || 'LOADING'} /></div>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
        <Metric name={statusUnavailable ? "Strategy session (last read)" : "Strategy session"} value={label(data?.market_state || 'UNKNOWN')} hint={data?.session_date ? `${data.session_date} · IST` : 'Calendar not checked yet'} />
        <Metric name="Recorded option data source" value={providerName(data?.source)} hint={data?.provider_configured === true ? 'Primary option-chain and executable quote provider configured' : data?.provider_configured === false ? 'Primary provider not configured' : 'Configuration unknown'} />
        <Metric name="Last observed NIFTY" value={finite(data?.spot) ? number(data?.spot) : '—'} hint="Index reference, not an option premium" />
        <Metric name="Observation time" value={timestamp(data?.as_of)} hint={finite(quoteAge) && quoteAge >= 0 ? `${Math.floor(quoteAge)} seconds old at server check · not a streaming quote` : 'No verified timestamp'} />
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2" data-testid="fno-provenance">
        <div className="rounded-lg bg-slate-950/40 border border-slate-800 p-3">
          <div className="text-[11px] text-slate-400 uppercase tracking-wider">NIFTY underlying candle source</div>
          <div className="text-sm text-white font-semibold mt-1" data-testid="fno-candles-source">{providerName(data?.candles_source)}</div>
          <p className="text-[11px] text-slate-500 mt-1">Observed source of the completed underlying candles. Executable option-chain prices remain the primary Upstox observation.</p>
        </div>
        <div className="rounded-lg bg-slate-950/40 border border-slate-800 p-3">
          <div className="flex flex-wrap justify-between items-center gap-2"><span className="text-[11px] text-slate-400 uppercase tracking-wider">Angel One secondary check</span><StatusBadge status={data?.secondary?.status || 'NOT_OBSERVED'} /></div>
          {data?.secondary?.reason && <p className="text-xs text-slate-300 mt-2 break-words">{data.secondary.reason}</p>}
          {data?.secondary?.as_of && <p className="text-[11px] text-slate-500 mt-1">Diagnostic recorded: {timestamp(data.secondary.as_of)}</p>}
          {data?.secondary?.historical_observation && <p className="text-[11px] text-amber-300 mt-1">Prior check only — not validation of the current quote.</p>}
          {finite(data?.secondary?.compared_quotes) && data.secondary.compared_quotes > 0 && <p className="text-[11px] text-slate-400 mt-1">Compared {number(data.secondary.compared_quotes, 0)} contemporaneous quote(s){finite(data.secondary.max_mid_difference_pct) ? ` · max midpoint difference ${number(data.secondary.max_mid_difference_pct, 2)}%` : ''}.</p>}
          <p className="text-[11px] text-slate-500 mt-1">Underlying cross-check / candle fallback only, never an option fill or independent signal source. An unavailable secondary check does not itself mean the primary feed is disconnected.</p>
        </div>
      </div>
      <div className="flex flex-wrap text-xs gap-x-5 gap-y-2 text-slate-400"><span>Paper evaluation: {data?.enabled === true ? 'enabled' : data?.enabled === false ? 'disabled' : 'unknown'}</span><span>Telegram signals: {data?.telegram_enabled === true ? (data?.telegram_configured === false ? 'enabled, bot not configured' : data?.alerts_enabled === false ? 'enabled, global alerts disabled' : 'enabled') : data?.telegram_enabled === false ? 'disabled' : 'unknown'}</span><span>Provider market state (last observation): {data?.provider_market_open === true ? 'open' : data?.provider_market_open === false ? 'closed' : 'unknown'}</span><span>Last evaluation: {label(data?.last_run_status)}</span></div>
      {!statusUnavailable && data?.reason && <p className="text-xs text-amber-300 leading-relaxed">{data.reason}</p>}
      {data?.last_run_reason && data.last_run_reason !== data.reason && <p className="text-xs text-slate-400">Last recorded reason: {data.last_run_reason}</p>}
      {data && !statusUnavailable && !data.calendar_open && <p className="text-xs text-slate-500">No evaluation requests outside the verified 09:15–15:30 IST research window.</p>}
      <p className="text-[11px] text-slate-500">Scheduled evaluations are 15-minute research checks during the 09:15–15:30 IST research window on NSE weekdays. Free scheduler timing may be delayed or missed; this is not a real-time execution feed.</p>
    </section>

    </details>

    {!data && statusUnavailable && <p className="rounded-lg border border-slate-800 bg-slate-900 p-4 text-sm text-slate-300">Paper accounts, contract assessments and event history are unavailable until a successful status read. No empty account or no-signal result is implied.</p>}
    {data && <>
    <section className="space-y-3"><div className="flex items-center gap-2"><Wallet className="w-4 h-4 text-indigo-400" /><h2 className="font-semibold text-sm text-white">Independent virtual accounts</h2></div>
      <p className="text-xs text-slate-400">Configured starting capital: {money(defaultCapital)} per experimental strategy. Separate balances, not pooled with swing trading or real money.</p>
      {accounts.length ? <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">{accounts.map(account => <AccountCard key={account.strategy_id} account={account} defaultCapital={defaultCapital} events={events} onPositionChart={openPositionChart} onEventChart={openEventChart} />)}</div> : <div className="rounded-lg border border-dashed border-slate-700 text-center py-8 text-sm text-slate-500">No paper account state initialized yet. Actual cash and equity will appear only from saved observations.</div>}
    </section>

    <section className="space-y-3"><h2 className="text-sm font-semibold text-white flex items-center gap-2"><FlaskConical className="w-4 h-4 text-indigo-400" /> Last recorded contract assessment</h2><p className="text-xs text-slate-400">One full option lot, long calls or puts only. The card describes a historical observation, not a live order signal.</p>
      {candidates.length ? <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">{candidates.map((candidate, i) => <CandidateCard key={`${candidate.strategy_id}-${i}`} candidate={candidate} budget={budget} events={events} onEventChart={openEventChart} />)}</div> : <div className="rounded-lg border border-dashed border-slate-700 p-6 text-sm text-slate-400 flex items-start gap-3"><AlertTriangle className="w-4 h-4 flex-shrink-0 mt-0.5 text-amber-400" /><div><b className="text-slate-200">{data?.status === 'NO_ELIGIBLE_CONTRACT' ? 'NO ELIGIBLE CONTRACT' : data?.status === 'MARKET_CLOSED' ? 'MARKET CLOSED' : 'No eligible recorded setup yet'}</b><p className="text-xs text-slate-500 mt-1">No candidate price, option lot or simulated trade is shown until verified data supports it.</p></div></div>}
    </section>

    <EventHistory events={events} onEventChart={openEventChart} />
    </>}
    {chart && <ChartModal isOpen onClose={() => setChart(null)} symbol={chart.symbol} market="IN" tradeContext={chart.context} />}

    <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3"><h2 className="text-sm text-white font-semibold flex items-center gap-2"><BookOpen className="w-4 h-4 text-indigo-400" /> F&O basics</h2>
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-3 text-xs text-slate-400 leading-relaxed">
        <div className="rounded-lg bg-slate-950/40 border border-slate-800 p-3"><h3 className="font-semibold text-slate-200 mb-2">Premium vs margin</h3>Option quotes are per unit, but a listed contract trades in whole lots. Premium × actual lot size is the cash outlay before charges. Buying options differs from leveraged futures or option selling, which can require margin and different risk limits. This research excludes those positions.</div>
        <div className="rounded-lg bg-slate-950/40 border border-slate-800 p-3"><h3 className="font-semibold text-slate-200 mb-2">Expiry, spread & time decay</h3>Near-expiry options often react more sharply to price moves and lose time value faster. Longer-dated contracts may cost more. Bid/ask spread, fees and liquidity affect fills. A stop cannot guarantee a loss limit; a purchased option can lose its full premium and charges.</div>
        <div className="rounded-lg bg-slate-950/40 border border-slate-800 p-3"><h3 className="font-semibold text-slate-200 mb-2">Intraday vs overnight / weekly</h3>Intraday paper research plans to close before the session ends. Holding overnight introduces gaps and unavailable exit quotes. A weekly or longer-horizon experiment needs separate evidence and rules; no overnight strategy is enabled by default.</div>
      </div>
      <div className="flex items-center gap-2 text-xs text-amber-300"><ArrowRight className="w-3.5 h-3.5" /> Historical derivative profitability has not been validated; forward observations alone do not establish a market edge.</div>
    </section>
  </div>;
}
