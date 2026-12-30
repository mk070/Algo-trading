import React, { useEffect, useRef, useState } from 'react';
import { ArrowDownRight, ArrowUpRight, ChevronRight, ExternalLink, LayoutGrid, RefreshCw, Table, TrendingUp } from 'lucide-react';
import { apiClient } from '../api/client';
import { TradingViewStockHeatmap } from './TradingViewStockHeatmap';
import { StockLogo } from './StockLogo';
import { isTabVisible, isMarketOpenClient } from '../utils/polling';
import { readDisplayQuote, quoteNumber, signedQuote, quoteTone } from './Sidebar';
import { useVisibleQuotes } from '../hooks/useVisibleQuotes';

interface MarketPulseWidgetProps {
  currentMarket: 'IN' | 'US';
  onMarketChange?: (market: 'IN' | 'US') => void;
  onOpenChart?: (symbol: string) => void;
  onSelectSymbol?: (symbol: string) => void;
}

export const MarketPulseWidget: React.FC<MarketPulseWidgetProps> = ({
  currentMarket,
  onMarketChange,
  onOpenChart,
  onSelectSymbol,
}) => {
  const [activeLeaderGroup, setActiveLeaderGroup] = useState<string>('group1');
  const [rightPanelView, setRightPanelView] = useState<'heatmap' | 'quotes'>('quotes');
  const [snapshot, setSnapshot] = useState<{ market: 'IN' | 'US'; quotes: Record<string, any>; failed: boolean } | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [clock, setClock] = useState(Date.now());
  const requestSerial = useRef(0);
  const mounted = useRef(true);

  const handleStockClick = (sym: string) => {
    if (onOpenChart) onOpenChart(sym);
    else if (onSelectSymbol) onSelectSymbol(sym);
  };

  const inPulse = [
    { name: 'SENSEX', ticker: 'SENSEX' },
    { name: 'Nifty 50', ticker: 'NIFTY50' },
    { name: 'RELIANCE', ticker: 'RELIANCE' },
    { name: 'TCS', ticker: 'TCS' },
  ];
  const usPulse = [
    { name: 'S&P 500', ticker: 'SPY' },
    { name: 'Nasdaq 100', ticker: 'QQQ' },
    { name: 'Dow 30', ticker: 'DIA' },
    { name: 'Russell 2000', ticker: 'IWM' },
  ];
  const inSectors = [
    { sector: 'BANKS', group: 'group1', stocks: [
      { name: 'HDFC Bank', symbol: 'HDFCBANK' }, { name: 'ICICI Bank', symbol: 'ICICIBANK' },
      { name: 'State Bank of India', symbol: 'SBIN' }, { name: 'Kotak Mahindra', symbol: 'KOTAKBANK' },
      { name: 'Axis Bank', symbol: 'AXISBANK' },
    ] },
    { sector: 'TECHNOLOGY', group: 'group2', stocks: [
      { name: 'TCS', symbol: 'TCS' }, { name: 'Infosys', symbol: 'INFY' }, { name: 'Wipro', symbol: 'WIPRO' },
      { name: 'HCLTech', symbol: 'HCLTECH' }, { name: 'Tech Mahindra', symbol: 'TECHM' },
    ] },
    { sector: 'INDUSTRY', group: 'group3', stocks: [{ name: 'Reliance Industries', symbol: 'RELIANCE' }] },
  ];
  const usSectors = [
    { sector: 'TECHNOLOGY', group: 'group2', stocks: [
      { name: 'Apple Inc', symbol: 'AAPL' }, { name: 'NVIDIA Corp', symbol: 'NVDA' },
      { name: 'Microsoft Corp', symbol: 'MSFT' }, { name: 'Broadcom Inc', symbol: 'AVGO' },
    ] },
    { sector: 'FINANCIAL', group: 'group1', stocks: [
      { name: 'JPMorgan Chase', symbol: 'JPM' }, { name: 'Berkshire Hathaway', symbol: 'BRK.B' },
    ] },
  ];
  const pulseUniverse = currentMarket === 'IN' ? inPulse : usPulse;
  const sectorUniverse = currentMarket === 'IN' ? inSectors : usSectors;
  const symbols = Array.from(new Set([...pulseUniverse.map(p => p.ticker), ...sectorUniverse.flatMap(sec => sec.stocks.map(s => s.symbol))]));

  const visible = useVisibleQuotes('pulse', currentMarket, currentMarket + ':' + rightPanelView + ':' + activeLeaderGroup, 3);
  const inFlightMarket = useRef<string | null>(null);
  const fetchLiveMarketData = async (isSilent = false) => {
    if (currentMarket === "IN") { await visible.refresh(true); return; }
    if (isSilent && inFlightMarket.current === currentMarket) return;
    inFlightMarket.current = currentMarket;
    const requestId = ++requestSerial.current;
    if (!isSilent) setLoading(true);
    try {
      const data = await apiClient.getQuotes(symbols, currentMarket);
      if (mounted.current && requestId === requestSerial.current) {
        setSnapshot({ market: currentMarket, quotes: data && typeof data === 'object' && !Array.isArray(data) ? data : {}, failed: false });
      }
    } catch {
      if (mounted.current && requestId === requestSerial.current) {
        setSnapshot(prev => ({ market: currentMarket, quotes: prev?.market === currentMarket ? prev.quotes : {}, failed: true }));
      }
    } finally {
      if (requestId === requestSerial.current) inFlightMarket.current = null;
      if (mounted.current && requestId === requestSerial.current) {
        setLoading(false);
        setClock(Date.now());
      }
    }
  };

  useEffect(() => {
    if (currentMarket === "IN") return;
    mounted.current = true;
    fetchLiveMarketData(false);
    // Only fetch periodically within the approximate regular market window.
    const poll = setInterval(() => {
      if (isTabVisible() && isMarketOpenClient(currentMarket)) fetchLiveMarketData(true);
    }, 10000);
    const age = setInterval(() => { if (isTabVisible()) setClock(Date.now()); }, 15000);
    const onVisibilityChange = () => {
      if (isTabVisible()) { setClock(Date.now()); if (isMarketOpenClient(currentMarket)) fetchLiveMarketData(true); }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      mounted.current = false;
      requestSerial.current += 1;
      clearInterval(poll);
      clearInterval(age);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [currentMarket]);

  const currency = currentMarket === 'IN' ? '₹' : '$';
  const quotes = snapshot?.market === currentMarket ? snapshot.quotes : {};
  const failed = currentMarket === "IN" ? visible.failed : snapshot?.market === currentMarket && snapshot.failed;
  const displayLoading = currentMarket === "IN" ? visible.loading : loading;
  const quoteFor = (symbol: string) => readDisplayQuote(currentMarket === 'IN' ? visible.quote(symbol) : quotes[symbol] ?? (symbol === 'SENSEX' ? quotes['BSE:SENSEX'] : undefined), currentMarket, currentMarket === 'IN' ? visible.now : clock, currentMarket === 'IN' ? failed && !visible.isStreaming(symbol) : failed);
  const snapshotFor = (symbol: string) => currentMarket === 'IN' ? readDisplayQuote(visible.snapshot[symbol], currentMarket, visible.now, failed) : quoteFor(symbol);
  const pulseCards = pulseUniverse.map(stock => ({ ...stock, quote: quoteFor(stock.ticker) }));
  const sectorQuotes = sectorUniverse.map(sec => ({ ...sec, stocks: sec.stocks.map(stock => ({ ...stock, quote: quoteFor(stock.symbol) })) }));
  const leaderGroups = currentMarket === 'IN'
    ? [{ id: 'group1', label: 'Banks' }, { id: 'group2', label: 'Technology' }, { id: 'group3', label: 'Industry' }]
    : [{ id: 'group1', label: 'Financial' }, { id: 'group2', label: 'Technology' }, { id: 'group3', label: 'Consumer' }];
  const leaders = (sectorQuotes.find(sec => sec.group === activeLeaderGroup)?.stocks || [])
    .filter(stock => currentMarket === "IN" || stock.quote.pct !== null)
    .sort((a, b) => (b.quote.pct ?? -Infinity) - (a.quote.pct ?? -Infinity));
  const hasVerifiedLeader = leaders.some(s => s.quote.pct !== null);
  const freshCount = pulseCards.filter(card => card.quote.freshness === 'FRESH').length;
  const marketClosed = pulseCards.some(card => card.quote.marketClosed);
  const feedSummary = displayLoading ? 'Loading quotes' : failed ? 'Refresh failed · last received quotes shown when available' : marketClosed ? 'Market closed · last available quotes' : `${freshCount}/${pulseCards.length} pulse quotes fresh${currentMarket === 'IN' ? (visible.streamState === 'CONNECTED' ? ' · stream connected' : ' · snapshot fallback') : ''}`;

  return (
    <div className="space-y-6 select-none">
      {/* Notice Update Banner (OpenStock Style) */}
      <div className="bg-indigo-950/40 border border-indigo-900/60 rounded-xl px-4 py-2.5 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2 text-xs text-indigo-300">
        <div className="flex items-center gap-2">
          <span className="bg-indigo-500 text-slate-950 px-1.5 py-0.5 rounded text-[10px] font-bold uppercase">
            Observed
          </span>
          <span>
            Institutional Terminal · verified quote values only. Missing or stale values are labelled.
          </span>
        </div>
        <button
          onClick={() => fetchLiveMarketData(false)}
          className="text-indigo-400 font-semibold hover:underline flex items-center gap-1"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${displayLoading ? 'animate-spin' : ''}`} />
          <span>Refresh Quotes</span>
        </button>
      </div>

      {/* Markets Header & Country Filter Pills (OpenStock Exact Match) */}
      <div className="space-y-3">
        <div>
          <h1 className="text-2xl font-black text-slate-100 tracking-tight">Markets</h1>
          <p className="text-xs text-slate-400 mt-0.5">
            {currentMarket === 'IN' ? 'India' : 'United States'} · {isMarketOpenClient(currentMarket) ? 'Regular session window' : 'Outside regular session hours'} · provider &amp; observation time shown for each quote
          </p>
        </div>

        {/* Horizontal country pills matching OpenStock layout */}
        <div className="flex items-center gap-2 overflow-x-auto scrollbar-none pb-1">
          {[
            { id: 'US', label: 'United States', available: true },
            { id: 'IN', label: 'India', available: true },
            { id: 'DE', label: 'Germany', available: false },
            { id: 'CA', label: 'Canada', available: false },
            { id: 'AU', label: 'Australia', available: false },
            { id: 'SA', label: 'Saudi Arabia', available: false },
            { id: 'CRYPTO', label: 'Crypto', available: false },
            { id: 'FOREX', label: 'Forex', available: false },
          ].map((country) => {
            const isActive =
              (currentMarket === 'US' && country.id === 'US') ||
              (currentMarket === 'IN' && country.id === 'IN');
            return (
              <button
                key={country.id}
                onClick={() => {
                  if (country.available && onMarketChange) {
                    onMarketChange(country.id as 'IN' | 'US');
                  }
                }}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium whitespace-nowrap transition-all border ${
                  isActive
                    ? 'bg-emerald-950/80 border-emerald-500/80 text-emerald-300 font-semibold shadow-sm ring-1 ring-emerald-500/30'
                    : country.available
                    ? 'bg-slate-900/80 border-slate-800 text-slate-300 hover:border-slate-700 hover:text-white'
                    : 'bg-slate-900/30 border-slate-800/40 text-slate-500 cursor-not-allowed opacity-60'
                }`}
              >
                <span
                  className={`w-1.5 h-1.5 rounded-full ${
                    isActive ? 'bg-emerald-400' : 'bg-slate-500'
                  }`}
                />
                <span>{country.label}</span>
                {!country.available && (
                  <span className="text-[9px] uppercase px-1 py-0.5 bg-slate-800/80 rounded text-slate-500">
                    Soon
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Pulse Section: 4 High-Impact Index Cards */}
      <div className="space-y-2">
        <div className="flex items-center justify-between text-xs">
          <div className="flex items-center gap-2">
            <span className="font-bold text-slate-200">Pulse</span>
            <span className="text-slate-500">
              Provider quote snapshot
            </span>
          </div>
          <span data-testid="market-pulse-feed" className={`text-[11px] font-mono ${freshCount > 0 && !failed ? 'text-emerald-400' : 'text-slate-400'}`}>
            {feedSummary}
          </span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          {pulseCards.map((card) => (
            <div
              key={card.name}
              data-testid={`market-pulse-${card.ticker}`} data-live-quote-scope="pulse" data-live-quote-symbol={card.ticker}
              role="button"
              tabIndex={0}
              onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); handleStockClick(card.ticker); } }}
              onClick={() => handleStockClick(card.ticker)}
              className="bg-slate-900 hover:bg-slate-800/80 border border-slate-800 hover:border-slate-700 rounded-xl p-4 transition cursor-pointer group shadow-sm"
            >
              <div className="flex items-center justify-between text-xs text-slate-400 mb-1.5">
                <span className="flex min-w-0 items-center gap-1.5 font-bold text-slate-200 group-hover:text-indigo-400 transition-colors">
                  <StockLogo symbol={card.ticker} market={currentMarket} exchange={currentMarket==='IN'&&card.ticker!=='SENSEX'?'NSE':undefined} size={24}/>
                  <span className="truncate">{card.name}</span>
                </span>
                <span className="text-[10px] font-mono text-slate-500">{card.ticker}</span>
              </div>
              <div className="flex items-baseline justify-between gap-2">
                <div className="font-mono text-xl font-bold text-slate-100 tabular-nums">
                  {card.quote.price === null ? '—' : currency + quoteNumber(card.quote.price, currentMarket)}
                </div>
                <div className={`px-1.5 py-0.5 rounded text-[11px] font-mono font-bold border border-slate-800 bg-slate-950/60 ${quoteTone(card.quote.pct)}`}>
                  {signedQuote(card.quote.pct, currentMarket, true)}
                </div>
              </div>
              <div className="text-[10px] text-slate-500 font-mono mt-1">
                {signedQuote(card.quote.change, currentMarket)} vs prev close
              </div>
              <div className={`text-[10px] mt-1 ${card.quote.freshness === 'FRESH' ? 'text-emerald-400' : 'text-amber-300'}`} >{card.quote.statusLabel}</div>
              {card.quote.provider && <div className="text-[10px] text-slate-400">{card.quote.provider} · {card.quote.asOf}</div>}
            </div>
          ))}
        </div>
      </div>

      {/* Leaders & Sparkline + Grouped Quotes Split View */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Left Column: Leaders 12-month Trend & Sparkline */}
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex flex-col justify-between">
          <div>
            <div className="flex items-center justify-between mb-3">
              <div>
                <h3 className="font-bold text-sm text-slate-200">Leaders</h3>
                <p className="text-[11px] text-slate-400">Observed daily change by group</p>
              </div>
            </div>

            {/* Group Tabs */}
            <div className="flex items-center gap-2 border-b border-slate-800 pb-2 mb-3">
              {leaderGroups.map((g) => (
                <button
                  key={g.id}
                  onClick={() => setActiveLeaderGroup(g.id)}
                  className={`text-xs font-semibold px-2 py-1 rounded-md transition ${
                    activeLeaderGroup === g.id
                      ? 'bg-slate-800 text-white'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {g.label}
                </button>
              ))}
            </div>

            <div data-testid="market-pulse-leaders" className="min-h-32 space-y-2 py-2">
              {!hasVerifiedLeader && leaders.length > 0 && <p className="text-xs text-slate-400">No verified percentage-change observations for this group.</p>}
              {leaders.length === 0 ? <p className="text-xs text-slate-400">No verified percentage-change observations for this group.</p> : leaders.map(stock => (
                <button key={stock.symbol} data-live-quote-scope="pulse" data-live-quote-symbol={stock.symbol} onClick={() => handleStockClick(stock.symbol)} className="flex justify-between gap-2 w-full text-left px-1 py-2 border-b border-slate-800/60 text-xs">
                  <span className="flex min-w-0 items-center gap-1.5 text-slate-200">
                    <StockLogo symbol={stock.symbol} market={currentMarket} exchange={currentMarket==='IN'?'NSE':undefined} size={24}/>
                    <span className="min-w-0">{stock.symbol}<span className="block text-[10px] text-slate-400">{stock.quote.statusLabel} · {stock.quote.provider} · {stock.quote.asOf}</span></span>
                  </span>
                  <span className={`font-mono ${quoteTone(stock.quote.pct)}`}>{signedQuote(stock.quote.pct, currentMarket, true)}</span>
                </button>
              ))}
            </div>
          </div>
          <div className="pt-3 border-t border-slate-800/80 text-[11px] text-slate-400">
            12-month group trend and relative-strength percentile unavailable in the quote feed. No synthetic curve is shown.
          </div>
        </div>

        {/* Right Column (2 cols): S&P 500 / Nifty 50 Heatmap + Quotes Table Toggle */}
        <div className="lg:col-span-2 bg-slate-900 border border-slate-800 rounded-xl overflow-hidden flex flex-col justify-between shadow-sm">
          <div className="px-4 py-3 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2 bg-slate-950/40">
            <div>
              <h3 className="font-bold text-sm text-slate-100 flex items-center gap-2">
                <span>{currentMarket === 'IN' ? 'Indian sector quotes' : 'US sector quotes'}</span>
                <span className="text-[10px] font-normal text-slate-400">Broker data and independent reference</span>
              </h3>
              <p className="text-[11px] text-slate-400">
                Quote freshness is shown per symbol. O/H/L are separate quote snapshots; the stream carries LTP and available prior-close fields. External heatmap is a separate reference.
              </p>
            </div>

            <div className="flex items-center gap-2">
              <div className="flex items-center bg-slate-950 border border-slate-800 rounded-lg p-0.5 text-xs">
                <button
                  onClick={() => setRightPanelView('heatmap')}
                  className={`flex items-center gap-1.5 px-2.5 py-1 rounded-md transition ${
                    rightPanelView === 'heatmap'
                      ? 'bg-slate-800 text-white font-semibold shadow-sm'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  <LayoutGrid className="w-3 h-3" />
                  <span>External heatmap</span>
                </button>
                <button
                  onClick={() => setRightPanelView('quotes')}
                  className={`flex items-center gap-1.5 px-2.5 py-1 rounded-md transition ${
                    rightPanelView === 'quotes'
                      ? 'bg-slate-800 text-white font-semibold shadow-sm'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  <Table className="w-3 h-3" />
                  <span>Quotes Table</span>
                </button>
              </div>

              <a
                href="/heatmap"
                className="flex items-center gap-1 text-[11px] text-slate-400 hover:text-emerald-400 border border-slate-800 hover:border-slate-700 bg-slate-950 px-2.5 py-1 rounded-lg transition"
                title="Open native sector heatmap"
              >
                <span>Native heatmap</span>
                <ExternalLink className="w-3 h-3" />
              </a>
            </div>
          </div>

          {rightPanelView === 'heatmap' ? (
            <div className="p-3 bg-slate-950/60">
              <TradingViewStockHeatmap market={currentMarket} height={340} hasTopBar={false} />
            </div>
          ) : (
            <div className="overflow-x-auto scrollbar-none">
              <table className="w-full text-xs text-left">
              <thead>
                <tr className="border-b border-slate-800 bg-slate-950/60 text-slate-400 text-[10px] font-bold uppercase tracking-wider">
                  <th className="px-4 py-2">Name</th>
                  <th className="px-4 py-2">Value</th>
                  <th className="px-4 py-2">Change</th>
                  <th className="px-4 py-2">Chg%</th>
                  <th className="px-4 py-2 hidden sm:table-cell">Open</th>
                  <th className="px-4 py-2 hidden sm:table-cell">High</th>
                  <th className="px-4 py-2 hidden sm:table-cell">Low</th>
                  <th className="px-4 py-2 hidden md:table-cell">Prev</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {sectorQuotes.map((sec) => (
                  <React.Fragment key={sec.sector}>
                    <tr className="bg-slate-950/40">
                      <td
                        colSpan={8}
                        className="px-4 py-1.5 text-[10px] font-bold text-slate-400 uppercase tracking-wider"
                      >
                        {sec.sector}
                      </td>
                    </tr>
                    {sec.stocks.map((stock) => (
                      <tr
                        key={stock.symbol}
                        data-testid={`market-quote-row-${stock.symbol}`} data-live-quote-scope="pulse" data-live-quote-symbol={stock.symbol}
                        onClick={() => handleStockClick(stock.symbol)}
                        className="hover:bg-slate-800/50 cursor-pointer transition"
                      >
                        <td className="px-4 py-2.5">
                          <div className="flex items-center gap-1.5">
                            <StockLogo symbol={stock.symbol} market={currentMarket} exchange={currentMarket==='IN'?'NSE':undefined} size={24}/>
                            <div className="min-w-0">
                              <span className="font-bold text-slate-200 block leading-tight">{stock.name}</span>
                              <span className="text-[10px] text-slate-400 font-mono">{stock.symbol}</span>
                              <span className={`block text-[10px] ${stock.quote.freshness === 'FRESH' ? 'text-emerald-400' : 'text-amber-300'}`}>{stock.quote.statusLabel}</span>
                              {stock.quote.provider && <span className="block text-[10px] text-slate-500">{stock.quote.provider} · {stock.quote.asOf}</span>}
                            </div>
                          </div>
                        </td>
                        <td className="px-4 py-2.5 font-mono font-bold text-slate-100 tabular-nums">
                          {stock.quote.price === null ? '—' : currency + quoteNumber(stock.quote.price, currentMarket)}
                        </td>
                        <td className={`px-4 py-2.5 font-mono tabular-nums ${quoteTone(stock.quote.change)}`}>{signedQuote(stock.quote.change, currentMarket)}</td>
                        <td className={`px-4 py-2.5 font-mono font-bold tabular-nums ${quoteTone(stock.quote.pct)}`}>{signedQuote(stock.quote.pct, currentMarket, true)}</td>
                        <td className="px-4 py-2.5 font-mono text-slate-400 hidden sm:table-cell tabular-nums" data-testid={`market-quote-open-${stock.symbol}`}>{quoteNumber(snapshotFor(stock.symbol).open, currentMarket)}</td>
                        <td className="px-4 py-2.5 font-mono text-slate-400 hidden sm:table-cell tabular-nums" data-testid={`market-quote-high-${stock.symbol}`}>{quoteNumber(snapshotFor(stock.symbol).high, currentMarket)}</td>
                        <td className="px-4 py-2.5 font-mono text-slate-400 hidden sm:table-cell tabular-nums" data-testid={`market-quote-low-${stock.symbol}`}>{quoteNumber(snapshotFor(stock.symbol).low, currentMarket)}</td>
                        <td className="px-4 py-2.5 font-mono text-slate-400 hidden md:table-cell tabular-nums" data-testid={`market-quote-prev-${stock.symbol}`}>{quoteNumber(stock.quote.prev, currentMarket)}</td>
                      </tr>
                    ))}
                  </React.Fragment>
                ))}
              </tbody>
            </table>
          </div>
          )}
        </div>
      </div>
    </div>
  );
};
