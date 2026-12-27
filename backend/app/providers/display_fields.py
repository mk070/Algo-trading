"""Conservative display-only quote fields. Missing values are not market events."""
import math


def number_or_none(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def display_fields(quote):
    """Only derive daily movement from a known previous close, never open or trigger.

    Providers currently normalize absent volume to 0, which cannot be distinguished
    from a true zero print. Treat non-positive volume as unavailable in display.
    """
    if quote is None:
        return dict(price=None, change=None, change_pct=None, volume=None,
                    quote_source=None, exchange_ts=None, freshness="UNAVAILABLE", is_realtime=False)
    price = number_or_none(quote.price)
    price = price if price is not None and price > 0 else None
    change = number_or_none(quote.change)
    pct = number_or_none(quote.change_pct)
    prev = number_or_none(quote.prev_close)
    if price is not None and prev is not None and prev > 0:
        if change is None:
            change = price - prev
        if pct is None:
            pct = 100.0 * (price - prev) / prev
    volume = number_or_none(quote.day_volume)
    timestamp = quote.exchange_ts
    return dict(price=price, change=change, change_pct=pct,
                volume=volume if volume is not None and volume > 0 else None,
                quote_source=quote.provider, exchange_ts=timestamp.isoformat() if timestamp else None,
                freshness=quote.freshness, is_realtime=bool(quote.is_realtime))
