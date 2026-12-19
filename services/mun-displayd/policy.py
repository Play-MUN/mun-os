"""Panel care's policy for mun-displayd: its values, the bounds a
configuration may take, and the check of a whole policy.

The bounds keep care on: no idle deadline past ten minutes, no static check
slower than a minute, no contrast past the ceiling. The defaults are the only
values watched on the panel. A policy is checked whole, defaults included,
before the panel's device is opened; ValueError says what is wrong."""
import math
from typing import Any, Callable, Dict, List, Tuple

from panel import AGE_MAX, CONTRAST_CEILING, FPS, PIXELS, sweep_length
from scenes import NAME

POLICY: Dict[str, Any] = {
    "contrast": 12,          # normal: the player's level until one is kept
    "dim_after": 30.0, "dim_ramp": 10.0,
    "dim_contrast": 6,       # night, and where idle dims to; never above the player's level
    "off_after": 120.0,
    "static_after": 10.0, "saver": "stars",
    "region_after": 20.0, "region_level": 8, "region_pixels": 64, "region_dim": 0.5,
    "shift_every": 30.0,
    "sample_every": 0.5,
    "sweep_time": 1.6, "sleep_sweep": 1, "sweep_every": 1800.0,
    "welcome_for": 8.0,      # the greeting's welcome stays up this long, then the panel goes dark (player.py)
    "retries": 3, "retry_delay": 0.05,
}

# Every number of the policy: (type, lowest, highest). Zero is inside a range
# only where it means something, said beside it.
RANGES: Dict[str, Tuple[type, float, float]] = {
    "contrast": (int, 1, CONTRAST_CEILING),
    "dim_after": (float, 5.0, 600.0),     # at or past off_after: the panel goes dark without dimming first
    "dim_ramp": (float, 0.0, 60.0),       # 0: one step
    "dim_contrast": (int, 1, CONTRAST_CEILING),
    "off_after": (float, 30.0, 600.0),
    "static_after": (float, 2.0, 60.0),
    "region_after": (float, 2.0, 60.0),
    "region_level": (int, 1, 15),
    "region_pixels": (int, 1, PIXELS),
    "region_dim": (float, 0.0, 1.0),      # 0: a static region goes dark; 1: it is left as it is
    "shift_every": (float, 0.0, 600.0),   # 0: never shift
    "sample_every": (float, 1 / FPS, 2.0),
    "sweep_time": (float, 0.1, 10.0),
    "sleep_sweep": (int, 0, 1),           # 1: the sweep at the idle deadline, over a picture or a dark panel
    "sweep_every": (float, 0.0, 3600.0),  # care's sweep when nothing is played (player.py); 0: never
    "welcome_for": (float, 5.0, 10.0),    # seconds from the welcome's first frame
    "retries": (int, 0, 10),              # 0: a device error stops the service at once
    "retry_delay": (float, 0.0, 1.0),
}
# Seconds of waiting between recovery attempts, all of them together (the
# delay doubles). With the defaults the attempts wait 0.35 s in all.
RETRY_TOTAL_MAX = 5.0

# Combinations that would make a value mean something else: (broken?, why).
COMBINATIONS: List[Tuple[Callable[[Dict[str, Any]], bool], Callable[[Dict[str, Any]], str]]] = [
    (lambda p: bool(p["sleep_sweep"]) and sweep_length(p["sweep_time"]) >= p["off_after"],
     lambda p: "the sleep sweep (%.2f s) does not fit before off_after" % sweep_length(p["sweep_time"])),
    (lambda p: p["sample_every"] > p["static_after"],
     lambda p: "sample_every must not exceed static_after"),
    (lambda p: not 1 <= p["region_after"] / p["sample_every"] <= AGE_MAX,
     lambda p: "region_after must be 1..%d samples of sample_every" % AGE_MAX),
    (lambda p: bool(p["sweep_every"]) and p["sweep_every"] < 2 * sweep_length(p["sweep_time"]),
     lambda p: "sweep_every must be 0 or at least twice a sweep (%.2f s)" % (2 * sweep_length(p["sweep_time"]))),
    (lambda p: p["retry_delay"] * (2 ** p["retries"] - 1) > RETRY_TOTAL_MAX,
     lambda p: "retries with retry_delay would wait more than %g s" % RETRY_TOTAL_MAX),
]


def _number(key: str, value: object) -> float:
    kind, low, high = RANGES[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("%s must be a number" % key)
    if kind is int and not isinstance(value, int):
        raise ValueError("%s must be a whole number" % key)
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError("%s must be %g..%g, not %r" % (key, low, high, value))
    return kind(value)


def _saver(value: object) -> str:
    if not isinstance(value, str) or (value and not NAME.match(value)):
        raise ValueError("saver must be a scene name (letters, digits, - and _) or empty for none")
    return value


def validate(policy: Dict[str, Any]) -> Dict[str, Any]:
    """The policy checked whole and returned with its numbers in their types."""
    unknown = sorted(set(policy) - set(POLICY))
    if unknown:
        raise ValueError("unknown policy key %s" % ", ".join(unknown))
    checked = {key: _saver(policy.get(key, default)) if key == "saver" else _number(key, policy.get(key, default))
               for key, default in POLICY.items()}
    for broken, why in COMBINATIONS:
        if broken(checked):
            raise ValueError(why(checked))
    return checked


def parse_policy(text: str) -> Dict[str, Any]:
    """--policy's KEY=VALUE[,KEY=VALUE...] over the defaults, checked whole (validate)."""
    given: Dict[str, Any] = {}
    for item in filter(None, text.split(",")):
        key, sep, value = item.partition("=")
        if not sep or key not in POLICY:
            raise ValueError("unknown policy item %r" % item)
        if key in given:
            raise ValueError("%s given twice" % key)
        if key == "saver":
            given[key] = value
            continue
        kind = RANGES[key][0]
        try:
            given[key] = int(value, 10) if kind is int else float(value)
        except ValueError:
            raise ValueError("%s=%r is not a %s" % (key, value, "whole number" if kind is int else "number")) from None
    return validate(dict(POLICY, **given))
