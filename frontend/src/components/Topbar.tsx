import React, { useEffect, useId, useRef, useState } from 'react';
import { Activity, Bell, ChevronDown, Ellipsis, Menu, LockKeyhole, RefreshCw, Search, Star, X } from 'lucide-react';
import { RegimeResult } from '../types';
import { finiteQuoteNumber, quoteNumber, readDisplayQuote } from './Sidebar';
import { useVisibleQuoteForSymbol, useVisibleQuoteTargets } from '../hooks/useVisibleQuotes';
import { BrandMark } from './BrandIdentity';

export interface WorkspaceTab {
  id: string;
  label: string;
  to?: string;
  symbol?: string;
  market?: 'IN' | 'US';
  logoExchange?: string | null;
  closable?: boolean;
}

interface TopbarProps {
  currentMarket: 'IN' | 'US';
  onMarketChange: (m: 'IN' | 'US') => void;
  regime?: RegimeResult | null;
  isStreaming: boolean;
  onRefresh?: () => void;
  isRefreshing?: boolean;
  onOpenSearch?: () => void;
  onOpenCustomAlerts?: () => void;
  onToggleMobileMenu?: () => void;
  isMobileMenuOpen?: boolean;
  activeTabs: WorkspaceTab[];
  activeTabId: string;
  onSelectTab: (tabId: string) => void;
  onCloseTab: (tabId: string) => void;
  onLockWorkspace?: () => void;
}

const focus = 'focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400';
const iconButton = 'min-w-[44px] min-h-[44px] lg:min-w-[36px] lg:min-h-[36px] inline-flex shrink-0 items-center justify-center rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 disabled:opacity-50 '+focus;

function CountryFlag({market}:{market:'IN'|'US'}) {
  // Inline SVGs work on Windows as well as platforms with flag emoji support.
  if(market==='IN') return <svg aria-hidden="true" viewBox="0 0 30 20" className="h-[14px] w-[21px] shrink-0 rounded-sm border border-white/10"><path fill="#FF9933" d="M0 0h30v7H0z"/><path fill="#fff" d="M0 7h30v6H0z"/><path fill="#138808" d="M0 13h30v7H0z"/><circle cx="15" cy="10" r="2.5" stroke="#000080" strokeWidth=".65" fill="none"/><circle cx="15" cy="10" r=".55" fill="#000080"/><path d="M15 7.5v5M12.5 10h5M13.2 8.2l3.6 3.6m0-3.6-3.6 3.6" stroke="#000080" strokeWidth=".35"/></svg>;
  return <svg aria-hidden="true" viewBox="0 0 30 20" className="h-[14px] w-[21px] shrink-0 rounded-sm border border-white/10"><path fill="#fff" d="M0 0h30v20H0z"/><path stroke="#B22234" strokeWidth="1.54" d="M0 .77h30M0 3.85h30M0 6.92h30M0 10h30M0 13.08h30M0 16.15h30M0 19.23h30"/><path fill="#3C3B6E" d="M0 0h12v10.77H0z"/><path stroke="#fff" strokeWidth=".9" strokeLinecap="round" strokeDasharray="0 1.7" d="M1 1.2h10M1.85 2.9h9M1 4.6h10M1.85 6.3h9M1 8h10M1.85 9.7h9"/></svg>;
}

const regimeTone=(status?:string)=>status==='BULLISH'?'text-emerald-400':status==='CAUTION'?'text-amber-300':status==='WEAK'?'text-rose-400':'text-slate-400';
const quoteTone=(status:string)=>status==='FRESH'?'text-emerald-400':status==='MARKET CLOSED'?'text-slate-300':status==='STALE'||status==='DELAYED'?'text-amber-300':'text-slate-400';

