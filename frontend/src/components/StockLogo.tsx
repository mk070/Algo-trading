import React, { useState } from 'react';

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

/** Do not resolve missing/contradictory exchange metadata by guessing. */
export function stockLogoIdentity(symbol: string, market: 'IN' | 'US', exchange?: string | null): DisplayIdentity {
  const raw = symbol.trim().toUpperCase();
  const prefix = raw.match(/^(NSE|BSE|NASDAQ|NYSE|AMEX):/);
  const bare = prefix ? raw.slice(prefix[0].length) : raw;
  const suffix = bare.match(/\.(NS|BO)$/);
  const ticker = suffix ? bare.slice(0, -suffix[0].length) : bare;
  const declared = exchange?.trim().toUpperCase() ?? '';
  const suffixExchange = suffix ? (suffix[1] === 'NS' ? 'NSE' : 'BSE') : '';
  const claims = [prefix?.[1] ?? '', suffixExchange, declared].filter(Boolean);
  const conflict = new Set(claims).size > 1;
  const resolved = !conflict ? claims[0] ?? '' : '';
  const trustedNse = market === 'IN' && resolved === 'NSE' && /^[A-Z0-9&_-]+$/.test(ticker);
  const asset = trustedNse && Object.prototype.hasOwnProperty.call(NSE_LOGOS, ticker) ? NSE_LOGOS[ticker] : undefined;
  return { ticker, exchange: resolved, asset };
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
 * Same-origin assets only; no network lookup, hotlink, provider request or CDN
 * disclosure of an owner's watchlist. Every missing/loading/error state has a
 * same-size stock-symbol badge (explicitly not an issuer logo).
 */
export const StockLogo: React.FC<StockLogoProps> = ({ symbol, market, exchange, size = 28, decorative = true }) => {
  const { ticker, exchange: resolvedExchange, asset } = stockLogoIdentity(symbol, market, exchange);
  const src = asset ? import.meta.env.BASE_URL + 'stock-logos/' + asset : undefined;
  const [imageState, setImageState] = useState<{ src: string; state: 'loaded' | 'failed' } | null>(null);
  const loaded = Boolean(src && imageState?.src === src && imageState.state === 'loaded');
  const failed = Boolean(src && imageState?.src === src && imageState.state === 'failed');
  const badge = ticker.replace(/[^A-Z0-9]/g, '').slice(0, 2) || '?';
  const label = loaded ? `${ticker} issuer logo` : src && !failed ? `${ticker} symbol badge — logo loading` : `${ticker || symbol} symbol badge — issuer logo unavailable`;

  return <span
    data-stock-logo={loaded ? 'asset' : src && !failed ? 'loading' : 'fallback'}
    data-stock-logo-symbol={ticker}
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
      referrerPolicy="no-referrer"
      draggable={false}
      className={`absolute inset-0 h-full w-full object-contain p-0.5 ${loaded ? 'opacity-100' : 'opacity-0'}`}
      onLoad={() => setImageState({ src, state: 'loaded' })}
      onError={() => setImageState({ src, state: 'failed' })}
    />}
  </span>;
};
