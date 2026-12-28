import { useId } from 'react';
import { useVisibleQuoteTargets, useVisibleQuoteForSymbol } from '../hooks/useVisibleQuotes';
import { readDisplayQuote, quoteNumber } from './Sidebar';

/** A market observation adjacent to research evidence; never rewrites its rules or recorded prices. */
export function VisibleStockQuote({symbol, market='IN', priority=6}:{symbol:string;market?:string;priority?:number}) {
  const scope=useId();
  useVisibleQuoteTargets(scope,market,symbol,priority);
  const visible=useVisibleQuoteForSymbol(symbol,market);
  if (market!=='IN' || !symbol) return null;
  const quote=readDisplayQuote(visible.raw, 'IN', visible.now, visible.failed);
  return <span data-live-quote-scope={scope} data-live-quote-symbol={symbol} className="block text-[10px] text-slate-400 tabular-nums" data-testid={'observed-ltp-'+symbol}>
    Observed LTP: {quote.price===null ? '—' : '₹'+quoteNumber(quote.price,'IN')} · {quote.statusLabel}{quote.provider && (' · '+quote.provider+' · '+quote.asOf)}
  </span>;
}
