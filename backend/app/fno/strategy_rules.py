"""Bounded structured F&O research strategy templates. No executable user code."""
from copy import deepcopy
import re

MAX_STRATEGIES = 6
TREND = "TREND_BREAKOUT"
OPENING = "OPENING_RANGE"
TEMPLATES = {
    TREND: {
        "id": TREND,
        "name": "Trend breakout with EMA confirmation",
        "description": "Completed 15-minute NIFTY close crosses beyond the preceding high/low and agrees with the EMA.",
        "parameters": [
            {"key": "lookback_bars", "label": "Prior breakout bars (15m)", "min": 5, "max": 40, "default": 20},
            {"key": "ema_period", "label": "EMA period (15m bars)", "min": 20, "max": 60, "default": 50},
        ],
    },
    OPENING: {
        "id": OPENING,
        "name": "Opening range breakout",
        "description": "Completed 15-minute NIFTY close crosses the high/low of the opening range.",
        "parameters": [
            {"key": "opening_bars", "label": "Opening range bars (15m)", "min": 1, "max": 4, "default": 2},
        ],
    },
}

BASE_STRATEGIES = {
    "NIFTY_15M_20BAR_EMA50": ("15m 20-bar breakout / EMA50", TREND),
    "NIFTY_30M_OPEN_RANGE": ("30m opening-range breakout comparator", OPENING),
}
VARIANT_ID = re.compile(r"NIFTY_CUSTOM_[0-9a-f]{32}\Z")


def default_parameters(template):
    return {p["key"]: p["default"] for p in TEMPLATES[template]["parameters"]}


def validate_name(name):
    if type(name) is not str:
        raise ValueError("Strategy name must be text.")
    name = name.strip()
    if not 2 <= len(name) <= 80 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValueError("Strategy name must be 2-80 printable characters.")
    return name


def validate_parameters(template, parameters):
    if template not in TEMPLATES:
        raise ValueError("Unknown reviewed strategy template.")
    if type(parameters) is not dict:
        raise ValueError("Parameters must be an object.")
    specs = TEMPLATES[template]["parameters"]
    if set(parameters) != {p["key"] for p in specs}:
        raise ValueError("Supply precisely the parameters for the selected template.")
    for p in specs:
        v = parameters[p["key"]]
        if type(v) is not int or not p["min"] <= v <= p["max"]:
            raise ValueError(f"{p['key']} must be an integer from {p['min']} to {p['max']}.")
    return dict(parameters)


def default_definitions():
    return [
        {"strategy_id": sid, "name": name, "template": template,
         "parameters": default_parameters(template), "revision": 1, "enabled": True}
        for sid, (name, template) in BASE_STRATEGIES.items()
    ]


def template_catalog():
    return deepcopy(list(TEMPLATES.values()))
