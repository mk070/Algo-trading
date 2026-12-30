import { useEffect, useState } from 'react';
import { AlertCircle, BookOpen, ExternalLink, RefreshCw } from 'lucide-react';
import { API_BASE, apiFetch } from '../api/client';
import { VisibleStockQuote } from './VisibleStockQuote';

type Metric = { label: string; value: number | null; unit: string; previous?: number | null };
type Filing = {
  company: string; basis: string; period_end: string; comparison_period_end: string;
  published_on: string; reviewed_on: string; source_url: string; source_location: string;
  source: string; metrics: Metric[]; note?: string | null; freshness: 'DATED' | 'HISTORICAL';
};
type Snapshot = {
  snapshot_as_of: string; period_end?: string | null; source: string; metrics: Metric[];
  recorded_fields: number; total_fields: number;
};
type Evidence = {
  symbol: string; market: 'IN'; report_kind: 'INDIA_FUNDAMENTAL_EVIDENCE_V1';
  company: string; status: 'PARTIAL' | 'NOT_AVAILABLE';
  filing: Filing | null; stored_snapshot: Snapshot | null; source_policy:string; unavailable: string[];
};

function amount(n: number, unit: string) {
  const formatted = n.toLocaleString('en-IN', { maximumFractionDigits: 2 });
  switch (unit) {
    case 'INR crore': return `₹${formatted} Cr`;
    case 'INR per share': return `₹${formatted}`;
    case 'USD million': return `$${formatted} Mn`;
    case '%': return `${formatted}%`;
    case 'x': return `${formatted}x`;
    default: return `${formatted} ${unit}`;
  }
}
function numeric(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function Metrics({ metrics, comparison }: { metrics: Metric[]; comparison?: string }) {
  const known = metrics.filter(m => numeric(m.value));
  if (known.length === 0) return <p className="text-xs text-slate-400">No numeric observations recorded.</p>;
  return <div className="grid grid-cols-1 min-[420px]:grid-cols-2 xl:grid-cols-3 gap-2">
    {known.map(m => <div key={m.label} className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 min-w-0">
      <p className="text-[11px] text-slate-400 break-words">{m.label}</p>
      <p className="text-sm font-semibold tabular-nums text-slate-100 break-words mt-0.5">{amount(m.value!, m.unit)}</p>
      {comparison && numeric(m.previous) && <p className="text-[10px] text-slate-500 mt-1">
        {comparison}: {amount(m.previous, m.unit)}
      </p>}
    </div>)}
  </div>;
}

function validEvidence(x: unknown, symbol:string): x is Evidence {
  if (!x || typeof x !== 'object') return false;
  const d = x as Partial<Evidence>;
  return d.report_kind === 'INDIA_FUNDAMENTAL_EVIDENCE_V1'
    && d.symbol === symbol.toUpperCase() && d.market === 'IN'
    && (d.status === 'PARTIAL' || d.status === 'NOT_AVAILABLE')
    && Array.isArray(d.unavailable)
    && (d.filing === null || (typeof d.filing?.source_url === 'string' && d.filing.source_url.startsWith('https://') && Array.isArray(d.filing.metrics)))
    && (d.stored_snapshot === null || Array.isArray(d.stored_snapshot?.metrics));
}

/** India research report, intentionally separate from price/risk/signal engines. */
export function IndiaFundamentalEvidence({symbol}: {symbol: string}) {
  const [revision,setRevision] = useState(0);
  const [state,setState] = useState<{key: string; data?: Evidence; error?: string}>({key:''});
  const key = `${symbol}:${revision}`;
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    (async () => {
      try {
        const r = await apiFetch(`${API_BASE}/fundamentals/${encodeURIComponent(symbol)}?market=IN`, { signal:controller.signal });
        if (!r.ok) throw new Error('Fundamental evidence temporarily unavailable.');
        const payload:unknown = await r.json();
        if (!validEvidence(payload, symbol)) throw new Error('Evidence response is not available on this server.');
        if (active) setState({key,data:payload});
      } catch {
        if (active && !controller.signal.aborted) setState({key,error:'Could not load fundamental evidence. Try reloading the saved record.'});
      }
    })();
    return () => {active=false;controller.abort();};
  }, [symbol, revision, key]);

  const current = state.key === key ? state : undefined;
  const d = current?.data;
  const busy = !current;
  const reload = <button type="button" onClick={()=>setRevision(n=>n+1)} disabled={busy}
    className="px-3 py-2 rounded-lg border border-slate-700 text-slate-200 text-xs min-h-[44px] inline-flex items-center justify-center gap-2 disabled:opacity-50"
    aria-label="Reload saved fundamental evidence">
    <RefreshCw className={`w-4 h-4 ${busy?'animate-spin':''}`}/> Reload saved data
  </button>;
  return <section aria-label={`Fundamental evidence for ${symbol}`} className="space-y-3 text-slate-200">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0">
        <p className="text-sm font-semibold break-words">{d?.company || symbol}</p>
        <VisibleStockQuote symbol={symbol} market="IN" priority={1}/>
      </div>
      {reload}
    </div>
    {busy && <p role="status" className="text-xs text-slate-400">Reading saved fundamental evidence…</p>}
    {current?.error && <div role="alert" className="rounded-lg border border-amber-900/80 bg-amber-950/30 p-3 text-xs text-amber-200">{current.error}</div>}
    {d && <>
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex items-center rounded-full bg-slate-800 px-2 py-1 text-[11px] font-semibold text-slate-200">
          {d.status === 'PARTIAL' ? 'Partial evidence' : 'No fundamental evidence recorded'}
        </span>
        <span className="text-[11px] text-slate-400">Research only · no rating or recommendation</span>
      </div>
      {d.filing ? <article aria-label="Issuer filing evidence" className="rounded-xl border border-slate-800 bg-slate-900 p-3 space-y-3">
        <header className="space-y-1">
          <h3 className="text-sm font-semibold flex items-center gap-2"><BookOpen className="w-4 h-4 text-emerald-400"/> Issuer filing evidence</h3>
          <p className="text-xs text-slate-300">{d.filing.basis}</p>
          <p className="text-[11px] text-slate-400">Quarter ended {d.filing.period_end} · released {d.filing.published_on}</p>
          <p className="text-[11px] text-slate-400">Manually reviewed {d.filing.reviewed_on} · {d.filing.freshness==='HISTORICAL'?'Historical filing':'Dated filing'} · not a live data feed</p>
        </header>
        <Metrics metrics={d.filing.metrics} comparison={d.filing.comparison_period_end}/>
        {d.filing.note && <p className="text-[11px] text-slate-400">{d.filing.note}</p>}
        <a href={d.filing.source_url} target="_blank" rel="noopener noreferrer" className="text-xs text-emerald-300 min-h-[44px] inline-flex items-center gap-1.5 underline underline-offset-2">
          <ExternalLink className="w-3.5 h-3.5"/> Open issuer source
        </a>
        <p className="text-[10px] text-slate-500 break-words">{d.filing.source_location}</p>
      </article> : <article className="rounded-xl border border-slate-800 p-3 text-xs text-slate-400">
        <p>No manually reviewed issuer filing for this exact symbol. Other tickers' values are never substituted.</p>
      </article>}
      {d.stored_snapshot && <article aria-label="Stored fundamentals snapshot" className="rounded-xl border border-slate-800 bg-slate-900 p-3 space-y-2">
        <h3 className="text-sm font-semibold">Stored fundamentals snapshot</h3>
        <p className="text-[11px] text-slate-400">Source: {d.stored_snapshot.source} · record date {d.stored_snapshot.snapshot_as_of}{d.stored_snapshot.period_end ? ` · Period: ${d.stored_snapshot.period_end}` : ' · Period not recorded'}</p>
        <p className="text-[11px] text-slate-400">{d.stored_snapshot.recorded_fields}/{d.stored_snapshot.total_fields} fields present. Source/filing date not independently verified.</p>
        <Metrics metrics={d.stored_snapshot.metrics}/>
      </article>}
      <div className="rounded-xl border border-slate-800 bg-slate-950/40 p-3 space-y-2">
        <h3 className="text-xs font-semibold flex gap-2 items-center"><AlertCircle className="w-4 h-4 text-amber-400"/> Current metrics not independently verified</h3>
        <ul className="text-[11px] text-slate-400 list-disc list-inside space-y-1">{d.unavailable.map(label=><li key={label}>{label}</li>)}</ul>
        <p className="text-[11px] text-slate-500">Missing means unavailable, not zero. Reloading reads saved evidence; it does not refetch issuer filings.</p>
      </div>
    </>}
  </section>;
}
