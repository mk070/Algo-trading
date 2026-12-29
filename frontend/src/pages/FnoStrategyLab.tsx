import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, FlaskConical, Loader2, Plus, RefreshCw, Settings2 } from 'lucide-react';
import { API_BASE, fetchJson } from '../api/client';
import { FnoHistoricalReplay } from './FnoHistoricalReplay';
import { FnoResearchDraftEditor } from '../components/FnoResearchDraftEditor';

interface ParameterSpec { key: string; label: string; min: number; max: number; default: number; step?: number; description?: string }
interface Template { id: string; name: string; description: string; parameters: ParameterSpec[] }
interface Strategy {
  strategy_id: string;
  name: string;
  template: string;
  enabled: boolean;
  parameters: Record<string, number>;
  revision?: number | string;
  has_open_position?: boolean;
  has_pending_signal?: boolean;
  locked?: boolean;
  can_edit?: boolean;
  can_pause?: boolean;
  initial_capital?: number;
}
interface ResearchCandidate { strategy_id: string; name: string; kind: 'RESEARCH_ONLY'; revision?:number; parameters?:Record<string,number>; parameter_specs?:ParameterSpec[] }
interface Registry { strategies: Strategy[]; templates: Template[]; max_strategies?: number; research_candidates?: ResearchCandidate[] }
type Draft = { id?: string; name: string; template: string; parameters: Record<string, number> };
const number = (n: number) => n.toLocaleString('en-IN');
const paperCapital = '₹20,000';
const field = 'rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white w-full focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:opacity-50';
const primary = 'rounded-lg bg-emerald-700 px-3 py-2 font-semibold text-sm text-white hover:bg-emerald-600 disabled:opacity-50';
const secondary = 'rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-200 hover:bg-slate-800 disabled:opacity-40';
const endpoint = API_BASE + '/fno/lab/strategies';
const toDraft = (template: Template): Draft => ({ name: '', template: template.id, parameters: Object.fromEntries(template.parameters.map(p => [p.key, p.default])) });
const message = (err: unknown) => {
  const value = err instanceof Error ? err.message : 'The request could not be completed.';
  if (value === 'Not Found' || value.includes('404 Not Found')) return 'This backend does not expose the F&O strategy editor yet. Restart/update the local backend or use the deployed workspace after the release is live.';
  return value;
};
const body = (method: string, value: unknown) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) });
const locked = (strategy: Strategy) => Boolean(strategy.has_open_position || strategy.has_pending_signal || strategy.locked);

