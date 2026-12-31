import { StockLogo } from '../components/StockLogo';
import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowRight,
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
import { HintPopover } from '../components/HintPopover';
import { PaperActivityMonitor } from '../components/PaperActivityMonitor';
import { SwingPaperWatchlist } from '../components/SwingPaperWatchlist';
import { SwingShadowObserver } from '../components/SwingShadowObserver';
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
  trades_today?: number | null;
  open_positions?: number | null;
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
  gross_pnl?: number | null;
  r_multiple?: number | null;
  reason_text?: string | null;
  exit_reason: string | null;
}

interface NextSessionSignal {
  symbol: string;
  strategy_id: string;
  planned_entry: number | null;
  stop_price: number | null;
  practical_qty: number | null;
  research_qty?: number | null;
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

const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);
const countValue = (value: unknown): value is number => finite(value) && Number.isSafeInteger(value) && value >= 0;
const tone = (value: number | null | undefined) => !finite(value)||value===0?'text-slate-300':value>0?'text-emerald-300':'text-rose-300';
const units = (value: unknown) => countValue(value) ? value.toLocaleString('en-IN') : 'Not recorded';
const signedPct = (value: number | null | undefined) => finite(value) ? value.toFixed(2) + '%' : 'Not recorded';
const validDay = (d: unknown): d is string => {
  if(typeof d!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(d))return false;
  const date=new Date(d+'T00:00:00Z');
  return Number.isFinite(date.valueOf())&&date.toISOString().slice(0,10)===d;
};
const dateText=(d:unknown)=>validDay(d)?new Intl.DateTimeFormat('en-IN',{day:'2-digit',month:'short',year:'numeric',timeZone:'UTC'}).format(new Date(d+'T00:00:00Z')):'Not recorded';
const targetText=(v?:number|null)=>v===null?'No fixed target':finite(v)&&v>0?currency(v):'Not recorded';
const chartId=(id:unknown):id is number=>countValue(id)&&id>0;
const readableReason=(r?:string|null)=>r?(/^[A-Z_]+$/.test(r)?r.replace(/_/g,' ').toLowerCase().replace(/^./,c=>c.toUpperCase()):r):'Not recorded';

// The API returns all daily ledger rows, but only 50 recent trade records.
// A full recorded win rate is valid only when daily close counts reconcile.
function accountMetrics(id:string,daily:DailyRow[],trades:PaperTrade[],capital:number) {
  const all=daily.filter(r=>r.strategy_id===id);
  const valid=all.every(r=>validDay(r.date))&&new Set(all.map(r=>r.date)).size===all.length;
  const rows=valid?[...all].sort((a,b)=>a.date.localeCompare(b.date)):[];
  const last=rows[rows.length-1],previous=rows[rows.length-2];
  const sells=trades.filter(t=>t.strategy_id===id&&t.side==='SELL');
  let closed=rows.length&&rows.every(r=>countValue(r.trades_today))?rows.reduce((n,r)=>n+r.trades_today!,0):null;
  // Returned closes must not contradict a particular stored day's close count.
  const observedByDay=new Map<string,number>();
  for(const sell of sells)observedByDay.set(sell.exec_date,(observedByDay.get(sell.exec_date)||0)+1);
  const contradicts=[...observedByDay].some(([date,n])=>!rows.some(row=>row.date===date&&countValue(row.trades_today)&&row.trades_today>=n));
  if(!countValue(closed)||sells.length>closed||contradicts)closed=null;
  const sellIds=sells.map(t=>t.id);
  const reconciled=closed!==null&&sells.length===closed&&sellIds.every(chartId)&&new Set(sellIds).size===sellIds.length&&sells.every(t=>finite(t.net_pnl)&&validDay(t.exec_date))&&rows.every(r=>(observedByDay.get(r.date)||0)===r.trades_today);
  const wins=reconciled?sells.filter(t=>t.net_pnl!>0).length:null;
  const winRate=wins!==null&&closed!==null&&closed>0?wins/closed*100:null;
  const netPnl=finite(last?.total_equity)&&finite(capital)?last.total_equity-capital:null;
  const sessionChange=finite(last?.total_equity)&&finite(previous?.total_equity)?last.total_equity-previous.total_equity:null;
  return {last,previous,closed,wins,winRate,netPnl,sessionChange,recentExits:sells.length,valid,rows};
}