export const Topbar: React.FC<TopbarProps> = ({
  currentMarket,onMarketChange,regime,isStreaming,onRefresh,isRefreshing=false,onOpenSearch,onOpenCustomAlerts,
  onToggleMobileMenu,isMobileMenuOpen=false,activeTabs,activeTabId,onSelectTab,onCloseTab,onLockWorkspace,
}) => {
  const tabsRef=useRef<HTMLDivElement>(null);
  const headerRef=useRef<HTMLElement>(null);
  const statusRef=useRef<HTMLButtonElement>(null);
  const moreRef=useRef<HTMLButtonElement>(null);
  const [open,setOpen]=useState<'status'|'actions'|null>(null);
  const statusId=useId(), actionsId=useId();
  // Preserve the existing visible NIFTY50 header target (same symbol as core pulse) (priority 2, xl only).
  // Other widths may read an existing observation but never acquire another target.
  const quoteScope=useId();
  useVisibleQuoteTargets(quoteScope,currentMarket,'NIFTY50',2);
  const visible=useVisibleQuoteForSymbol('NIFTY50',currentMarket);
  const quote=readDisplayQuote(currentMarket==='IN'?visible.raw:undefined,'IN',visible.now,visible.failed);
  const selectedRegime=regime?.market===currentMarket?regime:null;
  const close=finiteQuoteNumber(selectedRegime?.last_close,true);
  const regimeStatus=selectedRegime?.status||'UNKNOWN';
  const statusClass=regimeTone(regimeStatus);
  const indexClose=selectedRegime?.index_symbol&&close!==null?`${selectedRegime.index_symbol.replace('^','')} last close: ${close.toLocaleString(currentMarket==='IN'?'en-IN':'en-US',{maximumFractionDigits:2})}`:'Index close unavailable';

  useEffect(()=>{
    const strip=tabsRef.current;
    if(!strip)return;
    const reveal=()=>{const active=strip.querySelector<HTMLElement>('[aria-pressed="true"]');if(!active)return;const outer=strip.getBoundingClientRect(),inner=(active.parentElement??active).getBoundingClientRect();if(inner.left<outer.left)strip.scrollLeft-=outer.left-inner.left;else if(inner.right>outer.right)strip.scrollLeft+=inner.right-outer.right;};
    reveal();
    const observer=typeof ResizeObserver!=='undefined'?new ResizeObserver(reveal):null;
    observer?.observe(strip);
    window.addEventListener('resize',reveal);
    return()=>{observer?.disconnect();window.removeEventListener('resize',reveal);};
  },[activeTabId,activeTabs.length,currentMarket]);
  useEffect(()=>setOpen(null),[activeTabId,currentMarket]);
  useEffect(()=>{
    if(!open)return;
    const closeOutside=(e:PointerEvent)=>{if(!headerRef.current?.contains(e.target as Node))setOpen(null);};
    const key=(e:KeyboardEvent)=>{if(e.key==='Escape'){e.preventDefault();setOpen(null);(open==='status'?statusRef:moreRef).current?.focus();}};
    document.addEventListener('pointerdown',closeOutside);document.addEventListener('keydown',key);
    return()=>{document.removeEventListener('pointerdown',closeOutside);document.removeEventListener('keydown',key);};
  },[open]);
  const runAction=(action?:()=>void)=>{if(open==='actions')moreRef.current?.focus();setOpen(null);action?.();};
  const actionItems=[
    ...(onOpenCustomAlerts?[{label:'Custom Price Alerts',icon:Bell,action:onOpenCustomAlerts,disabled:false}]:[]),
    ...(onRefresh?[{label:'Refresh market regime',icon:RefreshCw,action:onRefresh,disabled:isRefreshing}]:[]),
    ...(onLockWorkspace?[{label:'Lock workspace',icon:LockKeyhole,action:onLockWorkspace,disabled:false}]:[]),
  ];

  return <header ref={headerRef} className="sticky top-0 z-40 grid min-w-0 grid-cols-[auto_minmax(0,1fr)] items-center gap-x-1 gap-y-1 border-b border-slate-800 bg-slate-950/95 px-2 py-1.5 backdrop-blur lg:grid-cols-[minmax(0,1fr)_auto] lg:gap-x-2 lg:px-3">
    {onToggleMobileMenu&&<div className="col-start-1 row-start-1 flex shrink-0 items-center gap-0.5 lg:hidden"><button type="button" onClick={()=>{setOpen(null);onToggleMobileMenu();}} aria-label="Toggle Navigation Drawer" aria-expanded={isMobileMenuOpen} className={iconButton}><Menu className="h-5 w-5"/></button><BrandMark className="h-6 w-6"/><span className="hidden min-[390px]:inline text-xs font-extrabold tracking-tight text-slate-50" data-testid="nitiarc-mobile-wordmark" aria-hidden="true">Niti<span className="text-teal-300">Arc</span></span></div>}
    <div ref={tabsRef} aria-label="Open workspaces" className="col-span-2 row-start-2 flex min-w-0 items-center gap-1 overflow-x-auto overscroll-x-contain scrollbar-none border-t border-slate-800/70 pt-1 lg:col-span-1 lg:col-start-1 lg:row-start-1 lg:border-t-0 lg:pt-0">
      {activeTabs.map(tab=>{const active=activeTabId===tab.id;return <div key={tab.id} className={`flex shrink-0 items-center rounded-lg border ${active?'border-slate-700 bg-slate-800 text-white':'border-transparent text-slate-400 hover:bg-slate-900'}`}>
        <button type="button" onClick={()=>onSelectTab(tab.id)} aria-pressed={active} className={'flex min-h-[36px] items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 py-2 text-xs font-semibold '+focus}>{tab.id==='watchlist'&&<Star className="h-3 w-3 shrink-0 fill-amber-400 text-amber-400"/>}{tab.label}</button>
        {tab.closable&&<button type="button" aria-label={`Close ${tab.label} workspace`} onClick={()=>onCloseTab(tab.id)} className={'min-h-[36px] rounded-md p-2 hover:bg-slate-700 hover:text-rose-300 '+focus}><X className="h-3.5 w-3.5"/></button>}
      </div>})}
    </div>
    <div className="col-start-2 row-start-1 flex min-w-0 items-center justify-end gap-0.5 sm:gap-1 lg:gap-1.5">
      {onOpenSearch&&<button type="button" onClick={()=>runAction(onOpenSearch)} aria-label="Search stocks" title="Search stocks (Ctrl+K)" className={iconButton}><Search className="h-4 w-4"/></button>}
      <div role="group" aria-label="Market selector" className="flex shrink-0 items-center rounded-lg border border-slate-800 bg-slate-900 p-0.5">
        {(['IN','US'] as const).map(m=>{const name=m==='IN'?'India':'United States';return <button key={m} type="button" title={name} aria-label={name} aria-pressed={currentMarket===m} onClick={()=>onMarketChange(m)} className={`inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-md border lg:min-h-[32px] lg:min-w-[36px] ${focus} ${currentMarket===m?'border-indigo-600 bg-indigo-950/80 shadow-sm':'border-transparent hover:bg-slate-800'}`}><CountryFlag market={m}/><span className="sr-only">{name}</span></button>})}
      </div>
      <div className="shrink-0 lg:relative" data-testid="topbar-regime">
        <button ref={statusRef} type="button" aria-label={`Market status: ${regimeStatus}, benchmark regime${currentMarket==='IN'?', NIFTY '+quote.statusLabel:''}`} title="Benchmark regime and observed quote details" aria-expanded={open==='status'} aria-controls={statusId} onClick={()=>setOpen(open==='status'?null:'status')} className={iconButton+' gap-1 px-1.5 sm:px-2 '+statusClass}>
          <Activity className="h-4 w-4 shrink-0"/><span className="hidden sm:inline text-[11px] font-semibold">Benchmark: {regimeStatus}</span>
          {currentMarket==='IN'&&<span data-live-quote-scope={quoteScope} data-live-quote-symbol="NIFTY50" data-testid="observed-ltp-NIFTY" className={'hidden xl:inline-flex items-center gap-1 border-l border-slate-700 pl-1.5 text-[10px] font-medium '+quoteTone(quote.statusLabel)}><span className="h-1.5 w-1.5 rounded-full bg-current"/>{quote.statusLabel}</span>}
          <ChevronDown className="hidden sm:block h-3 w-3 text-slate-500"/>
        </button>
        <span className="sr-only">{indexClose}</span>
        {open==='status'&&<section id={statusId} aria-label="Market status details" className="absolute inset-x-2 top-full z-50 mt-1 max-w-[calc(100vw-1rem)] rounded-xl border border-slate-700 bg-slate-900 p-3 text-xs text-slate-300 shadow-xl lg:inset-x-auto lg:right-0 lg:w-72" >
          <h2 className="mb-2 text-sm font-semibold text-white">{currentMarket==='IN'?'India':'United States'} market</h2>
          <p className={'font-semibold '+statusClass}>Benchmark regime: {regimeStatus}</p><p className="mt-1 text-slate-400">{indexClose}</p><p className="mt-1 text-slate-400">Source: latest benchmark response. Benchmark session date not supplied; this is not a live quote or entry signal.</p>
          {selectedRegime?.detail&&<p className="mt-1 break-words text-slate-400">{selectedRegime.detail}</p>}
          {typeof selectedRegime?.allows_entries==='boolean'&&<p className="mt-2">Regime gate: {selectedRegime.allows_entries?'Allows entry review; other rules still apply':'Blocks new entries'}</p>}
          {currentMarket==='IN'&&<div className="mt-3 space-y-1 border-t border-slate-700 pt-2"><p className="text-slate-200">Nifty 50 observed LTP: {quote.price===null?'Unavailable':'₹'+quoteNumber(quote.price,'IN')}</p><p className={'font-semibold '+quoteTone(quote.statusLabel)}>{quote.statusLabel}</p>{quote.provider&&<p className="break-words text-slate-400">{quote.provider} · {quote.asOf}</p>}</div>}
          <p className="mt-2 text-slate-400">Workspace stream: {isStreaming?'connected':'not connected'} (not a guarantee of fresh quotes).</p>
        </section>}
      </div>
      <div className="hidden shrink-0 items-center gap-0.5 lg:flex">{actionItems.map(({label,icon:Icon,action,disabled})=><button key={label} type="button" onClick={()=>runAction(action)} disabled={disabled} aria-label={label} title={label} className={iconButton}><Icon className={'h-4 w-4 '+(label==='Refresh market regime'&&isRefreshing?'animate-spin text-indigo-400':label==='Custom Price Alerts'?'text-amber-400':'')}/></button>)}</div>
      {actionItems.length>0&&<div className="shrink-0 lg:hidden"><button ref={moreRef} type="button" aria-label="More workspace actions" aria-expanded={open==='actions'} aria-controls={actionsId} title="More workspace actions" className={iconButton} onClick={()=>setOpen(open==='actions'?null:'actions')}><Ellipsis className="h-5 w-5"/></button>{open==='actions'&&<section id={actionsId} aria-label="Workspace actions" className="absolute inset-x-2 top-full z-50 mt-1 max-w-[calc(100vw-1rem)] space-y-1 rounded-xl border border-slate-700 bg-slate-900 p-2 shadow-xl">{actionItems.map(({label,icon:Icon,action,disabled})=><button key={label} type="button" disabled={disabled} onClick={()=>runAction(action)} className={'flex min-h-[44px] w-full items-center gap-3 rounded-lg px-3 text-left text-sm text-slate-200 hover:bg-slate-800 disabled:opacity-50 '+focus}><Icon className={'h-4 w-4 shrink-0 '+(label==='Refresh market regime'&&isRefreshing?'animate-spin text-indigo-400':'')}/>{label}</button>)}</section>}</div>}
    </div>
  </header>;
};
