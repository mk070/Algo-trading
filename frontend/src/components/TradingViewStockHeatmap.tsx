import React from 'react';
import { ExternalLink } from 'lucide-react';

interface TradingViewStockHeatmapProps {
  market: 'IN' | 'US';
  height?: number | string;
  hasTopBar?: boolean;
}

/** Third-party reference only: never execute untrusted widget code on the authenticated origin. */
export const TradingViewStockHeatmap: React.FC<TradingViewStockHeatmapProps> = ({ market }) => (
  <section aria-label="Independent TradingView heatmap reference" className="w-full rounded-xl border border-slate-800 bg-slate-950 p-4 sm:p-5 space-y-3">
    <h3 className="font-semibold text-sm text-slate-200">External market heatmap</h3>
    <p className="text-xs leading-relaxed text-slate-400">TradingView opens in a separate tab. Choose {market === 'IN' ? 'India or the desired NSE/BSE benchmark' : 'the United States or S&P 500'} there. Its prices and freshness are independent of this workspace's broker data.</p>
    <a href="https://www.tradingview.com/heatmap/stock/" target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer" className="inline-flex min-h-11 items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs font-semibold text-slate-200 hover:border-indigo-500 hover:text-white">
      Open TradingView heatmap <ExternalLink aria-hidden="true" className="w-4 h-4" />
    </a>
  </section>
);
