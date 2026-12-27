import { useEffect, useRef, useState } from 'react';
import { fetchJson, API_BASE } from '../api/client';

type ReplayCheck = { at: string; underlying_close: number; direction: string | null; reason: string };
type ReplayStrategy = { strategy_id: string; name: string; revision?: number | string; parameters?: Record<string, number>; evaluation_status?: string; evaluation_reason?: string | null; evaluations: ReplayCheck[] };
type Replay = { status: string; reason: string; reason_code?: string; session_date: string; source: string; provider_requested?: boolean; expected_session_bars?: number; verified_session_bars?: number | null; required_warmup_bars?: number; verified_warmup_bars?: number | null; missing_session_slots_ist?: string[]; candles: { timestamp: string; close: number }[]; strategies: ReplayStrategy[] };
type Sessions = { status: string; reason: string; sessions: string[]; latest_completed_session?: string | null };

const readable = (value: string) => /^[A-Z0-9_]+$/.test(value) ? value.toLowerCase().replace(/_/g, ' ') : value;
const time = (value: string) => new Date(value).toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit' });

function CheckTable({checks}: {checks: ReplayCheck[]}) {
  return <div className="overflow-x-auto mt-2"><table className="w-full text-xs text-slate-300"><thead><tr><th className="text-left">Close (IST)</th><th>Index close</th><th>Direction</th><th className="text-left">Reason</th></tr></thead><tbody>{checks.map(v => <tr key={v.at} className="border-t border-slate-800"><td className="whitespace-nowrap">{time(v.at)}</td><td className="text-center">{v.underlying_close.toFixed(2)}</td><td className="text-center">{v.direction || 'No trigger'}</td><td className="py-1">{readable(v.reason)}</td></tr>)}</tbody></table></div>;
}