const isCurrentStudy = (study: StudySummary) =>
  study.status === 'ACTIVE' && study.capital === VIRTUAL_CAPITAL_INR && study.legacy_capital !== true && study.is_test !== true;

const isCurrentDetail = (detail: PaperDetail, id: string) =>
  !!detail?.study && Array.isArray(detail.strategies) && Array.isArray(detail.holdings) && Array.isArray(detail.daily) && Array.isArray(detail.recent_trades) && Array.isArray(detail.tomorrow_orders) && !!detail.staleness &&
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

function CompactMetric({label,value,color='text-slate-100'}:{label:string;value:React.ReactNode;color?:string}) {
  return <div className="min-w-0"><p className="text-[11px] leading-tight text-slate-400">{label}</p><p className={'mt-0.5 font-semibold text-sm tabular-nums break-words '+color}>{value}</p></div>;
}
function TradeFact({label,value}:{label:string;value:React.ReactNode}) {
  return <div className="min-w-0"><p className="text-[11px] text-slate-400">{label}</p><p className="mt-0.5 text-xs font-medium text-slate-200 tabular-nums break-words">{value}</p></div>;
}
function EmptyRow({ children }: { children: React.ReactNode }) {
  return <p className="text-sm text-slate-400 px-4 py-7 text-center">{children}</p>;
}

type PaperChartSelection = { symbol: string; context: TradeChartContext };

function ChartAction({ symbol, description, onClick }: { symbol: string; description: string; onClick: () => void }) {
  return <button type="button" onClick={event => { event.stopPropagation(); onClick(); }}
    aria-label={description}
    className="inline-flex min-h-[44px] max-w-full items-center gap-1.5 text-left font-medium text-indigo-300 hover:text-indigo-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400 rounded">
    <StockLogo symbol={symbol} market="IN" exchange="NSE" size={24}/>
    <span className="min-w-0 break-words">{symbol}</span>
  </button>;
}

