import React, { useEffect, useRef, useState } from 'react';

/**
 * Display-only identity. Never used for quote lookup, security selection or
 * execution. Registry is intentionally allowlisted by exchange: ticker alone
 * can collide across instruments. Asset provenance: public/stock-logos/README.md.
 */
const NSE_LOGOS: Readonly<Record<string, string>> = Object.freeze({
  HDFCBANK: 'nse-hdfcbank-03813e8a.svg',
  TCS: 'nse-tcs-6169dc6f.svg',
  INFY: 'nse-infy-6f3b825f.svg',
  INDUSINDBK: 'nse-indusindbk-d6737ae8.svg',
  SBIN: 'nse-sbin-0e54f2e8.svg',
  AXISBANK: 'nse-axisbank-1ae4c068.svg',
  BHARTIARTL: 'nse-bhartiartl-f02a3540.svg',
  TECHM: 'nse-techm-d317ffbb.svg',
});

interface StockLogoProps {
  symbol: string;
  market: 'IN' | 'US';
  /** Pass only a known exchange from the row or native exchange-specific view. */
  exchange?: string | null;
  size?: 20 | 24 | 28 | 32 | 36;
  /** Adjacent stock name/symbol should remain readable to screen readers. */
  decorative?: boolean;
}

type DisplayIdentity = { ticker: string; exchange: string; asset: string | undefined };

/** Never guess a venue; US bare symbols use the provider's documented market lookup. */
export function stockLogoIdentity(symbol: string, market: 'IN' | 'US', exchange?: string | null): DisplayIdentity {
  const raw = symbol.trim().toUpperCase();
  const prefix = raw.match(/^(NSE|BSE|NASDAQ|NYSE|AMEX):/);
  const bare = prefix ? raw.slice(prefix[0].length) : raw;
  const suffix = bare.match(/\.(NS|BO)$/);
  const ticker = suffix ? bare.slice(0, -suffix[0].length) : bare;
  const declared = exchange?.trim().toUpperCase() ?? '';
  // US is a market namespace, not an exchange assertion (e.g. chart header).
  const declaredVenue = market === 'US' && declared === 'US' ? '' : declared;
  const suffixExchange = suffix ? (suffix[1] === 'NS' ? 'NSE' : 'BSE') : '';
  const claims = [prefix?.[1] ?? '', suffixExchange, declaredVenue].filter(Boolean);
  const conflict = new Set(claims).size > 1;
  // Logo.dev documents a bare ticker as US-market scoped. Keep conflicts and
  // explicitly non-US venues ineligible; do not invent a NASDAQ/NYSE label.
  const resolved = !conflict ? claims[0] ?? (market === 'US' ? 'US' : '') : '';
  const trustedNse = market === 'IN' && resolved === 'NSE' && /^[A-Z0-9&_-]+$/.test(ticker);
  const asset = trustedNse && Object.prototype.hasOwnProperty.call(NSE_LOGOS, ticker) ? NSE_LOGOS[ticker] : undefined;
  return { ticker, exchange: resolved, asset };
}

/** Public CDN key only, configured in the Vercel build environment. */
const LOGO_DEV_KEY = (import.meta.env.VITE_LOGO_DEV_PUBLISHABLE_KEY ?? '').trim();
export const logoDevEnabled = /^pk_[A-Za-z0-9_-]+$/.test(LOGO_DEV_KEY);

/** Exchange-qualified identity only; no account, position, or price data. */
export function logoDevImageUrl(identity: DisplayIdentity, market: 'IN' | 'US'): string | undefined {
  if (!logoDevEnabled) return undefined;
  // US symbols can have a class suffix (e.g. BRK.B). Other foreign suffixes,
  // index aliases, options, and arbitrary strings stay on symbol badges.
  const validTicker = market === 'US'
    ? /^[A-Z][A-Z0-9]{0,9}(?:[.-][AB])?$/.test(identity.ticker)
    : /^[A-Z0-9&_-]{1,32}$/.test(identity.ticker);
  if (!validTicker || /^(NIFTY[0-9]*|NIFTYBANK|NIFTYIT|NIFTYAUTO|BANKNIFTY|FINNIFTY|MIDCPNIFTY|SENSEX|BANKEX)$/.test(identity.ticker)) return undefined;
  if (market === 'US' && /^(SPX|SPX500|SP500|GSPC|DJI|DJIA|DOW|NDX|NASDAQ|IXIC|RUT|VIX|NYSE|AMEX)$/.test(identity.ticker)) return undefined;
  const suffix = market === 'IN' ? ({ NSE: '.NS', BSE: '.BO' } as Record<string, string>)[identity.exchange] : undefined;
  if (market === 'IN' && !suffix) return undefined;
  if (market === 'US' && !['US', 'NASDAQ', 'NYSE', 'AMEX'].includes(identity.exchange)) return undefined;
  const query = new URLSearchParams({ token: LOGO_DEV_KEY, size: '64', format: 'png', fallback: '404' });
  return 'https://img.logo.dev/ticker/' + encodeURIComponent(identity.ticker + (suffix ?? '')) + '?' + query.toString();
}

