"""Explicit effective Swing research parameters; never mutate the canonical registry."""
import math

# (label, min, max, step, integer) for parameters used by the historical engine.
FIELDS = {
    "ema_len": ("EMA period", 5, 60, 1, True),
    "rsi_len": ("RSI period", 2, 30, 1, True),
    "rsi_dip_below": ("RSI dip below", 10, 70, 1, False),
    "touch_tolerance_pct": ("EMA touch tolerance (%)", 0.1, 5, 0.1, False),
    "stop_atr_mult": ("Stop distance (ATR multiple)", 0.5, 4, 0.1, False),
    "donchian_len": ("Donchian period", 5, 120, 1, True),
    "vol_multiplier": ("Volume multiple", 0.5, 4, 0.1, False),
    "lookback": ("Breakout lookback", 5, 252, 1, True),
    "rsi_oversold": ("RSI oversold threshold", 1, 40, 1, False),
    "consecutive_down": ("Consecutive down closes", 2, 10, 1, True),
    "bb_len": ("Bollinger period", 5, 80, 1, True),
    "bb_std": ("Bollinger standard deviations", 1, 4, 0.1, False),
    "min_gap_pct": ("Minimum gap (%)", 0.25, 8, 0.25, False),
    "lookback_days": ("High breakout lookback", 63, 252, 1, True),
    "nr_bars": ("Narrow range period", 2, 30, 1, True),
    "ema_fast": ("Fast EMA period", 2, 60, 1, True),
    "ema_slow": ("Slow EMA period", 5, 120, 1, True),
}
KEYS = {
    "S01": ("ema_len", "rsi_len", "rsi_dip_below", "touch_tolerance_pct", "stop_atr_mult"),
    "S02": ("donchian_len", "vol_multiplier", "stop_atr_mult"),
    "S03": ("lookback", "vol_multiplier", "stop_atr_mult"),
    "S04": ("rsi_len", "rsi_oversold"),
    "S05": ("consecutive_down", "stop_atr_mult"),
    "S06": ("bb_len", "bb_std", "stop_atr_mult"),
    "S07": ("min_gap_pct", "vol_multiplier", "stop_atr_mult"),
    "S08": ("lookback_days", "vol_multiplier", "stop_atr_mult"),
    "S09": ("nr_bars", "stop_atr_mult"),
    "S10": ("ema_fast", "ema_slow", "vol_multiplier", "stop_atr_mult"),
}


def parameter_specs(strategy_id, base):
    return [{"key": key, "label": FIELDS[key][0], "min": FIELDS[key][1], "max": FIELDS[key][2],
             "step": FIELDS[key][3], "integer": FIELDS[key][4], "default": base[key]}
            for key in KEYS.get(strategy_id, ()) if key in base]


def research_parameters(strategy_id, base, overrides):
    if not overrides:
        raise ValueError("Choose at least one editable parameter")
    specs = {item["key"]: item for item in parameter_specs(strategy_id, base)}
    merged = dict(base)
    for key, value in overrides.items():
        spec = specs.get(key)
        if spec is None:
            raise ValueError(f"{key} is not editable in this historical strategy")
        if type(value) not in (int, float) or not spec["min"] <= value <= spec["max"] or not math.isfinite(value):
            raise ValueError(f"{spec['label']} must be between {spec['min']} and {spec['max']}")
        if spec["integer"] and value != int(value):
            raise ValueError(f"{spec['label']} must be a whole number")
        merged[key] = int(value) if spec["integer"] else float(value)
    if strategy_id == "S10" and merged["ema_fast"] >= merged["ema_slow"]:
        raise ValueError("Fast EMA must be shorter than slow EMA")
    if all(merged[k] == base[k] for k in overrides):
        raise ValueError("Change a parameter before running a research variant")
    return merged