function HoldingCard({h,onOpen,configured}:{h:Holding;onOpen:()=>void;configured:boolean}) {
  const canChart=chartId(h.id);
  return <article data-testid={'paper-holding-'+(h.id??h.strategy_id+'-'+h.symbol)} onClick={canChart?onOpen:undefined} className={'min-w-0 rounded-lg border border-slate-800 bg-slate-950/25 p-3 space-y-3 '+(canChart?'cursor-pointer hover:border-indigo-700/60':'')}>
    <div className="flex items-start justify-between gap-3"><div className="min-w-0">
      {canChart?<ChartAction symbol={h.symbol} description={'View holding chart for '+h.symbol+', '+h.strategy_id} onClick={onOpen}/>:<h3 className="flex min-w-0 items-center gap-2 font-semibold text-sm text-white break-words"><StockLogo symbol={h.symbol} market="IN" exchange="NSE" size={24}/><span className="min-w-0 break-words">{h.symbol}</span></h3>}
      <p className="text-[11px] text-slate-400 break-words">{h.strategy_id} · {configured?'Configured strategy':'Outside configured cohort'}</p>
    </div><div className="shrink-0 text-right"><span className="inline-flex rounded-md border border-indigo-800/60 bg-indigo-950/30 text-indigo-200 text-[11px] px-2 py-1">Open holding</span><p className="mt-1 text-[10px] text-slate-400">Unrealized P&amp;L</p><p className={'font-semibold text-sm tabular-nums '+tone(h.unrealized_pnl)}>{currency(h.unrealized_pnl)}</p></div></div>
    {h.is_stale_data&&<p className="text-xs text-amber-300">Stale valuation; latest market price not verified.</p>}
    <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
      <TradeFact label="Entry date" value={dateText(h.entry_date)}/><TradeFact label="Recorded entry" value={currency(h.entry_price)}/><TradeFact label="Quantity" value={units(h.qty)}/>
      <TradeFact label="Stop-loss" value={currency(h.stop_price)}/><TradeFact label="Model target" value={targetText(h.target_price)}/><TradeFact label="Planned exit" value={dateText(h.planned_exit_date)}/>
    </div>
    <p className="text-[11px] text-slate-500">Recorded holding, not a live position. {canChart?'Select the symbol to audit the saved chart.':'Chart identity unavailable.'}</p>
  </article>;
}
function TradeRecordCard({t,onOpen,configured}:{t:PaperTrade;onOpen:()=>void;configured:boolean}) {
  const canChart=chartId(t.id),closed=t.side==='SELL',entry=t.side==='BUY';
  return <article data-testid={'paper-trade-'+(t.id??t.strategy_id+'-'+t.symbol+'-'+t.exec_date)} onClick={canChart?onOpen:undefined} className={'min-w-0 rounded-lg border border-slate-800 bg-slate-950/25 p-3 space-y-3 '+(canChart?'cursor-pointer hover:border-indigo-700/60':'')}>
    <div className="flex items-start justify-between gap-3"><div className="min-w-0">
      {canChart?<ChartAction symbol={t.symbol} description={'View '+t.side+' paper trade chart for '+t.symbol+', '+t.strategy_id+', '+t.exec_date} onClick={onOpen}/>:<h3 className="flex min-w-0 items-center gap-2 font-semibold text-sm text-white break-words"><StockLogo symbol={t.symbol} market="IN" exchange="NSE" size={24}/><span className="min-w-0 break-words">{t.symbol}</span></h3>}
      <p className="text-[11px] text-slate-400 break-words">{t.strategy_id} · {configured?'Configured strategy':'Outside configured cohort'}</p>
    </div><div className="shrink-0 text-right"><span className={'inline-flex rounded-md border text-[11px] px-2 py-1 '+(closed?'border-slate-700 bg-slate-800/60 text-slate-200':'border-indigo-800/60 bg-indigo-950/30 text-indigo-200')}>{closed?'Closed trade':entry?'Entry record':'Recorded event'}</span><p className="mt-1 text-[10px] text-slate-400">Net realized P&amp;L</p><p className={'font-semibold text-sm tabular-nums '+tone(closed?t.net_pnl:null)}>{currency(closed?t.net_pnl:null)}</p></div></div>
    <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
      <TradeFact label="Entry date" value={dateText(t.entry_date??(entry?t.exec_date:null))}/><TradeFact label="Recorded entry" value={currency(t.entry_price??(entry?t.fill_price:null))}/><TradeFact label="Quantity" value={units(t.qty)}/>
      <TradeFact label={closed?'Exit date':'Execution date'} value={dateText(t.exec_date)}/><TradeFact label={closed?'Recorded exit':'Recorded fill'} value={currency(t.fill_price)}/><TradeFact label="Stop-loss" value={currency(t.stop_price)}/>
      <TradeFact label="Model target" value={targetText(t.target_price)}/><TradeFact label="Planned exit" value={dateText(t.planned_exit_date)}/><TradeFact label="Signal date" value={dateText(t.signal_date)}/>
    </div>
    {(closed||t.reason_text)&&<div className="flex items-center gap-1 text-xs text-slate-400"><HintPopover label={'Trade reason for '+t.symbol}>{closed&&<p>Exit reason: {readableReason(t.exit_reason)}</p>}{t.reason_text&&<p className="mt-1">{t.reason_text}</p>}</HintPopover></div>}
    {closed&&(finite(t.gross_pnl)||finite(t.r_multiple))&&<p className="text-[11px] text-slate-400">Gross P&amp;L {currency(t.gross_pnl)} · R {finite(t.r_multiple)?t.r_multiple.toFixed(2):'Not recorded'}</p>}
    <p className="text-[11px] text-slate-500">Simulated daily execution; exact time not recorded. {canChart?'Select the symbol to audit the saved chart.':'Chart identity unavailable.'}</p>
  </article>;
}

