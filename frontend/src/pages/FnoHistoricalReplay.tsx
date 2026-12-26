import { useEffect, useState } from 'react';
import { fetchJson, API_BASE } from '../api/client';

type Replay = { status: string; reason: string; session_date: string; source: string; candles: { timestamp: string; close: number }[]; strategies: { strategy_id: string; name: string; revision?: number | string; parameters?: Record<string, number>; evaluations: { at: string; underlying_close: number; direction: string | null; reason: string }[] }[] };
export function FnoHistoricalReplay({ showLatest, strategyId }: { showLatest: boolean; strategyId?: string }) {
  const [day, setDay] = useState('');
  const [data, setData] = useState<Replay | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const url = (date?: string) => { const params = new URLSearchParams(); if (date) params.set('day', date); if (strategyId) params.set('strategy_id', strategyId); const query = params.toString(); return API_BASE + '/fno/history' + (query ? '?' + query : ''); };
  const time = (value: string) => new Date(value).toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit' });
  useEffect(() => {
    if (!showLatest) return;
    const abort = new AbortController();
    fetchJson<Replay>(url(), { signal: abort.signal }).then(result => {
      if (!abort.signal.aborted && Array.isArray(result.candles) && Array.isArray(result.strategies)) setData(result);
    }).catch(() => { /* Explicit replay button can retry; do not obscure market status. */ });
    return () => abort.abort();
  }, [showLatest, strategyId]);
  async function load() {
    setBusy(true); setError(''); setData(null);
    try { const result = await fetchJson<Replay>(url(day)); if (!Array.isArray(result.candles) || !Array.isArray(result.strategies)) throw new Error('Invalid historical response'); setData(result); }
    catch (e) { setError(e instanceof Error ? e.message : 'Historical data unavailable'); }
    finally { setBusy(false); }
  }
  return <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
    <h2 className="font-semibold text-white text-sm">Historical strategy replay</h2>
    <p className="text-xs text-slate-400">Real NIFTY 15-minute candles. Shows completed-candle technical triggers as they occurred, never a current Telegram alert or simulated option fill. Historical executable bid/ask is unavailable.</p>
    <div className="flex flex-wrap items-center gap-2"><label className="text-xs text-slate-400">Session <input type="date" value={day} onChange={e => setDay(e.target.value)} className="rounded bg-slate-950 border border-slate-700 p-2 text-white ml-2" /></label><button onClick={() => void load()} disabled={busy} className="px-3 py-2 rounded bg-indigo-600 text-white text-xs disabled:opacity-50">{busy ? 'Loading...' : day ? 'Replay selected session' : 'Replay latest session'}</button></div>
    {error && <p role="alert" className="text-xs text-red-300">{error}</p>}
    {data && <div className="space-y-3">
      <p role="status" className="text-xs text-slate-300">{data.session_date} | {data.source} | {data.status} | {data.reason}</p>
      {data.candles.length > 0 && <p className="text-xs text-slate-400">{data.candles.length} actual completed bars; first close {data.candles[0].close.toFixed(2)}; last close {data.candles[data.candles.length - 1].close.toFixed(2)}.</p>}
      {data.strategies.map(s => <article key={s.strategy_id} className="rounded-lg border border-slate-700 p-3"><h3 className="text-sm text-white font-semibold">{s.name}{s.revision == null ? "" : " · Revision " + s.revision}</h3>{s.parameters && <p className="text-xs text-slate-400">{Object.entries(s.parameters).map(([key,value]) => key + ": " + value).join(" · ")}</p>}<p className="text-xs text-slate-400">{s.evaluations.length} historical checks; {s.evaluations.filter(v => v.direction).length} technical triggers.</p><div className="overflow-x-auto mt-2"><table className="w-full text-xs text-slate-300"><thead><tr><th className="text-left">Close (IST)</th><th>Index close</th><th>Direction</th><th className="text-left">Reason</th></tr></thead><tbody>{s.evaluations.filter(v => v.direction).map(v => <tr key={v.at} className="border-t border-slate-800"><td>{time(v.at)}</td><td className="text-center">{v.underlying_close.toFixed(2)}</td><td className="text-center">{v.direction}</td><td>{v.reason}</td></tr>)}</tbody></table></div>{!s.evaluations.some(v => v.direction) && <p className="text-xs text-slate-400 mt-2">No technical triggers in this session.</p>}</article>)}
    </div>}
  </section>;
}
