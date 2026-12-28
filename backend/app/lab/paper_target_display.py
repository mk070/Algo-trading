"""Display-only paper target labels; never used by the evaluator or sizing."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import math


def _positive_price(value):
    # Persisted model values are numbers. Reject bool, strings, corrupt or
    # nonpositive inputs instead of coercing them into a trading level.
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() and number > 0 else None
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _display_price(value):
    """Round to two display decimals, not an executable exchange tick."""
    try:
        price = float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        return price if math.isfinite(price) and price > 0 else None
    except (InvalidOperation, ValueError, OverflowError):
        return None


def paper_target_display(entry, stop, *, modeled_target=None):
    """A genuine recorded model target takes precedence when supplied.

    Current LabTomorrowOrder and certified entry lifecycle have no modeled
    target column/fact: callers must not infer one from signal context.
    The 2R price is hypothetical and is NOT a take-profit or model exit.
    """
    entry = _positive_price(entry)
    fixed = _positive_price(modeled_target)
    if entry is not None and fixed is not None and fixed > entry:
        fixed_display = _display_price(fixed)
        if fixed_display is not None:
            return {"kind": "MODEL_TARGET", "price": fixed_display, "fixed_model_target": True}
    # Invalid explicitly supplied model target is unavailable, not a substitute.
    if modeled_target is not None:
        return {"kind": "UNAVAILABLE", "price": None, "fixed_model_target": None}
    stop = _positive_price(stop)
    if entry is not None and stop is not None and entry > stop:
        try:
            reference = _display_price(entry + Decimal(2) * (entry - stop))
        except (InvalidOperation, OverflowError):
            reference = None
        if reference is not None and reference > float(entry):
            return {"kind": "REFERENCE_2R", "price": reference, "fixed_model_target": False}
    return {"kind": "UNAVAILABLE", "price": None, "fixed_model_target": False}


def time_exit_text(holding_days, stop):
    count = (holding_days if isinstance(holding_days, int) and not isinstance(holding_days, bool)
             and holding_days > 0 else None)
    time_exit = f"time exit ({count} session{'s' if count != 1 else ''})" if count is not None else "time exit"
    return f"Model exit: stop or {time_exit}" if _positive_price(stop) is not None else f"Model exit: {time_exit}"