function StudyDashboard({ detail, names, showLegacySignals }: { detail: PaperDetail; names: Record<string, string>; showLegacySignals: boolean }) {
  const { study, strategies, holdings, daily, recent_trades: trades, tomorrow_orders: signals, staleness } = detail;
  const [chart, setChart] = useState<PaperChartSelection | null>(null);
  const [showHoldings,setShowHoldings]=useState(false);
  const [showTrades,setShowTrades]=useState(false);
  const configuredIds=new Set(strategies.map(s=>s.strategy_id));
  const activeHoldings=holdings.filter(h=>configuredIds.has(h.strategy_id));
  const otherHoldings=holdings.filter(h=>!configuredIds.has(h.strategy_id));
  const activeTrades=trades.filter(t=>configuredIds.has(t.strategy_id));
  const otherTrades=trades.filter(t=>!configuredIds.has(t.strategy_id));
  const accounts=strategies.map(strategy=>({strategy,metrics:accountMetrics(strategy.strategy_id,daily,activeTrades,study.capital)}));
  const uniqueCohort=configuredIds.size===strategies.length;
  const completeValuation=uniqueCohort&&accounts.length>0&&detail.last_evaluation_id!=null&&validDay(detail.data_through_date)&&accounts.every(a=>a.metrics.valid&&a.metrics.last?.date===detail.data_through_date&&finite(a.metrics.netPnl));
  const aggregatePnl=completeValuation?accounts.reduce((n,a)=>n+a.metrics.netPnl!,0):null;
  const priorDay=accounts[0]?.metrics.previous?.date;
  const aggregateChange=completeValuation&&validDay(priorDay)&&accounts.every(a=>a.metrics.previous?.date===priorDay&&finite(a.metrics.sessionChange))?accounts.reduce((n,a)=>n+a.metrics.sessionChange!,0):null;
  const aggregateClosed=uniqueCohort&&accounts.length>0&&accounts.every(a=>countValue(a.metrics.closed))?accounts.reduce((n,a)=>n+a.metrics.closed!,0):null;
  const openHolding = (h: Holding) => {
    if (!chartId(h.id)) return;
    setChart({symbol: h.symbol, context: {tradeId: h.id, tradeType: 'holding',
      chartPath: '/lab/trade/holding/' + encodeURIComponent(String(h.id)) + '/chart',
      entry_date: h.entry_date, entry_price: h.entry_price, stop_price: h.stop_price,
      target_price: h.target_price, planned_exit_date: h.planned_exit_date}});
  };
  const openTrade = (t: PaperTrade) => {
    if (!chartId(t.id)) return;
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
      <section id="swing-paper-performance" className="scroll-mt-20 rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
        <div className="flex flex-wrap justify-between items-start gap-2">
          <div className="min-w-0"><p className="text-[11px] font-semibold text-indigo-300 uppercase tracking-wide">Current paper study</p>
            <h2 className="font-semibold text-white text-base break-words">{study.name}</h2>
            <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-400 mt-1"><CalendarDays className="w-3.5 h-3.5"/> Study start: {dateText(study.start_date)} · {strategies.length} configured strategies · {formatVirtualCapital(study.capital)} each</p>
          </div><span className="rounded-full border border-emerald-800 bg-emerald-950/30 px-2.5 py-1 text-xs font-semibold text-emerald-300 inline-flex items-center gap-1.5"><CheckCircle2 className="w-3.5 h-3.5"/> Active</span>
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-400"><span>Data through <b className="text-slate-100">{dateText(detail.data_through_date)}</b></span><span>{status}</span>{detail.last_evaluated_at&&<span>Last evaluation <b className="text-slate-200">{new Date(detail.last_evaluated_at).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})} IST</b></span>}</div>
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
          <Metric label="Aggregate net paper P&L" value={currency(aggregatePnl)} color={tone(aggregatePnl)}/>
          <Metric label="Recorded-session change" value={currency(aggregateChange)} color={tone(aggregateChange)}/>
          <Metric label="Closed paper trades" value={units(aggregateClosed)}/>
          <Metric label="Open paper holdings" value={detail.last_evaluation_id!=null||activeHoldings.length>0?activeHoldings.length:'Not recorded'}/>
        </div>
        <p className="text-[11px] text-slate-400">Aggregate P&amp;L combines aligned valuations of separate virtual accounts, not one funded portfolio. Session change compares the previous recorded valuation{aggregateChange!==null?' ('+dateText(priorDay)+')':''}. Closed count comes from recorded daily exits. A dash or Not recorded means unavailable, not zero.</p>
        <details className="text-xs text-slate-400"><summary className="cursor-pointer min-h-[32px] flex items-center text-slate-300 font-medium">Frozen study settings</summary><div className="flex flex-wrap gap-x-4 gap-y-1"><span>Risk / trade: {pct(study.risk_pct)}</span><span>Max positions / strategy: {study.max_positions}</span><span>Starting capital / strategy: {formatVirtualCapital(study.capital)}</span></div></details>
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

      <section aria-label="Independent paper strategies" className="space-y-2">
        <h2 className="font-semibold text-white flex items-center gap-2"><Layers className="w-4 h-4 text-indigo-400"/> Frozen strategy accounts ({strategies.length})</h2>
        <p className="text-xs text-slate-400">Configured cohort only. Research ranks do not change these accounts. Registry names are descriptive; the saved ID and config identify the actual rule.</p>
        {strategies.length===0?<EmptyRow>No strategy configuration is recorded for this study.</EmptyRow>:<div className="grid grid-cols-1 md:grid-cols-2 2xl:grid-cols-3 gap-2.5">
          {accounts.map(({strategy,metrics},i)=>{
            const id=strategy.strategy_id,{last,previous,closed,winRate,wins,netPnl,sessionChange,recentExits}=metrics;
            const holdCount=activeHoldings.filter(h=>h.strategy_id===id).length;
            const completeWin=winRate!==null;
            const unique=uniqueCohort||strategies.filter(s=>s.strategy_id===id).length===1;
            return <article key={id+':'+strategy.config_hash+':'+i} data-testid={'paper-account-'+id} className="min-w-0 border border-slate-800 rounded-xl bg-slate-900/60 p-3 space-y-2.5">
              <div className="flex flex-wrap justify-between gap-2"><div className="min-w-0"><p className="text-indigo-300 font-mono text-[11px]" title={strategy.config_hash}>{id} · {strategy.config_hash?.slice(0,8)||'Config not recorded'}</p><h3 className="font-semibold text-sm text-white break-words">{names[id]||id}</h3><p className="mt-0.5 text-[11px] text-slate-400"><span>{formatVirtualCapital(study.capital)}</span> starting · {strategy.holding_days} session target</p></div><span className="self-start text-[11px] rounded border border-indigo-800/60 bg-indigo-950/30 text-indigo-300 px-2 py-1">Configured</span></div>
              {!unique?<p className="text-xs text-amber-300">Duplicate strategy identity: performance cannot be reconciled.</p>:<>
              <div className="grid grid-cols-2 gap-3 rounded-lg bg-slate-950/40 p-2.5"><CompactMetric label="Recorded equity" value={currency(last?.total_equity)}/><CompactMetric label="Net paper P&L" value={currency(netPnl)} color={tone(netPnl)}/></div>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-x-3 gap-y-2 px-1"><CompactMetric label="Net return" value={pct(last?.cumulative_return_pct)} color={tone(last?.cumulative_return_pct)}/><CompactMetric label="Realized P&L" value={currency(last?.realized_pnl)} color={tone(last?.realized_pnl)}/><CompactMetric label="Unrealized P&L" value={currency(last?.unrealized_pnl)} color={tone(last?.unrealized_pnl)}/><CompactMetric label="Closed trades" value={units(closed)}/><CompactMetric label="Win rate" value={completeWin?signedPct(winRate):closed===0?'N/A — no closes':'Not verified'}/><CompactMetric label="Drawdown" value={signedPct(last?.drawdown_pct)}/><CompactMetric label="Session change" value={currency(sessionChange)} color={tone(sessionChange)}/><CompactMetric label="Latest session closes" value={units(last?.trades_today)}/><CompactMetric label="Open holdings" value={detail.last_evaluation_id!=null||holdCount>0?holdCount:'Not recorded'}/></div>
              <p className="text-[11px] text-slate-400 border-t border-slate-800 pt-2">{last?'Recorded '+dateText(last.date):'No recorded valuation yet'}{last?' · '+metrics.rows.length+' stored sessions':''}{previous?' · Change from '+dateText(previous.date):''}</p>
              {completeWin?<p className="text-[11px] text-slate-400">{wins}/{closed} profitable closed trades (net P&amp;L &gt; 0).</p>:closed===0?null:<p className="text-[11px] text-slate-400">Win rate requires every close with verified net P&amp;L. {recentExits} recent exit record(s) returned; the trade list is bounded.</p>}
              </>}
            </article>;
          })}
        </div>}
      </section>
      <section id="swing-paper-trades" aria-label="Open paper holdings" className="scroll-mt-20 rounded-xl border border-slate-800 bg-slate-900/60 p-3 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="text-sm text-white font-semibold">Open paper holdings ({activeHoldings.length})</h2><span className="text-[11px] text-slate-400">Latest persisted study state</span></div>
        {activeHoldings.length===0?<EmptyRow>No open paper holdings recorded.</EmptyRow>:<div className="grid grid-cols-1 xl:grid-cols-2 gap-2">{(showHoldings?activeHoldings:activeHoldings.slice(0,6)).map((h,i)=><HoldingCard key={h.id??h.strategy_id+'-'+h.symbol+'-'+i} h={h} configured onOpen={()=>openHolding(h)}/>)}</div>}
        {activeHoldings.length>6&&<button type="button" aria-expanded={showHoldings} onClick={()=>setShowHoldings(v=>!v)} className="min-h-[44px] rounded-md border border-slate-700 px-3 text-xs text-slate-200">{showHoldings?'Show fewer holdings':'Show all '+activeHoldings.length+' holdings'}</button>}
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
                <td className="px-3 py-2 text-indigo-300">{s.strategy_id}</td><td className="px-3 py-2 text-white"><span className="inline-flex items-center gap-2"><StockLogo symbol={s.symbol} market="IN" exchange="NSE" size={24}/>{s.symbol}</span></td><td className="px-3 py-2 whitespace-nowrap">{s.signal_date}</td>
                <td className="px-3 py-2">{currency(s.planned_entry)}</td><td className="px-3 py-2">{currency(s.stop_price)}</td><td className="px-3 py-2">{units(s.research_qty)}</td><td className="px-3 py-2">{s.signal_reason || '—'}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </section>}

      <section aria-label="Recent paper trades" className="rounded-xl border border-slate-800 bg-slate-900/60 p-3 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="text-sm text-white font-semibold">Recent paper trades ({activeTrades.length})</h2><span className="text-[11px] text-slate-400">Up to 50 returned records across this study, not a complete trade ledger</span></div>
        {activeTrades.length===0?<EmptyRow>No paper fills recorded.</EmptyRow>:<div className="grid grid-cols-1 xl:grid-cols-2 gap-2">{(showTrades?activeTrades:activeTrades.slice(0,6)).map((t,i)=><TradeRecordCard key={t.id??i} t={t} configured onOpen={()=>openTrade(t)}/>)}</div>}
        {activeTrades.length>6&&<button type="button" aria-expanded={showTrades} onClick={()=>setShowTrades(v=>!v)} className="min-h-[44px] rounded-md border border-slate-700 px-3 text-xs text-slate-200">{showTrades?'Show fewer trade records':'Show all '+activeTrades.length+' trade records'}</button>}
      </section>
      {(otherHoldings.length>0||otherTrades.length>0)&&<details className="rounded-xl border border-amber-800/50 bg-slate-900/60 p-3 space-y-2" data-testid="paper-other-strategy-records"><summary className="cursor-pointer min-h-[44px] text-sm text-amber-200 font-medium flex items-center">Other recorded strategy records ({otherHoldings.length+otherTrades.length})</summary><p className="text-xs text-slate-400">These records belong to this study but their IDs are outside the current configured cohort. They are preserved separately and excluded from cohort metrics.</p><div className="grid grid-cols-1 xl:grid-cols-2 gap-2">{otherHoldings.map((h,i)=><HoldingCard key={'holding-'+(h.id??i)} h={h} configured={false} onOpen={()=>openHolding(h)}/>)}{otherTrades.map((t,i)=><TradeRecordCard key={'trade-'+(t.id??i)} t={t} configured={false} onOpen={()=>openTrade(t)}/>)}</div></details>}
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
        const failureCount = eligible.length-valid.length;
        setDetails(valid);
        setSelected(current => valid.some(d => d.study.id === current) ? current : valid[0]?.study.id ?? null);
        if (failureCount) setError(`${failureCount} current study detail request(s) failed. Unverified records are not displayed.`);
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
    const timer=window.setTimeout(()=>void load(),0);
    return () => {window.clearTimeout(timer);controller.abort();};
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
      <div className="flex flex-wrap gap-2 items-center">
        <Link to="/strategy-lab" className="inline-flex gap-1.5 items-center rounded-lg bg-indigo-950/50 hover:bg-indigo-900/50 border border-indigo-800 px-3 py-2 min-h-[44px] text-indigo-200 text-xs font-medium">Manage swing strategies <ArrowRight className="w-3.5 h-3.5" /></Link>
        <Link to="/strategy-lab?tab=paper" className="inline-flex gap-1.5 items-center rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 min-h-[44px] px-3 py-2 text-slate-200 text-xs font-medium">Review swing paper performance <ArrowRight className="w-3.5 h-3.5" /></Link>
        <Link to="/fno-signals" className="inline-flex gap-1.5 items-center rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 px-3 py-2 min-h-[44px] text-slate-200 text-xs font-medium">F&amp;O paper signals <ArrowRight className="w-3.5 h-3.5" /></Link>
      </div>
      <nav aria-label="Paper page sections" className="flex flex-wrap gap-x-3 text-xs text-indigo-300"><a href="#swing-paper-performance" className="min-h-[44px] flex items-center">Performance</a><a href="#swing-paper-trades" className="min-h-[44px] flex items-center">Trade cards</a><a href="#swing-paper-watchlist" className="min-h-[44px] flex items-center">Watchlist</a><a href="#swing-paper-activity" className="min-h-[44px] flex items-center">Daily activity</a></nav>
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
      {detail&&<SwingShadowObserver key={detail.study.id} studyId={detail.study.id} refreshKey={refresh}/>}
      <div id="swing-paper-watchlist" className="scroll-mt-20"><SwingPaperWatchlist refreshKey={refresh} names={names} onActivity={openActivity} onAvailable={setWatchlistAvailable}/></div>
      <div id="swing-paper-activity" className="scroll-mt-20"><PaperActivityMonitor mode="swing" refreshKey={refresh} requestedDay={activityRequest}/></div>
    </div>
  );
};