export function FnoStrategyLab() {
  const [registry, setRegistry] = useState<Registry | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [pendingToggle,setPendingToggle] = useState<string|null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [replayId, setReplayId] = useState('');
  const [replayRun, setReplayRun] = useState(0);
  const formRef = useRef<HTMLFormElement>(null);
  const replayRef = useRef<HTMLElement>(null);
  const formKey = draft ? draft.id || 'new' : null;
  useEffect(() => { if (formKey) { formRef.current?.scrollIntoView({ block: 'nearest' }); formRef.current?.querySelector('input')?.focus({ preventScroll: true }); } }, [formKey]);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true); setError('');
    try {
      const data = await fetchJson<Registry>(endpoint, { signal });
      if (!Array.isArray(data.strategies) || !Array.isArray(data.templates)) throw new Error('Invalid strategy registry response.');
      if (signal?.aborted) return;
      setRegistry(data);
      setReplayId(id => data.strategies.some(s => s.strategy_id === id) ? id : data.strategies[0]?.strategy_id || '');
    } catch (err) {
      if (!signal?.aborted) setError(message(err));
    } finally { if (!signal?.aborted) setLoading(false); }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const strategies = registry?.strategies || [];
  const templates = registry?.templates || [];
  const researchCandidates = registry?.research_candidates || [];
  const activeCount = strategies.filter(s => s.enabled).length;
  const atLimit = typeof registry?.max_strategies === "number" && strategies.length >= registry.max_strategies;
  const selectedTemplate = templates.find(t => t.id === draft?.template);
  const replayStrategy = strategies.find(s => s.strategy_id === replayId);
  const draftValid = !!draft && !!selectedTemplate && !!draft.name.trim() && selectedTemplate.parameters.every(p => {
    const value = draft.parameters[p.key];
    return Number.isInteger(value) && value >= p.min && value <= p.max;
  });

  async function save() {
    if (!draft || !draftValid) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const payload = { name: draft.name.trim(), parameters: draft.parameters };
      await (draft.id
        ? fetchJson(endpoint + '/' + encodeURIComponent(draft.id), body('PATCH', payload))
        : fetchJson(endpoint, body('POST', { ...payload, template: draft.template })));
      setNotice(draft.id ? 'Strategy configuration saved. Activate it when you are ready.' : 'New independent strategy created in paused state.');
      setDraft(null);
      setReplayRun(n => n + 1);
      await load();
    } catch (err) { setError(message(err)); }
    finally { setBusy(false); }
  }

  async function toggle(strategy: Strategy) {
    setPendingToggle(null);
    setBusy(true); setError(''); setNotice('');
    try {
      await fetchJson(API_BASE + '/fno/strategies/' + encodeURIComponent(strategy.strategy_id), body('PUT', { enabled: !strategy.enabled }));
      setNotice(strategy.enabled ? 'Strategy paused. Historical records are retained.' : 'Strategy activated for future paper evaluations only.');
      if (draft?.id === strategy.strategy_id) setDraft(null);
      await load();
    } catch (err) { setError(message(err)); }
    finally { setBusy(false); }
  }

  return <div className="space-y-5">
    <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 sm:p-5 space-y-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex gap-3 items-start">
          <Settings2 className="w-6 h-6 text-indigo-400 mt-0.5 shrink-0" />
          <div><h2 className="text-lg font-semibold text-white">F&O strategy management</h2>
            <p className="text-sm text-slate-400 mt-1 max-w-3xl">Create and modify reviewed NIFTY intraday research rules; test them against completed market candles, then activate the saved version for future paper signals.</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link to="/backtests?market=fno" className={secondary + ' flex items-center gap-2'}>Open backtests <ArrowRight className="w-4 h-4" /></Link>
          <Link to="/fno-signals" className={secondary + ' flex items-center gap-2'}>View paper signals <ArrowRight className="w-4 h-4" /></Link>
          <button onClick={() => void load()} disabled={loading || busy} className={secondary + ' flex items-center gap-2'}><RefreshCw className={'w-4 h-4 ' + (loading ? 'animate-spin' : '')} /> Refresh registry</button>
        </div>
      </header>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
        {[
          ['Registered strategies', registry ? String(strategies.length) : '—'],
          ['Active strategies', registry ? String(activeCount) : '—'],
          ['Paused strategies', registry ? String(strategies.length - activeCount) : '—'],
          ['Virtual capital per strategy', paperCapital],
        ].map(([k,v]) => <div key={k} className="rounded-lg bg-slate-950/50 border border-slate-800 p-3"><div className="text-xs text-slate-400">{k}</div><div className="mt-1 text-lg font-semibold text-white tabular-nums">{v}</div></div>)}
      </div>
      <p className="text-xs text-indigo-200">Signal research only. No broker execution, no real funds, no arbitrary executable code. Each variant retains its independent virtual account and recorded history.</p>
    </section>
    {error && <div role="alert" className="rounded-lg border border-red-800/60 bg-red-950/30 p-3 text-sm text-red-300">{error}</div>}
    {notice && <div role="status" className="rounded-lg border border-emerald-800/60 bg-emerald-950/30 p-3 text-sm text-emerald-300">{notice}</div>}
    {loading && !registry && <p className="text-sm text-slate-400 flex items-center gap-2"><Loader2 className="w-4 h-4 animate-spin" /> Loading strategy registry…</p>}
    {registry && <section aria-label="Strategy registry" className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 sm:p-5 space-y-3">
      <div className="flex flex-wrap justify-between items-center gap-3"><div><h3 className="font-semibold text-white">Configured strategies</h3><p className="text-xs text-slate-400 mt-1">Pause a strategy before editing. Open virtual positions and pending signals must settle first.{atLimit && " Strategy limit reached."}</p></div>
        <button className={primary + ' flex items-center gap-2'} disabled={busy || loading || !templates.length || atLimit} onClick={() => setDraft(toDraft(templates[0]))}><Plus className="w-4 h-4" /> Add strategy</button></div>
      {strategies.length === 0 && <p className="text-sm text-slate-500 p-3 border border-dashed border-slate-700 rounded-lg">No saved strategies yet. Choose a reviewed template to create one.</p>}
      <div className="space-y-2">
      {strategies.map(s => {
        const template = templates.find(t => t.id === s.template);
        const blocked = locked(s);
        return <article key={s.strategy_id} data-testid={'fno-lab-strategy-' + s.strategy_id} className="rounded-lg border border-slate-800 bg-slate-950/40 p-3 sm:p-4 space-y-3">
          <div className="flex flex-wrap justify-between items-start gap-2">
            <div><h4 className="text-sm font-semibold text-white">{s.name}</h4><p className="text-xs text-slate-400 mt-1">{template?.name || s.template}{s.revision == null ? '' : ' · Revision ' + s.revision}</p></div>
            <span className={'text-xs px-2 py-1 border rounded-md ' + (s.enabled ? 'border-emerald-700 bg-emerald-950/40 text-emerald-300' : 'border-slate-700 bg-slate-900 text-slate-300')}>{s.enabled ? 'Active' : 'Paused'}</span>
          </div>
          <div className="flex flex-wrap gap-2">
            {Object.entries(s.parameters || {}).map(([key,value]) => <span key={key} className="rounded bg-slate-900 border border-slate-800 px-2 py-1 text-xs text-slate-300">{template?.parameters.find(p => p.key === key)?.label || key}: <b className="text-white tabular-nums">{number(value)}</b></span>)}
          </div>
          {blocked && <p className="text-xs text-amber-300">An unresolved virtual position or pending observation locks configuration changes.</p>}
          <div className="flex gap-2 flex-wrap items-center">
            <FnoResearchDraftEditor strategyId={s.strategy_id} name={s.name} revision={s.revision} parameters={s.parameters} specs={template?.parameters??[]}/>
            <button className={secondary} disabled={busy || loading || blocked || s.enabled || s.can_edit === false} onClick={() => setDraft({ id: s.strategy_id, name: s.name, template: s.template, parameters: { ...s.parameters } })}>Edit strategy</button>
            <button className={s.enabled ? secondary : primary} disabled={busy || loading || blocked || (s.enabled && s.can_pause === false)} onClick={() => setPendingToggle(s.strategy_id)}>{s.enabled ? 'Pause strategy' : 'Activate strategy'}</button>
            <button className={secondary} disabled={busy} onClick={() => { setReplayId(s.strategy_id); setReplayRun(n => n + 1); replayRef.current?.scrollIntoView({ block: 'start' }); replayRef.current?.focus({ preventScroll: true }); }}>Select for replay</button>
          </div>
          {pendingToggle===s.strategy_id&&<div role="alert" className="rounded-lg border border-amber-800 bg-amber-950/30 p-3 space-y-2"><p className="text-sm text-amber-200">{s.enabled?'Pausing stops future paper evaluations for this rule.':'Activating adds this rule to future paper evaluations.'} Avoid changing a running observation cohort. Fine-tune a research draft instead unless you intentionally want to change the paper study.</p><div className="flex flex-wrap gap-2"><button className={secondary+' min-h-[44px]'} onClick={()=>setPendingToggle(null)}>Cancel change</button><button className={primary+' min-h-[44px]'} disabled={busy||loading||blocked||(s.enabled&&s.can_pause===false)} onClick={()=>void toggle(s)}>{s.enabled?'Confirm pause':'Confirm activation'}</button></div></div>}
        </article>;
      })}
      </div>
      {draft && selectedTemplate && <form ref={formRef} className="rounded-xl border border-indigo-700/60 bg-indigo-950/20 p-4 space-y-4" onSubmit={e => { e.preventDefault(); void save(); }}>
        <div className="flex items-center justify-between gap-3"><h3 className="text-white font-semibold">{draft.id ? 'Edit saved configuration' : 'Create a strategy variant'}</h3><button type="button" className="text-sm text-slate-300 hover:text-white" disabled={busy} onClick={() => setDraft(null)}>Cancel</button></div>
        <div className="grid sm:grid-cols-2 gap-3">
          <label className="block text-xs text-slate-300">Strategy name<input className={field + ' mt-1'} value={draft.name} maxLength={80} required onChange={e => setDraft({ ...draft, name: e.target.value })} disabled={busy} /></label>
          <label className="block text-xs text-slate-300">Reviewed template<select className={field + ' mt-1'} value={draft.template} disabled={busy || !!draft.id} onChange={e => { const t = templates.find(t => t.id === e.target.value); if (t) setDraft({ ...toDraft(t), name: draft.name }); }}>{templates.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}</select></label>
        </div>
        <p className="text-sm text-slate-400">{selectedTemplate.description}</p>
        <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {selectedTemplate.parameters.map(p => <label key={p.key} className="block text-xs text-slate-300">{p.label}<input className={field + ' mt-1'} type="number" min={p.min} max={p.max} step={p.step ?? 1} required value={Number.isFinite(draft.parameters[p.key]) ? draft.parameters[p.key] : ''} onChange={e => setDraft({ ...draft, parameters: { ...draft.parameters, [p.key]: e.target.valueAsNumber } })} disabled={busy} /><span className="text-[11px] text-slate-500 mt-1 block">{p.description || 'Allowed: ' + p.min + '–' + p.max + ' · default ' + p.default}</span></label>)}
        </div>
        <p className="text-xs text-slate-400">Changing a rule does not rewrite old observations or create an option fill. New variants start paused; each uses {paperCapital} virtual capital.</p>
        <button type="submit" className={primary} disabled={!draftValid || busy || loading}>{busy ? 'Saving…' : draft.id ? 'Save configuration' : 'Create paused strategy'}</button>
      </form>}
    </section>}
    {registry && researchCandidates.length > 0 && <section aria-label="Strategy Master research" className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 sm:p-5 space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3"><div><h3 className="font-semibold text-white">Strategy Master research candidates</h3><p className="mt-1 text-sm text-slate-400">Available for historical comparison, not registered for paper execution. Compare with configured strategies before considering promotion.</p></div><Link to="/backtests?market=fno" className={primary + ' inline-flex items-center gap-2 min-h-[44px]'}>Compare all F&amp;O strategies <ArrowRight className="w-4 h-4" /></Link></div>
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-2">
        {researchCandidates.map(s => <article key={s.strategy_id} className="rounded-lg border border-slate-800 bg-slate-950/50 p-3"><h4 className="text-sm font-semibold text-white">{s.name}</h4><span className="mt-2 inline-block rounded border border-amber-800 px-2 py-1 text-xs text-amber-300">Research only</span>{s.parameters&&<p className="mt-2 text-xs text-slate-400 break-words">{Object.entries(s.parameters).map(([key,v])=>`${s.parameter_specs?.find(p=>p.key===key)?.label??key}: ${v}`).join(' · ')}</p>}<div className="mt-3"><FnoResearchDraftEditor strategyId={s.strategy_id} name={s.name} revision={s.revision} parameters={s.parameters??{}} specs={s.parameter_specs??[]}/></div></article>)}
      </div>
    </section>}
    {registry && strategies.length > 0 && <section ref={replayRef} tabIndex={-1} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 sm:p-5 space-y-3">
      <div className="flex items-center gap-2"><FlaskConical className="w-5 h-5 text-indigo-400" /><h3 className="font-semibold text-white">Historical rule evaluation</h3></div>
      <label className="block text-xs text-slate-300 max-w-sm">Strategy to test<select className={field + ' mt-1'} value={replayId} onChange={e => setReplayId(e.target.value)}>{strategies.map(s => <option key={s.strategy_id} value={s.strategy_id}>{s.name}{s.revision == null ? '' : ' · Rev ' + s.revision}</option>)}</select></label>
      <p className="text-xs text-slate-400">Tests the saved configuration, including a paused variant, against real completed NIFTY candles. It is not option profitability or a trade.</p>
      {replayId && <FnoHistoricalReplay key={replayId + ':' + (replayStrategy?.revision ?? '') + ':' + replayRun} strategyId={replayId} showLatest={false} />}
    </section>}
  </div>;
}
