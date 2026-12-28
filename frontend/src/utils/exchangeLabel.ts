/** Display label only. Never use this to select or change the provider instrument. */
export function exchangeLabel(symbol: string, market: string): string {
  const raw = symbol.trim().toUpperCase();
  if (market !== 'IN') {
    // Market scope alone does not identify a US exchange.
    return /^(NASDAQ|NYSE|AMEX):/.exec(raw)?.[1] ?? 'US';
  }
  const clean = raw.replace(/^(NSE|BSE):/, '').replace(/\.(NS|BO)$/, '');
  const bse = raw.startsWith('BSE:') || raw.endsWith('.BO');
  const nse = raw.startsWith('NSE:') || raw.endsWith('.NS');
  if (bse && nse) return 'India';
  if (['SENSEX', 'BSESN', '^BSESN'].includes(clean)) return nse ? 'India' : 'BSE';
  if (['NIFTY', 'NIFTY50', 'NIFTY 50', '^NSEI', 'BANKNIFTY', 'NIFTY BANK', '^NSEBANK'].includes(clean)) return bse ? 'India' : 'NSE';
  if (bse) return 'BSE';
  if (nse) return 'NSE';
  // Canonical bare stock routes positively verified against NSE broker instruments.
  if (['RELIANCE', 'TCS', 'HDFCBANK'].includes(raw)) return 'NSE';
  return 'India';
}
