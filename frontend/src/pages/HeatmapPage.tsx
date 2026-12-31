import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertCircle, BookOpen, LayoutGrid, RefreshCw, Search, SlidersHorizontal, X } from 'lucide-react';
import { API_BASE, apiFetch } from '../api/client';
import { ChartModal } from '../components/ChartModal';
import { StockLogo } from '../components/StockLogo';
import { FundamentalReport } from '../components/FundamentalReport';
import { TradingViewStockHeatmap } from '../components/TradingViewStockHeatmap';
import { isTabVisible, isMarketOpenClient } from '../utils/polling';

type Market = 'IN' | 'US';
type HeatmapView = 'NSE' | 'BSE' | 'US';
interface StockHeatmapItem {
  symbol: string; name: string; sector: string; industry?: string;
  price: number | null; change: number | null; change_pct: number | null; volume: number | null;
  freshness: string; is_realtime: boolean; quote_source?: string | null; exchange_ts?: string | null;
  data_session?: string | null; observation_type?: 'DAILY_CLOSE' | 'STORED_QUOTE' | null;
}
interface SectorGroup {
  name: string; count: number; known_changes: number; average_change_pct: number | null;
  stocks: StockHeatmapItem[];
}
interface HeatmapResponse {
  market: Market; timestamp: string; market_session_open?: boolean; total_stocks: number; advancing: number; declining: number;
  unchanged: number; unavailable: number; known_changes: number; fresh_changes: number; sectors: SectorGroup[];
  snapshot_session?: string | null; snapshot_kind?: 'MARKET_QUOTES' | 'COMPLETED_SESSION_HISTORY';
}
interface HeatmapPageProps { currentMarket: Market; onMarketChange?: (market: Market) => void }
const sectorLabel = (name: string) => !name.trim() || name.trim().toLowerCase() === 'general' ? 'Unclassified' : name;
const fmtPct = (pct: number | null | undefined) => pct == null ? 'Unavailable' : `${pct > 0 ? '+' : ''}${pct.toFixed(2)}%`;
// Equal-area tiles: color intensity follows the reported percent move, never
// market cap (the native feed does not provide a validated market-cap weight).
function tileStyle(pct: number | null) {
  if (pct == null) return 'bg-slate-900 border-dashed border-slate-600 text-slate-400';
  if (pct >= 3) return 'bg-emerald-700 border-emerald-500 text-emerald-50';
  if (pct >= 1) return 'bg-emerald-800 border-emerald-700 text-emerald-50';
  if (pct > .05) return 'bg-emerald-950/80 border-emerald-800/80 text-emerald-100';
  if (pct <= -3) return 'bg-rose-700 border-rose-500 text-rose-50';
  if (pct <= -1) return 'bg-rose-800 border-rose-700 text-rose-50';
  if (pct < -.05) return 'bg-rose-950/80 border-rose-800/80 text-rose-100';
  return 'bg-slate-800/80 border-slate-700 text-slate-200';
}
// Pair adjacent smaller sectors on wide screens; a populous or unpaired
// sector takes the entire row. This preserves the data's DOM/keyboard order
// without leaving an empty half-row when a filter hides other sectors.
function fullWidthSectors(sectors: SectorGroup[]) {
  const full = new Set<string>();
  for (let i = 0; i < sectors.length;) {
    const current = sectors[i], next = sectors[i + 1];
    if (current.stocks.length >= 12 || !next || next.stocks.length >= 12) {
      full.add(current.name);
      i += 1;
    } else {
      i += 2;
    }
  }
  return full;
}
function HeatmapWorkspace({ market, view, onViewChange }: { market: Market; view: HeatmapView; onViewChange: (view: HeatmapView) => void }) {
  const [data, setData] = useState<HeatmapResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [sectorFilter, setSectorFilter] = useState('ALL');
  const [showUnavailable, setShowUnavailable] = useState(false);
  const [unavailableLimit, setUnavailableLimit] = useState(240);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [sort, setSort] = useState<'ACTIVITY'|'DESC'|'ASC'>('ACTIVITY');
  const [auto, setAuto] = useState(true);
  const [chart, setChart] = useState<string | null>(null);
  const [fundamental, setFundamental] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  const refresh = useCallback(async (silent = false) => {
    if (silent && request.current) return;
    request.current?.abort();
    const controller = new AbortController(); request.current = controller;
    if (!silent) setLoading(true);
    const timer = window.setTimeout(() => {
      if (request.current !== controller) return;
      request.current = null;
      controller.abort();
      setError('Market data request timed out. Retry to load the latest available snapshot.');
      setLoading(false);
    }, 15_000);
    try {
      const response = await apiFetch(`${API_BASE}/heatmap?market=${market}`, { signal: controller.signal });
      if (!response.ok) throw new Error(`Quote request failed (${response.status})`);
      const next: HeatmapResponse = await response.json();
      if (next.market !== market || !Array.isArray(next.sectors)) throw new Error('Invalid market snapshot');
      if (!controller.signal.aborted && request.current === controller) { setData(next); setError(null); }
    } catch (err) {
      if (!controller.signal.aborted && request.current === controller) setError(err instanceof Error ? err.message : 'Could not refresh quotes');
    } finally {
      window.clearTimeout(timer);
      if (request.current === controller && !controller.signal.aborted) { request.current = null; setLoading(false); }
    }
  }, [market]);
  useEffect(() => { if(view==='BSE'){request.current?.abort();request.current=null;setLoading(false);return;} void refresh(); return () => { request.current?.abort(); request.current = null; }; }, [refresh,view]);
  useEffect(() => {
    if (!auto || view==='BSE') return;
    const poll = () => { if (isTabVisible() && isMarketOpenClient(market)) void refresh(true); };
    const timer = setInterval(poll, 60_000);
    document.addEventListener('visibilitychange', poll);
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', poll); };
  }, [auto, market, refresh, view]);
  const shown = useMemo(() => (data?.sectors ?? []).filter(s => sectorFilter === 'ALL' || s.name === sectorFilter).map(s => ({...s, stocks: s.stocks.filter(st => `${st.symbol} ${st.name}`.toLowerCase().includes(query.trim().toLowerCase())).sort((a,b) => {
    if (a.change_pct == null) return b.change_pct == null ? 0 : 1;
    if (b.change_pct == null) return -1;
    return sort === 'ASC' ? a.change_pct-b.change_pct : sort === 'DESC' ? b.change_pct-a.change_pct : Math.abs(b.change_pct)-Math.abs(a.change_pct);
  })})).filter(s => s.stocks.length), [data, query, sectorFilter, sort]);
  // Prioritize comparable moves. Unknown moves stay searchable and can be
  // revealed explicitly; mounting thousands of placeholders obscures the data.
  const includeUnavailable = showUnavailable || Boolean(query.trim());
  const missingMatches = shown.reduce((n,s)=>n+s.stocks.filter(st=>st.change_pct==null).length,0);
  const visible = useMemo(() => {
    let remaining = unavailableLimit;
    return shown.map(s => ({...s, stocks: s.stocks.filter(st => st.change_pct != null || (includeUnavailable && remaining-- > 0))})).filter(s => s.stocks.length);
  }, [shown, unavailableLimit, includeUnavailable]);
  const fullWidth = useMemo(() => fullWidthSectors(visible), [visible]);
  const hiddenCount = shown.reduce((n,s)=>n+s.stocks.length,0) - visible.reduce((n,s)=>n+s.stocks.length,0);
  const known = data?.known_changes ?? 0;
  const fresh = data?.fresh_changes ?? 0;
  const unavailable = data?.unavailable ?? 0;
  const label = market === 'IN' ? 'India (NSE)' : 'United States';
  const snapshot = data?.timestamp ? new Date(data.timestamp).toLocaleString() : null;
  const marketClosed = data?.market_session_open === false;
  const historical = data?.snapshot_kind === 'COMPLETED_SESSION_HISTORY';
  const percent = (n: number) => known > 0 ? `${(n/known*100).toFixed(0)}%` : '—';
  return <div className="flex w-full min-w-0 flex-col gap-3 pb-8">
    <header className="rounded-xl border border-slate-800 bg-slate-900 px-3 py-2 sm:px-4 flex flex-wrap items-center justify-between gap-1.5 sm:gap-2">
      <div className="min-w-0 flex-1"><h1 className="flex items-center gap-1.5 font-bold text-sm sm:text-lg text-white"><LayoutGrid className="w-4 h-4 sm:w-5 sm:h-5 shrink-0 text-emerald-400"/> Market Sector Heatmap</h1><p className="hidden sm:block text-xs text-slate-400 mt-0.5">NSE broker-data sector map, BSE Sensex and US market-cap references. Market-data source is labelled.</p></div>
      <div className="order-last w-full sm:order-none sm:w-auto grid grid-cols-3 sm:flex items-center gap-1">
        {(['NSE','BSE','US'] as const).map(m => <button key={m} onClick={()=>onViewChange(m)} aria-pressed={view===m} className={`px-2 sm:px-3 py-1.5 min-h-[44px] rounded-lg text-xs font-medium border ${view===m?'bg-indigo-600 text-white border-indigo-500':'bg-slate-800 text-slate-300 border-slate-700'}`}>{m==='NSE'?'India (NSE)':m==='BSE'?'BSE Sensex':'United States'}</button>)}
      </div>
      {view!=='BSE'&&<div className="flex shrink-0 items-center gap-1">
        <button className="px-2 sm:px-3 py-1.5 min-h-[44px] rounded-lg border border-slate-700 text-[11px] sm:text-xs text-slate-200" onClick={()=>setAuto(v=>!v)} aria-pressed={auto} aria-label={auto?'Auto refresh (60s)':'Auto refresh paused'} title={auto?'Auto refresh (60s)':'Auto refresh paused'}><span className="sm:hidden">{auto?'Auto on':'Auto off'}</span><span className="hidden sm:inline">{auto?'Auto refresh (60s)':'Auto refresh paused'}</span></button>
        <button className="min-h-[44px] min-w-[44px] flex items-center justify-center rounded-lg border border-slate-700 text-slate-300" aria-label="Refresh heatmap" onClick={()=>void refresh()} disabled={loading}><RefreshCw className={`w-4 h-4 ${loading?'animate-spin':''}`}/></button>
      </div>}
    </header>
    {view==='BSE'&&<TradingViewStockHeatmap market="IN" height={650}/>}
    {view==='US'&&<TradingViewStockHeatmap market="US" height={650}/>}
    {view!=='BSE'&&<>
    {error && <div role="alert" className="flex flex-wrap items-center justify-between gap-2 p-3 rounded-xl border border-amber-900 bg-amber-950/30 text-amber-200 text-xs"><span><AlertCircle className="inline w-4 h-4 mr-2"/>{data?'Refresh failed. Displaying previous snapshot, not current quotes.':'Market data unavailable.'} {error}</span><button className="px-3 py-2 rounded-lg border border-amber-800" onClick={()=>void refresh()}>Retry</button></div>}
    <section aria-label="Market breadth" className="px-3 py-2 sm:px-4 rounded-xl border border-slate-800 bg-slate-900 space-y-1.5">
      <div className="flex flex-wrap gap-2 items-center justify-between"><h2 className="font-semibold text-sm text-white">{label} breadth</h2><span className="text-xs text-slate-400">{data?.snapshot_session ? `Completed session ${data.snapshot_session}${marketClosed ? ' · Market closed' : ' · Historical fallback, not live'}` : snapshot ? `Snapshot received ${snapshot}${marketClosed ? ' · Market closed' : ''}` : 'No snapshot yet'}</span></div>
      {data ? <><div className="flex gap-2 flex-wrap text-xs tabular-nums"><span className="text-emerald-300">{data.advancing} Advancing ({percent(data.advancing)})</span><span className="text-rose-300">{data.declining} Declining ({percent(data.declining)})</span><span className="text-slate-300">{data.unchanged} Unchanged</span><span className="text-amber-300">{unavailable} Unavailable</span></div><div className="text-xs text-slate-400"><p>{known} of {data.total_stocks} monitored stocks have reported or previous-close-derived day moves; {fresh} fresh realtime.</p><details className="mt-0.5"><summary className="cursor-pointer text-slate-400 hover:text-slate-200">Day-move coverage details</summary><p className="mt-1">{historical ? 'Day moves use matching stored close pairs for the last completed session only. Older prices and stored quotes without a comparable previous close have no day move.' : 'Percentages and sector averages use only known moves, including delayed or stale observations. Not a live-universe guarantee.'}</p></details></div></> : <p className="text-xs text-slate-400">{loading?'Loading monitored market data…':'Unavailable (no advancing/declining counts inferred).'}</p>}
    </section>
    <div className="grid grid-cols-[minmax(0,1fr)_auto] sm:grid-cols-[minmax(0,1fr)_auto_auto] gap-1.5">
      <label className="flex items-center gap-2 min-w-0 rounded-lg border border-slate-700 px-3 bg-slate-900"><Search className="w-4 h-4 text-slate-500"/><input aria-label="Search stocks" placeholder="Search stocks" value={query} onChange={e=>setQuery(e.target.value)} className="w-full min-w-0 bg-transparent py-2.5 text-sm text-white outline-none"/></label>
      <button type="button" aria-label={filtersOpen?'Hide heatmap filters':'Show heatmap filters'} aria-expanded={filtersOpen} aria-controls="heatmap-filters" className="sm:hidden min-h-[44px] rounded-lg border border-slate-700 text-xs px-2 flex items-center gap-1 text-slate-200" onClick={()=>setFiltersOpen(v=>!v)}><SlidersHorizontal className="w-4 h-4"/> Filters{sectorFilter!=='ALL'||sort!=='ACTIVITY'?' •':''}</button>
      <div id="heatmap-filters" className={`col-span-2 grid grid-cols-2 gap-1.5 sm:contents ${filtersOpen?'':'hidden'}`}>
        <select aria-label="Sector" value={sectorFilter} onChange={e=>setSectorFilter(e.target.value)} className="min-w-0 max-w-full min-h-[44px] rounded-lg border border-slate-700 bg-slate-900 px-2 sm:px-3 py-2 text-xs sm:text-sm text-white"><option value="ALL">All sectors</option>{data?.sectors.map(s=><option key={s.name} value={s.name}>{sectorLabel(s.name)}</option>)}</select>
        <select aria-label="Sort day move" value={sort} onChange={e=>setSort(e.target.value as typeof sort)} className="min-w-0 max-w-full min-h-[44px] rounded-lg border border-slate-700 bg-slate-900 px-2 sm:px-3 py-2 text-xs sm:text-sm text-white"><option value="ACTIVITY">Absolute move</option><option value="DESC">Gainers first</option><option value="ASC">Losers first</option></select>
      </div>
    </div>
    {data && missingMatches > 0 && <div className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900 px-2 sm:px-3 py-1 text-[11px] sm:text-xs text-slate-400"><p className="min-w-0 flex-1">{query.trim() ? 'Search includes unavailable day moves.' : showUnavailable ? 'Showing available and unavailable day moves.' : `Showing comparable day moves only. ${missingMatches.toLocaleString()} unavailable moves are hidden.`}</p>{!query.trim() && <button type="button" aria-pressed={showUnavailable} className="shrink-0 min-h-[44px] rounded-lg border border-slate-700 px-2 sm:px-3 py-1.5 text-slate-200" onClick={()=>{setShowUnavailable(v=>!v);setUnavailableLimit(240);}}>{showUnavailable?'Hide unavailable':`Show unavailable (${missingMatches.toLocaleString()})`}</button>}</div>}
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-400" aria-label="Heatmap legend">
      <span className="flex items-center gap-1"><span aria-hidden="true" className="h-2.5 w-2.5 rounded-sm bg-rose-700"/> Declining</span>
      <span className="flex items-center gap-1"><span aria-hidden="true" className="h-2.5 w-2.5 rounded-sm bg-slate-700"/> Unchanged</span>
      <span className="flex items-center gap-1"><span aria-hidden="true" className="h-2.5 w-2.5 rounded-sm bg-emerald-700"/> Advancing</span>
      <span className="flex items-center gap-1"><span aria-hidden="true" className="h-2.5 w-2.5 rounded-sm border border-dashed border-slate-500"/> Unavailable</span>
      <span className="text-slate-500">Stronger color = larger day move · Equal-area tiles</span>
    </div>
    <div aria-label={market==='IN'?'NSE visual sector heatmap':'US broker-data sector heatmap'} className="grid w-full min-w-0 grid-cols-1 xl:grid-cols-2 gap-2">
      {visible.map(s=><section key={s.name} aria-label={sectorLabel(s.name)} className={`min-w-0 rounded-lg border border-slate-800 bg-slate-900 overflow-hidden ${fullWidth.has(s.name)?'xl:col-span-2':''}`}>
        <header className="flex flex-wrap justify-between items-center gap-x-3 gap-y-1 px-3 py-2 border-b border-slate-800">
          <h3 className="font-semibold text-sm text-white">{sectorLabel(s.name)}</h3>
          <span className="text-xs text-slate-300">Sector avg: {fmtPct(s.average_change_pct)} · {s.known_changes}/{s.count} known</span>
        </header>
        <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,8.75rem),1fr))] auto-rows-fr gap-[2px] p-[2px] bg-slate-950/80">
          {s.stocks.map(st=><article key={st.symbol} className={`relative min-w-0 rounded-[3px] border px-2 py-1.5 flex flex-col justify-center gap-0.5 ${tileStyle(st.change_pct)}`}>
            <div className="flex min-w-0 items-center justify-between gap-1">
              <button className="flex min-w-0 items-center gap-1 text-left font-semibold text-xs sm:text-sm hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/70" title={`${st.symbol} · ${st.name}`} onClick={()=>setChart(st.symbol)} aria-label={`Open chart ${st.symbol}`}><StockLogo symbol={st.symbol} market={market} exchange={view==='NSE'?'NSE':undefined} size={24}/><span className="min-w-0 truncate">{st.symbol}</span></button>
              <button type="button" title={`Fundamentals: ${st.name}`} aria-label={`Fundamentals ${st.symbol}`} onClick={()=>setFundamental(st.symbol)} className="shrink-0 rounded p-1 hover:bg-white/10 focus-visible:ring-2 focus-visible:ring-white/70"><BookOpen className="w-3.5 h-3.5"/></button>
            </div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-1 gap-y-0.5 font-mono leading-tight">
              <strong className="text-sm sm:text-base tabular-nums">{fmtPct(st.change_pct)}</strong>
              <span className="text-[11px] tabular-nums">{st.price==null?'-':`${market==='IN'?'₹':'$'}${st.price.toFixed(2)}`}</span>
            </div>
            <div className="text-[10px] leading-tight break-words">{error?'Previous snapshot':historical&&st.price!=null?st.observation_type==='STORED_QUOTE'?'Stored quote (historical)':'Completed-session close':marketClosed&&st.price!=null?'MARKET CLOSED':st.freshness??'UNAVAILABLE'}{st.quote_source?` · ${st.quote_source}`:''}</div>
            {st.data_session && <time className="text-[10px] text-slate-300 leading-tight" dateTime={st.data_session}>{st.data_session}</time>}
            {st.exchange_ts && <time className="text-[10px] text-slate-300 leading-tight" dateTime={st.exchange_ts}>{new Date(st.exchange_ts).toLocaleString()}</time>}
          </article>)}
        </div>
      </section>)}
    </div>
    {includeUnavailable && hiddenCount > 0 && <div className="flex justify-center"><button className="min-h-[44px] rounded-xl border border-slate-700 px-4 py-2 text-sm text-slate-300" onClick={()=>setUnavailableLimit(n=>n+240)}>Show more unavailable stocks ({hiddenCount} remaining)</button></div>}
    {data && shown.length>0 && !visible.length && <p className="rounded-xl border border-slate-800 p-6 text-center text-sm text-slate-400">No comparable day movements are available for these stocks. Use the unavailable toggle or search by symbol to inspect recorded prices.</p>}
    {data && !shown.length && <p className="rounded-xl border border-slate-800 p-6 text-center text-sm text-slate-400">{data.total_stocks?'No stocks match the filters.':'No monitored constituents are available.'}</p>}
    <p className="text-xs text-slate-500">Native equal-size tiles represent reported day moves for monitored constituents, not market-cap weighting. Unclassified means no verified sector is available. TradingView does not currently offer the NSE Nifty benchmark in its embedded stock heatmap.</p>
    </>}

    {fundamental && <div className="fixed inset-0 z-50 flex items-center justify-center p-3 bg-black/80"><div className="relative w-full max-w-4xl max-h-[90vh] overflow-y-auto rounded-xl bg-slate-900 p-4 border border-slate-800"><button aria-label="Close fundamentals" onClick={()=>setFundamental(null)} className="absolute top-4 right-4 p-2"><X className="w-4 h-4"/></button><FundamentalReport symbol={fundamental} market={market}/></div></div>}
    {chart && <ChartModal isOpen onClose={()=>setChart(null)} symbol={chart} market={market} logoExchange={view==='NSE'?'NSE':undefined}/>}
  </div>;
}
export function HeatmapPage({currentMarket,onMarketChange}:HeatmapPageProps) {
  const [localMarket,setLocalMarket]=useState(currentMarket);
  const [view,setView]=useState<HeatmapView>(currentMarket==='US'?'US':'NSE');
  useEffect(()=>{setLocalMarket(currentMarket);setView(previous=>currentMarket==='US'?'US':previous==='BSE'?'BSE':'NSE');},[currentMarket]);
  const market=onMarketChange?currentMarket:localMarket;
  const selectView=(next:HeatmapView)=>{setView(next);(onMarketChange??setLocalMarket)(next==='US'?'US':'IN')};
  return <HeatmapWorkspace key={market} market={market} view={view} onViewChange={selectView}/>;
}
