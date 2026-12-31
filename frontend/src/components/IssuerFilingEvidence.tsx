import type { IssuerFiling } from '../types';

const number = (value: number) => new Intl.NumberFormat('en-IN', {
  maximumFractionDigits: 2,
}).format(value);

/** Local dated filing facts; deliberately separate from scores and AI judgments. */
export function IssuerFilingEvidence({ filing }: { filing?: IssuerFiling | null }) {
  if (!filing || !Array.isArray(filing.metrics) || !filing.metrics.length) return null;
  const safeUrl = typeof filing.source_url === 'string' && filing.source_url.startsWith('https://')
    ? filing.source_url : null;
  return (
    <details className="rounded-lg border border-slate-800 bg-slate-950/50 p-3 text-xs min-w-0" data-testid="issuer-research-evidence">
      <summary className="cursor-pointer flex-wrap text-slate-200 font-semibold">
        Dated issuer filing
        <span className="ml-2 text-[10px] font-normal text-slate-400">Quarter ending {filing.period_end} · {filing.metrics.length} facts</span>
      </summary>
      <p className="mt-2 text-[11px] text-slate-400">{filing.basis} · Published {filing.published_on} · Not a live valuation</p>
      <div className="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-2">
        {filing.metrics.map((metric) => (
          <div key={metric.label} className="min-w-0 rounded-md bg-slate-900/60 p-2">
            <div className="text-[11px] text-slate-400 break-words">{metric.label}</div>
            <div className="font-mono font-semibold text-slate-200">{Number.isFinite(metric.value) ? number(metric.value) : 'Unavailable'} <span className="text-[10px] font-normal text-slate-400">{metric.unit}</span></div>
            {typeof metric.previous === 'number' && Number.isFinite(metric.previous) && <div className="text-[10px] text-slate-500">Year ago: {number(metric.previous)}</div>}
          </div>
        ))}
      </div>
      {filing.note && <p className="mt-2 text-[10px] text-slate-400">{filing.note}</p>}
      {safeUrl && <a href={safeUrl} target="_blank" rel="noopener noreferrer" className="mt-2 inline-block text-xs text-emerald-400 hover:underline">Original issuer filing</a>}
    </details>
  );
}
