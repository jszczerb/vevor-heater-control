"""What the bridge's touch panel gets from this box now and then: the time and the weather outside.

The weather is the App Hub's own, for this house. The board asks the internet for nothing and knows no place.
"""

from __future__ import annotations

import math
import struct
import time
from datetime import datetime
from zoneinfo import ZoneInfo


def number(v, low: int, high: int) -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return max(low, min(high, round(v)))


def tidy(w) -> dict | None:
    """The hub's weather, checked: temperatures in °F, or None when there's nothing to show."""
    try:
        now, day = w["now"], w["days"][0]
        out = {"at": float(w["at"]), "zone": w.get("zone"), "day": now.get("day") is not False, "temp": number(now["temp"], -99, 150),
               "code": number(now.get("code"), 0, 99), "chance": number(day.get("chance"), 0, 100),
               **{k: number(v, -99, 150) for k, v in (("feels", now.get("feels")), ("high", day.get("high")), ("low", day.get("low")))}}
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return None
    if out["temp"] is None or out["code"] is None:
        return None
    for k in ("feels", "high", "low"):
        out[k] = out["temp"] if out[k] is None else out[k]
    return out


def clock(zone, now: float) -> int:
    """The time on the wall there, in seconds. A box can be set to another time zone, so the weather's one comes first."""
    try:
        d = datetime.fromtimestamp(now, ZoneInfo(zone))
    except (ValueError, TypeError, OSError):          # no zone, or one this Ubuntu doesn't know
        d = datetime.fromtimestamp(now).astimezone()
    return int(now + d.utcoffset().total_seconds())


def message(weather: dict | None, room: int | None = None, now: float | None = None) -> bytes:
    """See panel_info in the bridge's program. room: °F from a room sensor, for later."""
    now = time.time() if now is None else now
    w = weather or {}
    age = max(0, min(65535, int((now - w["at"]) / 60))) if w else 0
    return struct.pack("<BBIhhhhBBHhH", 1, bool(w) | (room is not None) << 1 | bool(w.get("day")) << 2, clock(w.get("zone"), now) & 0xFFFFFFFF,
                       w.get("temp", 0), w.get("feels", 0), w.get("high", 0), w.get("low", 0), w.get("code", 0),
                       255 if w.get("chance") is None else w["chance"], age, room or 0, 0)
