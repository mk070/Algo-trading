import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  BarChart2,
  CheckCircle2,
  Clock,
  Coins,
  Edit3,
  ExternalLink,
  LogOut,
  RefreshCw,
  ShieldAlert,
  Wallet,
} from 'lucide-react';
import { apiClient } from '../api/client';
import { RecordExitModal } from '../components/RecordExitModal';
import { Link } from 'react-router-dom';
import { FlaskConical } from 'lucide-react';
import { Position } from '../types';
import { useVisibleQuotes } from '../hooks/useVisibleQuotes';
import { readDisplayQuote } from '../components/Sidebar';
import { isMarketOpenClient } from '../utils/polling';

interface PositionsPageProps {
  currentMarket: 'IN' | 'US';
}

const fmt = (value: unknown, decimals = 2) => typeof value === 'number' && Number.isFinite(value) ? value.toLocaleString('en-IN', {minimumFractionDigits:decimals,maximumFractionDigits:decimals}) : '—';
const signed = (value: number|null, decimals=2) => value == null ? '—' : (value>=0?'+':'') + fmt(value,decimals);
const holdingSymbol = (h:any) => {
  const exchange = String(h?.exchange || '').toUpperCase();
  if (exchange === 'BSE') return 'BSE:' + h.symbol;
  return exchange === 'NSE' ? h.symbol : '';
};
const goodBasis = (price: unknown, qty: unknown) => typeof price === 'number' && Number.isFinite(price) && price > 0 && typeof qty === 'number' && Number.isFinite(qty) && qty > 0;

