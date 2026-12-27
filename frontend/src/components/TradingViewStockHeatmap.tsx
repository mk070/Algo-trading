import React, { useState } from 'react';
import { ExternalLink, RefreshCw } from 'lucide-react';

interface TradingViewStockHeatmapProps { market: 'IN' | 'US'; height?: number | string; hasTopBar?: boolean }

// The official legacy TradingView loader constructs this hosted iframe URL.
// Do not import or execute TradingView code in our authenticated document.
export function heatmapFrameUrl(market: 'IN' | 'US', hasTopBar=true) {
  const configuration = {exchanges: [],dataSource:market==='IN'?'SENSEX':'SPX500',grouping:'sector',blockSize:'market_cap_basic',blockColor:'change',symbolUrl:'',colorTheme:'dark',hasTopBar,isDataSetEnabled:true,isZoomEnabled:true,hasSymbolTooltip:true,isMonoSize:false,width:'100%',height:'100%',utm_source:'',utm_medium:'widget',utm_campaign:'stock-heatmap'};
  return 'https://www.tradingview-widget.com/embed-widget/stock-heatmap/?locale=en#'+encodeURIComponent(JSON.stringify(configuration));
}

/** Independent provider heatmap. Opaque sandbox origin: no access to our session storage. */
export const TradingViewStockHeatmap: React.FC<TradingViewStockHeatmapProps> = ({market,height=600,hasTopBar=true})=>{
  const [reload,setReload]=useState(0);
  const name=market==='IN'?'BSE Sensex':'US S&P 500';
  return <section aria-label={`${name} TradingView heatmap`} className="w-full min-w-0 rounded-xl border border-slate-800 bg-slate-950 p-3 space-y-2">
    <header className="flex flex-wrap items-center justify-between gap-2"><div><h3 className="font-semibold text-sm text-slate-200">{name} market heatmap</h3><p className="text-xs text-slate-400">Independent TradingView reference · {market==='IN'?'BSE end-of-day data':'exchange-dependent data delay'} · not used for paper trade execution</p></div><button type="button" aria-label={`Reload ${name} heatmap`} onClick={()=>setReload(n=>n+1)} className="min-h-[44px] px-3 rounded border border-slate-700 text-slate-300"><RefreshCw aria-hidden="true" className="w-4 h-4"/></button></header>
    <div className="relative overflow-hidden rounded-lg border border-slate-800 bg-slate-950" style={{height:typeof height==='number'?`${height}px`:height,minHeight:'340px'}}>
      <iframe key={`${market}:${reload}`} title={`${name} interactive stock heatmap`} src={heatmapFrameUrl(market,hasTopBar)} sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox" referrerPolicy="no-referrer" className="block absolute inset-0 h-full w-full border-0" loading="lazy" />
    </div>
    <a href="https://www.tradingview.com/heatmap/stock/" target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer" className="inline-flex min-h-11 items-center gap-2 text-xs font-semibold text-indigo-300 hover:text-white">Open TradingView heatmap <ExternalLink aria-hidden="true" className="w-4 h-4"/></a>
  </section>;
};