export function FnoHistoricalReplay({ showLatest, strategyId }: { showLatest: boolean; strategyId?: string }) {
  const [day, setDay] = useState('');
  const [sessions, setSessions] = useState<Sessions | null>(null);
  const [calendarError, setCalendarError] = useState('');
  const [data, setData] = useState<Replay | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const inFlight = useRef<AbortController | null>(null);
  const url = (date?: string) => { const params = new URLSearchParams(); if (date) params.set('day', date); if (strategyId) params.set('strategy_id', strategyId); const query = params.toString(); return API_BASE + '/fno/history' + (query ? '?' + query : ''); };
  useEffect(() => {
    const abort = new AbortController();
    fetchJson<Sessions>(API_BASE + '/fno/history/sessions', { signal: abort.signal }).then(result => {
      if (abort.signal.aborted) return;
      if (!Array.isArray(result.sessions)) throw new Error('Replay calendar unavailable.');
      setSessions(result);
      if (result.status !== 'READY') setCalendarError(result.reason);
    }).catch(() => { if (!abort.signal.aborted) setCalendarError('Replay calendar unavailable. Latest-session replay or a manual date can still be selected.'); });
    return () => abort.abort();
  }, []);
  useEffect(() => {
    if (!showLatest) return;
    const abort = new AbortController();
    fetchJson<Replay>(url(), { signal: abort.signal }).then(result => {
      if (!abort.signal.aborted && Array.isArray(result.candles) && Array.isArray(result.strategies)) setData(result);
    }).catch(() => { /* Explicit replay button can retry. */ });
    return () => abort.abort();
  }, [showLatest, strategyId]);
  useEffect(() => () => inFlight.current?.abort(), []);
  async function load() {
    if (inFlight.current) return;
    const abort = new AbortController();
    inFlight.current = abort;
    setBusy(true); setError(''); setData(null);
    try { const result = await fetchJson<Replay>(url(day), { signal: abort.signal }); if (abort.signal.aborted) return; if (!Array.isArray(result.candles) || !Array.isArray(result.strategies)) throw new Error('Invalid historical response'); setData(result); }
    catch (e) { if (!abort.signal.aborted) setError(e instanceof Error ? e.message : 'Historical data unavailable'); }
    finally { if (!abort.signal.aborted) setBusy(false); if (inFlight.current === abort) inFlight.current = null; }
  }
  const chooseDay = (value: string) => { setDay(value); setError(''); setData(null); };
  return <section className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
    <h2 className="font-semibold text-white text-sm">Historical strategy replay</h2>
    <p className="text-xs text-slate-400">Replay one completed NSE session using real NIFTY 15-minute candles. Technical triggers only, not option fills, historical profit or a paper alert.</p>
    <div className="flex flex-wrap items-end gap-2">
      <label className="text-xs text-slate-400 min-w-0">Session {sessions?.sessions.length ? <select aria-label="Replay session" value={day} disabled={busy} onChange={e => chooseDay(e.target.value)} className="block mt-1 max-w-full min-h-[44px] rounded bg-slate-950 border border-slate-700 px-2 text-white"><option value="">Latest completed ({sessions.latest_completed_session})</option>{sessions.sessions.map(date => <option key={date} value={date}>{date}</option>)}</select> : <input aria-label="Replay session" type="date" value={day} disabled={busy} onChange={e => chooseDay(e.target.value)} className="block mt-1 max-w-full min-h-[44px] rounded bg-slate-950 border border-slate-700 px-2 text-white" />}</label>
      <button onClick={() => void load()} disabled={busy} className="min-h-[44px] px-3 py-2 rounded bg-indigo-600 text-white text-xs font-medium disabled:opacity-50">{busy ? 'Checking historical candles…' : day ? 'Replay selected session' : 'Replay latest session'}</button>
    </div>
    {calendarError ? <p className="text-xs text-amber-300">{calendarError}</p> : sessions && <p className="text-xs text-slate-400">Only completed regular sessions are listed. Candle availability is checked when you replay.</p>}
    {busy && <p role="status" className="text-xs text-slate-300">Reading saved strategy configuration and verified historical candles. No paper accounts are changed.</p>}
    {error && <div role="alert" className="rounded-lg border border-red-800 bg-red-950/30 p-3 text-sm text-red-300"><strong>Replay unavailable</strong><p className="mt-1 break-words">{error}</p></div>}
    {data && <div className="space-y-3">
      <div role={data.status==='READY'?'status':'alert'} className={'rounded-lg border p-3 text-sm '+(data.status==='READY'?'border-emerald-900 bg-emerald-950/20 text-emerald-200':'border-amber-800 bg-amber-950/30 text-amber-200')}>
        <strong>{data.status==='READY'?'Replay ready':data.status==='PARTIAL'?'Partial replay':data.status==='MARKET_CLOSED'?'Market closed':'Replay unavailable'}</strong>
        <p className="mt-1 text-xs">{data.session_date} | {data.source}</p><p className="mt-1">{data.reason}</p>
        {data.provider_requested===false && <p className="mt-1 text-xs">No historical provider request was made.</p>}
      </div>
      {data.verified_session_bars != null && <p className="text-xs text-slate-300">Verified completed candles: {data.verified_session_bars} / {data.expected_session_bars ?? 25}{data.required_warmup_bars ? ` • Trend warm-up: ${data.verified_warmup_bars ?? 0} / ${data.required_warmup_bars}` : ''}</p>}
      {!!data.missing_session_slots_ist?.length && <p className="text-xs break-words text-amber-300">Missing candle starts (IST): {data.missing_session_slots_ist.join(', ')}</p>}
      {data.candles.length > 0 && <p className="text-xs text-slate-400">Actual session: {data.candles.length} completed bars; first close {data.candles[0].close.toFixed(2)}; last close {data.candles[data.candles.length - 1].close.toFixed(2)}.</p>}
      {data.strategies.map(s => {
        const triggers = s.evaluations.filter(v => v.direction);
        return <article key={s.strategy_id} className="min-w-0 rounded-lg border border-slate-700 p-3"><h3 className="text-sm text-white font-semibold">{s.name}{s.revision == null ? '' : ' • Revision ' + s.revision}</h3>{s.parameters && <p className="text-xs text-slate-400 break-words">{Object.entries(s.parameters).map(([key,value]) => key + ': ' + value).join(' • ')}</p>}
          {s.evaluation_status==='DATA_UNAVAILABLE'? <p className="mt-2 text-xs text-amber-300">Evaluation unavailable: {s.evaluation_reason}</p>:<><p className="mt-2 text-xs text-slate-300">{s.evaluations.length} historical checks · {triggers.length} technical triggers</p>{triggers.length>0?<CheckTable checks={triggers}/>:<p className="text-xs text-slate-400 mt-2">{s.evaluations.length ? 'No technical triggers in this session. The evaluated rule did not qualify.' : 'No checks were available for this strategy.'}</p>}{s.evaluations.length>0&&<details className="mt-3 text-xs text-slate-300"><summary className="cursor-pointer font-medium text-indigo-300">View all {s.evaluations.length} completed-candle checks</summary><CheckTable checks={s.evaluations}/></details>}</>}
        </article>;
      })}
    </div>}
  </section>;
}