export const PositionsPage: React.FC<PositionsPageProps> = ({ currentMarket }) => {
  const [positions, setPositions] = useState<Position[]>([]);
  const [valuation, setValuation] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [valuationUnavailable, setValuationUnavailable] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [exitModalPos, setExitModalPos] = useState<Position | null>(null);

  const loadData = async () => {
    try {
      setLoading(true);
      const [posData, valData] = await Promise.allSettled([
        apiClient.getPositions('OPEN', currentMarket, currentMarket !== 'IN'),
        apiClient.getPortfolioValuation(currentMarket !== 'IN'),
      ]);
      if (posData.status === "fulfilled") setPositions(posData.value || []);
      if (valData.status === "fulfilled") { setValuation(valData.value); setValuationUnavailable(false); }
      else { setValuation(null); setValuationUnavailable(true); }
    } catch (e) {
      console.error('Error loading positions & valuation:', e);
    } finally {
      setLoading(false);
    }
  };

  const handleConnectZerodha = async () => {
    try {
      const res = await apiClient.getKiteLoginUrl();
      if (res.login_url) {
        window.open(res.login_url, '_blank');
      }
    } catch (e) {
      alert('Error getting Kite login URL: ' + e);
    }
  };

  const handleSyncKite = async () => {
    try {
      setSyncing(true);
      await apiClient.syncPortfolio();
      await loadData();
    } catch (e) {
      alert('Error syncing portfolio: ' + e);
    } finally {
      setSyncing(false);
    }
  };

  const handleRecordExitSubmit = async (data: any) => {
    try {
      await apiClient.closePosition(data.position_id, data);
      setExitModalPos(null);
      await loadData();
      alert('Exit logged successfully and saved to Trade Journal!');
    } catch (e) {
      alert('Error closing position: ' + e);
    }
  };

  useEffect(() => {
    loadData();

    const handleMessage = (e: MessageEvent) => {
      if (e.data?.type === 'KITE_CONNECTED') {
        loadData();
      }
    };
    const handleFocus = () => {
      loadData();
    };

    window.addEventListener('message', handleMessage);
    window.addEventListener('focus', handleFocus);
    return () => {
      window.removeEventListener('message', handleMessage);
      window.removeEventListener('focus', handleFocus);
    };
  }, [currentMarket]);

  const holdings = Array.isArray(valuation?.holdings) ? valuation.holdings : [];
  const visible = useVisibleQuotes("portfolio", currentMarket, currentMarket + ":" + positions.map(p=>p.symbol).join(",") + ":" + holdings.map(holdingSymbol).join(","), 1);
  const displayQuote = (symbol:string) => readDisplayQuote(visible.quote(symbol), 'IN', Math.max(visible.now,Date.now()), visible.failed && !visible.isStreaming(symbol));
  const quoteFor = (symbol:string) => {
    const raw=visible.quote(symbol);
    const q=displayQuote(symbol);
    return isMarketOpenClient('IN') && raw?.market==='IN' && raw.market_session_open===true &&
      raw.realtime===true && raw.is_realtime!==false && raw.is_stale!==true && raw.freshness==='FRESH' &&
      q.freshness==='FRESH' && !q.marketClosed && q.price!==null ? q.price : null;
  };
  const holdingsLive = currentMarket === 'IN' ? holdings.map((h:any) => {
    const price=quoteFor(holdingSymbol(h));
    return price !== null && goodBasis(h.average_price,h.quantity) ? { value:price*h.quantity, pnl:(price-h.average_price)*h.quantity } : null;
  }) : [];
  const completeTotal = holdingsLive.length > 0 && holdingsLive.every(Boolean);
  const calculatedValue = currentMarket === 'IN' ? completeTotal ? holdingsLive.reduce((sum:number,h:any)=>sum+h.value,0) : null : valuation?.summary?.calculated_live_value ?? 0;
  const calculatedPnl = currentMarket === 'IN' ? completeTotal ? holdingsLive.reduce((sum:number,h:any)=>sum+h.pnl,0) : null : valuation?.summary?.calculated_live_pnl ?? 0;

  return (
    <div className="flex flex-col gap-6">
      {/* Header & Sync */}
      <div className="flex items-center justify-between flex-wrap gap-4">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center gap-2">
            <BarChart2 className="w-5 h-5 text-indigo-400" />
            Active Positions & Portfolio Valuation
          </h1>
          <p className="text-xs text-slate-400">
            Track active swing trades, unallocated Zerodha funds, and broker-reported vs live estimated P&L.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {valuation?.summary?.is_authenticated ? (
            <div className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-950/80 border border-emerald-800 text-xs font-semibold text-emerald-400">
              <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
              Zerodha Connected {valuation?.summary?.user_id ? `(${valuation.summary.user_id})` : ''}
            </div>
          ) : (
            <button
              onClick={handleConnectZerodha}
              className="flex items-center gap-1.5 px-3 py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-xs font-semibold text-white shadow transition-all"
            >
              <ExternalLink className="w-3.5 h-3.5" />
              Connect Zerodha
            </button>
          )}
          <button
            onClick={handleSyncKite}
            disabled={syncing}
            className="flex items-center gap-2 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-xs font-semibold text-white shadow"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${syncing ? 'animate-spin' : ''}`} />
            {syncing ? 'Syncing Kite...' : 'Sync Zerodha Holdings & Funds'}
          </button>
          <Link to="/paper-trading" className="flex items-center gap-1.5 px-3 py-2 rounded-lg bg-indigo-950/80 hover:bg-indigo-900 border border-indigo-800 text-xs font-semibold text-indigo-300 shadow transition-all">
            <FlaskConical className="w-3.5 h-3.5 text-indigo-400" />
            Paper Trading Lab (₹20k)
          </Link>
        </div>
      </div>

      {/* Kite Authentication Warning Banner */}
      {valuation && valuation.summary && !valuation.summary.is_authenticated && (
        <div className="p-3.5 bg-amber-950/50 border border-amber-800/80 rounded-xl flex items-center justify-between flex-wrap gap-3 text-xs text-amber-200">
          <div className="flex items-center gap-2.5">
            <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
            <span>
              <strong>Zerodha Kite Session Expired / Not Authenticated Today:</strong> Broker holdings and funds are unavailable. Connect your Zerodha session to view your real account; no estimated fallback balance is displayed.
            </span>
          </div>
          <button
            onClick={handleConnectZerodha}
            className="px-3 py-1 bg-amber-600 hover:bg-amber-500 text-white rounded font-semibold text-xs"
          >
            Connect Now
          </button>
        </div>
      )}

      {/* Portfolio Valuation Cards (Provenance Highlight) */}
      {valuationUnavailable && <div role="alert" className="rounded-lg border border-amber-800 bg-amber-950/30 p-3 text-xs text-amber-200">Broker valuation unavailable. No fallback holdings or cash amount shown.</div>}
      {valuation?.summary?.is_authenticated === true && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
            <span className="text-xs text-slate-400 block mb-1">Capital in Stocks (Holdings)</span>
            <span className="text-xl font-bold font-mono text-white">
              ₹{(valuation.summary.total_invested ?? 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </span>
            <span className="text-[10px] text-slate-500 block mt-1">
              Source: Zerodha Personal
            </span>
          </div>

          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
            <span className="text-xs text-slate-400 block mb-1 flex items-center gap-1">
              <Coins className="w-3.5 h-3.5 text-emerald-400" />
              Available Cash (Zerodha Funds)
            </span>
            <span className="text-xl font-bold font-mono text-emerald-400">
              ₹{(valuation.summary.available_cash ?? 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </span>
            <span className="text-[10px] text-slate-500 block mt-1">
              Zerodha Equity Margin
            </span>
          </div>

          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
            <span className="text-xs text-slate-400 block mb-1">Total Account Equity</span>
            <span className="text-xl font-bold font-mono text-slate-200">
              ₹{(valuation.summary.total_account_equity ?? 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </span>
            <span className="text-[10px] text-slate-500 block mt-1">Holdings Cost + Available Cash</span>
          </div>

          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
            <span className="text-xs text-slate-400 block mb-1">Calculated Live Estimated Value</span>
            <span className="text-xl font-bold font-mono text-indigo-300">
              ₹{fmt(calculatedValue)}
            </span>
            <span className={`text-xs font-bold block mt-1 ${calculatedPnl == null ? 'text-slate-400' : calculatedPnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
              Estimated P&L: {signed(calculatedPnl)}
            </span>
            {currentMarket === "IN" && <span className="block text-[10px] text-slate-400 mt-1">{holdingsLive.filter(Boolean).length}/{holdings.length} holdings have fresh visible quotes; total requires complete coverage.</span>}
          </div>
        </div>
      )}

      {/* Active Swing Positions Table */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-xl">
        <div className="p-4 border-b border-slate-800 flex items-center justify-between">
          <h2 className="text-sm font-bold text-white flex items-center gap-2">
            Active Swing Positions ({positions.length})
          </h2>
          <span className="text-xs text-slate-400">Orders placed manually at broker</span>
        </div>

        {positions.length === 0 ? (
          <div className="p-10 text-center text-slate-400 text-xs">
            No active open swing positions. When you take a trade from the Dashboard, click "I Took This Trade" to log it here.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950 text-slate-400 uppercase font-bold border-b border-slate-800 tracking-wider">
                <tr>
                  <th className="px-4 py-3">Symbol</th>
                  <th className="px-4 py-3">Entry Date</th>
                  <th className="px-4 py-3">Entry Price</th>
                  <th className="px-4 py-3">Qty</th>
                  <th className="px-4 py-3">Active Stop</th>
                  <th className="px-4 py-3">Target 1</th>
                  <th className="px-4 py-3">Observed Price</th>
                  <th className="px-4 py-3">Unrealized P&L</th>
                  <th className="px-4 py-3">R-Multiple</th>
                  <th className="px-4 py-3">Days</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 font-mono">
                {positions.map((pos) => {
                  const live = displayQuote(pos.symbol);
                  const price = currentMarket === 'IN' ? quoteFor(pos.symbol) : pos.current_price;
                  const pnl = currentMarket === 'IN' ? price !== null && goodBasis(pos.entry_price,pos.qty) ? (price-pos.entry_price)*pos.qty : null : pos.unrealized_pnl;
                  const pct = currentMarket === 'IN' ? price !== null && goodBasis(pos.entry_price,pos.qty) ? (price-pos.entry_price)/pos.entry_price*100 : null : pos.unrealized_pct;
                  const r = currentMarket === 'IN' ? price !== null && pos.entry_price > pos.initial_stop ? (price-pos.entry_price)/(pos.entry_price-pos.initial_stop) : null : pos.unrealized_r;
                  const isProfit = pnl != null && pnl >= 0;
                  return (
                    <tr key={pos.id} data-live-quote-scope="portfolio" data-live-quote-symbol={pos.symbol} className="hover:bg-slate-800/40 transition-colors">
                      <td className="px-4 py-3 font-bold text-white font-sans text-sm">
                        {pos.symbol}
                        <span className="text-[10px] text-slate-500 block font-normal">{pos.source}</span>
                      </td>
                      <td className="px-4 py-3 text-slate-400">{pos.entry_date}</td>
                      <td className="px-4 py-3 text-slate-200">{pos.entry_price.toFixed(2)}</td>
                      <td className="px-4 py-3 text-indigo-300 font-semibold">{pos.qty}</td>
                      <td className="px-4 py-3 text-rose-400 font-semibold">{pos.active_stop.toFixed(2)}</td>
                      <td className="px-4 py-3 text-cyan-400">{pos.target1.toFixed(2)}</td>
                      <td className="px-4 py-3 text-slate-100 font-bold">{currentMarket === 'IN' ? <>{fmt(live.price)}<span className="block text-[10px] text-slate-400">{live.statusLabel}{live.provider ? ' · '+live.provider+' · '+live.asOf : ''}</span></> : pos.current_price?.toFixed(2)}</td>
                      <td className={`px-4 py-3 font-bold ${pnl == null ? 'text-slate-400' : isProfit ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {signed(pnl)} {pct != null ? '('+pct.toFixed(1)+'%)' : ''}
                      </td>
                      <td className={`px-4 py-3 font-bold ${pnl == null ? 'text-slate-400' : isProfit ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {r == null ? '—' : signed(r)+'R'}
                      </td>
                      <td className="px-4 py-3 text-slate-400 font-sans">{pos.days_held}d</td>
                      <td className="px-4 py-3 text-right font-sans">
                        <button
                          onClick={() => setExitModalPos(pos)}
                          className="flex items-center gap-1 ml-auto px-2.5 py-1 rounded bg-rose-600/20 hover:bg-rose-600/30 text-rose-300 text-xs font-semibold transition-colors"
                        >
                          <LogOut className="w-3 h-3" /> Record Exit
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Synced Zerodha Holdings Table */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-xl">
        <div className="p-4 border-b border-slate-800 flex items-center justify-between">
          <h2 className="text-sm font-bold text-white flex items-center gap-2">
            <Wallet className="w-4 h-4 text-emerald-400" />
            Zerodha Kite Holdings {valuation?.summary?.is_authenticated === true ? `(${valuation.holdings?.length ?? 0})` : '(unavailable)'}
          </h2>
          <span className="text-xs text-slate-400">
            {valuation?.summary?.is_authenticated ? `Connected as ${valuation.summary.user_id || 'User'}` : 'Not connected'}
          </span>
        </div>

        {valuation?.summary?.is_authenticated !== true || !valuation?.holdings || valuation.holdings.length === 0 ? (
          <div className="p-8 text-center text-slate-400 text-xs">
            {valuation?.summary?.is_authenticated ? (
              <div className="flex flex-col items-center gap-1.5">
                <CheckCircle2 className="w-6 h-6 text-emerald-400 mb-1" />
                <span className="font-semibold text-slate-200">Kite Account Synced Successfully</span>
                <span>You currently have 0 equity delivery holdings in your Zerodha portfolio. Available trading cash: <strong>₹{(valuation?.summary?.available_cash ?? 0).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</strong></span>
              </div>
            ) : (
              <span>Connect Zerodha Kite to view your live holdings and cash balance.</span>
            )}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950 text-slate-400 uppercase font-bold border-b border-slate-800 tracking-wider">
                <tr>
                  <th className="px-4 py-3">Symbol</th>
                  <th className="px-4 py-3">Qty</th>
                  <th className="px-4 py-3">Avg Price</th>
                  <th className="px-4 py-3">Broker LTP</th>
                  <th className="px-4 py-3">Observed LTP</th>
                  <th className="px-4 py-3">Broker P&L</th>
                  <th className="px-4 py-3">Estimated P&L</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 font-mono">
                {valuation.holdings.map((h: any, idx: number) => {
                  const symbol = holdingSymbol(h);
                  const live = displayQuote(symbol);
                  const est = currentMarket === 'IN' ? holdingsLive[idx] : null;
                  const reported = currentMarket === 'IN' ? est?.pnl ?? null : h.calculated?.pnl ?? null;
                  return <tr key={idx} data-live-quote-scope="portfolio" data-live-quote-symbol={symbol} className="hover:bg-slate-800/40 transition-colors">
                    <td className="px-4 py-3 font-bold text-white font-sans text-sm">{h.symbol}</td>
                    <td className="px-4 py-3 text-indigo-300 font-semibold">{h.quantity}</td>
                    <td className="px-4 py-3 text-slate-200">₹{h.average_price.toFixed(2)}</td>
                    <td className="px-4 py-3 text-slate-300">₹{fmt(h.broker_reported?.last_price)}</td>
                    <td className="px-4 py-3 text-slate-100 font-bold">₹{currentMarket === "IN" ? <>{fmt(live.price)}<span className="block text-[10px] text-slate-400">{live.statusLabel}{live.provider ? " · "+live.provider+" · "+live.asOf : ""}</span></> : fmt(h.calculated?.last_price)}</td>
                    <td className={`px-4 py-3 font-bold ${h.broker_reported?.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {signed(h.broker_reported?.pnl ?? null)}
                    </td>
                    <td className={`px-4 py-3 font-bold ${reported == null ? 'text-slate-400' : reported >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {signed(reported)} {reported != null && h.average_price*h.quantity > 0 ? '('+(reported/(h.average_price*h.quantity)*100).toFixed(1)+'%)' : ''}
                    </td>
                  </tr>;
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Record Exit Modal */}
      {exitModalPos && (
        <RecordExitModal
          position={exitModalPos}
          requireExplicitPrice={currentMarket === "IN"}
          onClose={() => setExitModalPos(null)}
          onSubmit={handleRecordExitSubmit}
        />
      )}
    </div>
  );
};

