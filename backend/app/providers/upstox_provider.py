import datetime
import gzip
import json
import logging
import math
import time
import threading
from typing import Dict, List, Optional
from urllib.parse import quote as url_quote

import pandas as pd
import requests

from app.providers.base import ProviderHealth, Quote, as_utc_timestamp, classify_quote_freshness, validate_candle_data
from app.providers.request_layer import ProviderRateLimitError, rate_limit_delay
from app.settings import DATA_DIR, settings

logger = logging.getLogger(__name__)

UPSTOX_BASE_URL = "https://api.upstox.com/v2"
UPSTOX_NSE_INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"

INDEX_INSTRUMENT_MAP: Dict[str, str] = {
    "^NSEI": "NSE_INDEX|Nifty 50",
    "NIFTY": "NSE_INDEX|Nifty 50",
    "NIFTY50": "NSE_INDEX|Nifty 50",
    "^BSESN": "BSE_INDEX|SENSEX",
    "SENSEX": "BSE_INDEX|SENSEX",
    "BSESN": "BSE_INDEX|SENSEX",
    "^NSEBANK": "NSE_INDEX|Nifty Bank",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
}


class UpstoxProvider:
    """Upstox API v2 Market Data Provider (Fallback for Indian Equities & Indices).

    Uses Upstox Analytics Token (long-lived, no daily re-authorization) or standard
    access token for real-time quotes and historical daily candles.
    """

    name = "upstox"
    is_realtime = True

    def __init__(self, token: Optional[str] = None):
        def _clean(val: Optional[str]) -> Optional[str]:
            if not val:
                return None
            return str(val).strip().strip('"').strip("'")

        self.token = _clean(
            token
            or getattr(settings, "upstox_analytics_token", None)
            or getattr(settings, "upstox_access_token", None)
        )
        self.instrument_map: Dict[str, str] = {}  # CLEAN_SYMBOL -> NSE_EQ|ISIN
        self.cache_dir = DATA_DIR / "cache" / "upstox"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._instrument_refresh_lock = threading.Lock()
        self._next_instrument_retry = 0.0
        self._load_cached_instruments()

    def is_configured(self) -> bool:
        if not self.token:
            return False
        if "your_" in self.token.lower():
            return False
        return True

    def _headers(self) -> Dict[str, str]:
        return {
            "Accept": "application/json",
            "Authorization": f"Bearer {self.token}",
        }

    def _load_cached_instruments(self) -> None:
        cache_file = self.cache_dir / "nse_instruments.json"
        if not cache_file.exists():
            return
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.instrument_map = data
        except Exception as e:
            logger.warning(f"Failed to load cached Upstox instruments: {e}")

    def _ensure_instruments(self) -> None:
        with self._instrument_refresh_lock:
            self._refresh_instruments_if_needed()

    def _refresh_instruments_if_needed(self) -> None:
        if time.monotonic() < self._next_instrument_retry:
            return
        if self.instrument_map:
            cache_file = self.cache_dir / "nse_instruments.json"
            if not cache_file.exists():
                return
            age_hours = (time.time() - cache_file.stat().st_mtime) / 3600.0
            if age_hours < 24.0:
                return

        # Failed downloads must not block every symbol/quote for another 20 seconds.
        self._next_instrument_retry = time.monotonic() + 60.0
        try:
            resp = requests.get(UPSTOX_NSE_INSTRUMENTS_URL, timeout=20)
            resp.raise_for_status()
            raw = gzip.decompress(resp.content).decode("utf-8")
            items = json.loads(raw)
            mapping: Dict[str, str] = {}
            for item in items:
                if item.get("segment") == "NSE_EQ" and item.get("instrument_type") == "EQ":
                    tsym = (item.get("trading_symbol") or "").strip().upper()
                    ikey = (item.get("instrument_key") or "").strip()
                    if tsym and ikey:
                        mapping[tsym] = ikey
            if mapping:
                self.instrument_map = mapping
                cache_file = self.cache_dir / "nse_instruments.json"
                with open(cache_file, "w", encoding="utf-8") as f:
                    json.dump(mapping, f)
                logger.info(f"Cached {len(mapping)} Upstox NSE_EQ instruments.")
        except Exception as e:
            logger.warning(f"Failed to refresh Upstox NSE instrument master: {e}")

    @staticmethod
    def _clean_symbol(sym: str) -> str:
        return (
            sym.replace(".NS", "")
            .replace(".BO", "")
            .replace("BSE:", "")
            .replace("NSE:", "")
            .strip()
            .upper()
        )

    def get_instrument_key(self, symbol: str) -> Optional[str]:
        if "|" in symbol:
            return symbol
        clean = self._clean_symbol(symbol)
        if clean in INDEX_INSTRUMENT_MAP:
            return INDEX_INSTRUMENT_MAP[clean]
        if symbol.upper().startswith("BSE:") or symbol.upper().endswith(".BO"):
            return None
        if not self.instrument_map:
            self._ensure_instruments()
        return self.instrument_map.get(clean)

    @staticmethod
    def _parse_exchange_ts(raw_ts: object) -> Optional[datetime.datetime]:
        return as_utc_timestamp(raw_ts)

    def quotes(self, symbols: List[str], market: str = "IN") -> Dict[str, Quote]:
        quotes_dict: Dict[str, Quote] = {}
        if market.upper() != "IN" or not self.is_configured() or not symbols:
            return quotes_dict

        self._ensure_instruments()
        key_to_originals: Dict[str, List[str]] = {}
        for sym in symbols:
            ikey = self.get_instrument_key(sym)
            if ikey:
                key_to_originals.setdefault(ikey, []).append(sym)

        if not key_to_originals:
            return quotes_dict

        now = datetime.datetime.now(datetime.timezone.utc)
        all_keys = list(key_to_originals.keys())

        # Upstox supports up to 500 instrument keys per request
        for i in range(0, len(all_keys), 500):
            batch = all_keys[i : i + 500]
            try:
                resp = requests.get(
                    "https://api.upstox.com/v3/market-quote/quotes",
                    params={"instrument_key": ",".join(batch)},
                    headers=self._headers(),
                    timeout=10,
                )
                resp.raise_for_status()
                payload = resp.json()
                data = payload.get("data") or {}
            except Exception as e:
                retry_after = rate_limit_delay(e)
                if retry_after is not None:
                    raise ProviderRateLimitError(retry_after) from e
                logger.warning(f"Upstox quotes batch failed: {e}")
                continue

            # Index response entries by instrument_token and normalized colon-key
            by_token: Dict[str, dict] = {}
            for resp_key, item in data.items():
                if not isinstance(item, dict):
                    continue
                tok = item.get("instrument_token")
                if tok:
                    by_token[tok] = item
                by_token[resp_key.replace(":", "|")] = item

            for ikey in batch:
                item = by_token.get(ikey) or by_token.get(ikey.replace("|", ":"))
                if not item:
                    continue
                last_price = float(item.get("last_price") or 0.0)
                if last_price <= 0:
                    continue

                ohlc = item.get("ohlc") or {}
                def actual_number(value, *, positive=False):
                    try:
                        number = float(value)
                        return number if math.isfinite(number) and (not positive or number > 0) else None
                    except (ValueError, TypeError, OverflowError):
                        return None
                # V3 explicitly separates previous session close from current OHLC close.
                # The provider's net_change gives a prior close even for some indices.
                chg = actual_number(item.get("net_change"))
                prev_c = actual_number(item.get("prev_close_price"), positive=True)
                if prev_c is None and chg is not None:
                    prev_c = actual_number(last_price - chg, positive=True)
                if chg is None and prev_c is not None:
                    chg = round(last_price - prev_c, 2)
                chg_pct = round(chg / prev_c * 100.0, 2) if chg is not None and prev_c else None

                depth = item.get("depth") or {}
                buys = depth.get("buy") or []
                sells = depth.get("sell") or []
                bid = float(buys[0]["price"]) if buys and buys[0].get("price") is not None else None
                ask = float(sells[0]["price"]) if sells and sells[0].get("price") is not None else None

                # A response arrival time is not a trade timestamp. Unknown time
                # must remain display-only even if the API itself is real-time.
                now = datetime.datetime.now(datetime.timezone.utc)
                # V3 timestamp is response generation time, not last trade time.
                ex_ts = self._parse_exchange_ts(item.get("last_trade_time"))
                freshness = classify_quote_freshness(ex_ts, now, realtime=True)

                for orig_sym in key_to_originals.get(ikey, []):
                    clean_sym = self._clean_symbol(orig_sym)
                    q = Quote(
                        symbol=clean_sym,
                        market="IN",
                        price=last_price,
                        provider=self.name,
                        exchange_ts=ex_ts or now,
                        received_ts=now,
                        freshness=freshness,
                        realtime=True,
                        day_volume=float(item.get("volume") or 0.0),
                        open=actual_number(ohlc.get("open"), positive=True),
                        high=actual_number(ohlc.get("high"), positive=True),
                        low=actual_number(ohlc.get("low"), positive=True),
                        close=actual_number(ohlc.get("close"), positive=True),
                        prev_close=prev_c,
                        change=chg,
                        change_pct=chg_pct,
                        bid=bid,
                        ask=ask,
                        last_price=last_price,
                        source=self.name,
                        timestamp=ex_ts or now,
                        is_realtime=True,
                    )
                    quotes_dict[clean_sym] = q
                    quotes_dict[orig_sym] = q

        return quotes_dict

    def daily_bars(
        self,
        symbols: List[str],
        start: datetime.date,
        end: datetime.date,
        market: str = "IN",
    ) -> Dict[str, pd.DataFrame]:
        results: Dict[str, pd.DataFrame] = {}
        if market.upper() != "IN" or not self.is_configured() or not symbols:
            return results

        self._ensure_instruments()
        from_str = start.isoformat()
        to_str = end.isoformat()

        for sym in symbols:
            ikey = self.get_instrument_key(sym)
            if not ikey:
                continue
            try:
                encoded_key = url_quote(ikey, safe="")
                url = f"{UPSTOX_BASE_URL}/historical-candle/{encoded_key}/day/{to_str}/{from_str}"
                resp = requests.get(url, headers=self._headers(), timeout=15)
                resp.raise_for_status()
                candles = (resp.json().get("data") or {}).get("candles") or []
                if not candles:
                    continue

                rows = []
                for c in candles:
                    # [timestamp, open, high, low, close, volume, oi]
                    if len(c) < 6:
                        continue
                    c_date = datetime.date.fromisoformat(str(c[0])[:10])
                    rows.append(
                        {
                            "date": c_date,
                            "open": float(c[1]),
                            "high": float(c[2]),
                            "low": float(c[3]),
                            "close": float(c[4]),
                            "adj_close": float(c[4]),
                            "volume": float(c[5]),
                            "source": self.name,
                        }
                    )
                if not rows:
                    continue

                df = pd.DataFrame(rows).sort_values("date").drop_duplicates(subset=["date"]).reset_index(drop=True)
                candle_warnings = validate_candle_data(df)
                if candle_warnings:
                    logger.warning(f"Upstox candle validation warnings for {sym}: {candle_warnings}")
                results[sym] = df
            except Exception as e:
                retry_after = rate_limit_delay(e)
                if retry_after is not None:
                    raise ProviderRateLimitError(retry_after) from e
                logger.warning(f"Upstox daily_bars failed for {sym}: {e}")

        return results

    def chart_history_bars(
        self, symbol: str, unit: str, interval: int, start: datetime.date,
        end: datetime.date, *, current_session: bool = False,
    ) -> pd.DataFrame:
        """Read-only V3 chart history; leave existing ingestion V2 behavior untouched.

        The V3 endpoint provides daily history beginning January 2000 (subject to
        actual instrument listing and availability). The caller bounds its range.
        """
        if not self.is_configured():
            raise RuntimeError("Upstox market data not configured")
        if unit not in ("days", "minutes", "weeks") or interval <= 0:
            raise ValueError("Unsupported chart interval")
        self._ensure_instruments()
        ikey = self.get_instrument_key(symbol)
        if not ikey or not ikey.startswith(("NSE_EQ|", "NSE_INDEX|", "BSE_INDEX|", "BSE_EQ|")):
            raise RuntimeError("No exact equity/index instrument")
        encoded_key = url_quote(ikey, safe="")
        base = "https://api.upstox.com/v3/historical-candle"
        path = (f"intraday/{encoded_key}/{unit}/{interval}" if current_session else
                f"{encoded_key}/{unit}/{interval}/{end.isoformat()}/{start.isoformat()}")
        try:
            response = requests.get(f"{base}/{path}", headers=self._headers(), timeout=15)
            response.raise_for_status()
            payload = response.json()
        except Exception as e:
            retry_after = rate_limit_delay(e)
            if retry_after is not None:
                raise ProviderRateLimitError(retry_after) from e
            raise
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise RuntimeError("Upstox chart response unavailable")
        candles = (payload.get("data") or {}).get("candles")
        if not isinstance(candles, list):
            raise RuntimeError("Upstox chart candles unavailable")
        rows = []
        for c in candles:
            if not isinstance(c, (list, tuple)) or len(c) < 6:
                continue
            try:
                stamp = pd.Timestamp(c[0])
                if pd.isna(stamp):
                    continue
                rows.append({
                    "timestamp" if unit == "minutes" else "date":
                        stamp if unit == "minutes" else stamp.date(),
                    "open": float(c[1]), "high": float(c[2]), "low": float(c[3]),
                    "close": float(c[4]), "volume": float(c[5]), "source": self.name,
                })
            except (TypeError, ValueError, OverflowError):
                continue
        return pd.DataFrame(rows)

    def health(self) -> ProviderHealth:
        if not self.is_configured():
            return ProviderHealth(
                name=self.name,
                status="NOT_CONFIGURED",
                is_realtime=True,
                message="UPSTOX_ANALYTICS_TOKEN (or UPSTOX_ACCESS_TOKEN) not configured",
            )
        token_type = "Analytics Token" if getattr(settings, "upstox_analytics_token", None) else "Access Token"
        return ProviderHealth(
            name=self.name,
            status="HEALTHY",
            is_realtime=True,
            message=f"Upstox API v2 ready ({token_type})",
            latency_ms=1.0,
        )
