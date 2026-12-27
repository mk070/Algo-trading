export function tradingViewChartUrl(symbol: string, market: string) {
  const raw = symbol.trim().toUpperCase();
  let tvSymbol = raw;
  if (market === 'IN') {
    const clean = raw.replace(/^(NSE|BSE):/, '').replace(/\.(NS|BO)$/, '');
    const exchange = raw.startsWith('BSE:') || raw.endsWith('.BO') ? 'BSE' : 'NSE';
    if (['^NSEI', 'NIFTY50', 'NIFTY 50', 'NIFTY'].includes(clean)) tvSymbol = 'NSE:NIFTY';
    else if (['^NSEBANK', 'BANKNIFTY', 'NIFTY BANK'].includes(clean)) tvSymbol = 'NSE:BANKNIFTY';
    else if (['^BSESN','BSESN','SENSEX'].includes(clean)) tvSymbol = 'BSE:SENSEX';
    else tvSymbol = `${exchange}:${clean}`;
  }
  return `https://www.tradingview.com/chart/?symbol=${encodeURIComponent(tvSymbol)}`;
}