// A conservative per-page soft limit on new CDN URLs; the provider enforces
// the real account/IP caps. Repeated URLs can use the native browser cache.
// Failed URLs cool down on this page, with no automatic retries or prefetch.
const admittedUrls = new Map<string, number>();
const failedUrls = new Map<string, number>();
export function admitLogoDevRequest(src: string, now = Date.now()): boolean {
  for (const [url, at] of admittedUrls) if (now - at >= 60_000) admittedUrls.delete(url);
  for (const [url, at] of failedUrls) if (now - at >= 300_000) failedUrls.delete(url);
  if (failedUrls.has(src)) return false;
  if (admittedUrls.has(src)) return true;
  if (admittedUrls.size >= 60) return false;
  admittedUrls.set(src, now);
  return true;
}
function markLogoDevFailure(src: string) {
  if (failedUrls.size >= 300) {
    const oldest = failedUrls.keys().next().value;
    if (oldest !== undefined) failedUrls.delete(oldest);
  }
  failedUrls.set(src, Date.now());
}

const TONES = [
  'bg-slate-800 border-slate-600 text-slate-200',
  'bg-sky-950 border-sky-800 text-sky-200',
  'bg-violet-950 border-violet-800 text-violet-200',
  'bg-indigo-950 border-indigo-800 text-indigo-200',
  'bg-cyan-950 border-cyan-800 text-cyan-200',
] as const;

function toneFor(identity: string) {
  let hash = 0;
  for (const char of identity) hash = (Math.imul(hash, 31) + char.charCodeAt(0)) >>> 0;
  return TONES[hash % TONES.length];
}

/**
 * Existing same-origin assets first; optional Logo.dev CDN for visible qualified
 * symbols only. Every missing/loading/error state has a
 * same-size stock-symbol badge (explicitly not an issuer logo).
 */
export const StockLogo: React.FC<StockLogoProps> = ({ symbol, market, exchange, size = 28, decorative = true }) => {
  const { ticker, exchange: resolvedExchange, asset } = stockLogoIdentity(symbol, market, exchange);
  const localSrc = asset ? import.meta.env.BASE_URL + 'stock-logos/' + asset : undefined;
  const remoteSrc = logoDevImageUrl({ ticker, exchange: resolvedExchange, asset }, market);
  const rootRef = useRef<HTMLSpanElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (!remoteSrc || visible || !rootRef.current) return;
    if (typeof IntersectionObserver === 'undefined') { setVisible(true); return; }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) { setVisible(true); observer.disconnect(); }
    }, { threshold: 0.01 });
    observer.observe(rootRef.current);
    return () => observer.disconnect();
  }, [remoteSrc, visible]);
  const [admittedSrc, setAdmittedSrc] = useState<string>();
  useEffect(() => {
    if (!localSrc && remoteSrc && visible && admitLogoDevRequest(remoteSrc)) setAdmittedSrc(remoteSrc);
    else setAdmittedSrc(undefined);
  }, [localSrc, remoteSrc, visible]);
  const src = localSrc ?? (visible && admittedSrc === remoteSrc ? remoteSrc : undefined);
  const external = Boolean(src && src === remoteSrc);
  const [imageState, setImageState] = useState<{ src: string; state: 'loaded' | 'failed' } | null>(null);
  const loaded = Boolean(src && imageState?.src === src && imageState.state === 'loaded');
  const failed = Boolean(src && imageState?.src === src && imageState.state === 'failed');
  const badge = ticker.replace(/[^A-Z0-9]/g, '').slice(0, 2) || '?';
  const label = loaded ? `${ticker} issuer logo` : src && !failed ? `${ticker} symbol badge — logo loading` : `${ticker || symbol} symbol badge — issuer logo unavailable`;

  return <span
    data-stock-logo={loaded ? 'asset' : src && !failed ? 'loading' : 'fallback'}
    data-stock-logo-symbol={ticker}
    data-stock-logo-provider={loaded ? (external ? 'logo.dev' : 'local') : undefined}
    ref={rootRef}
    title={label}
    aria-hidden={decorative || undefined}
    role={decorative ? undefined : 'img'}
    aria-label={decorative ? undefined : label}
    className={`relative inline-flex shrink-0 items-center justify-center rounded-full border overflow-hidden align-middle leading-none select-none ${loaded ? 'bg-white border-slate-300' : toneFor(market + ':' + resolvedExchange + ':' + ticker)}`}
    style={{ width: size, height: size, fontSize: Math.round(size * .34) }}
  >
    {!loaded && <span className="font-mono font-bold tracking-tight">{badge}</span>}
    {src && !failed && <img
      key={src}
      src={src}
      alt=""
      width={size}
      height={size}
      loading="lazy"
      decoding="async"
      referrerPolicy={external ? 'origin' : 'no-referrer'}
      draggable={false}
      className={`absolute inset-0 h-full w-full object-contain p-0.5 ${loaded ? 'opacity-100' : 'opacity-0'}`}
      onLoad={() => setImageState({ src, state: 'loaded' })}
      onError={() => { if (external) markLogoDevFailure(src); setImageState({ src, state: 'failed' }); }}
    />}
  </span>;
};
