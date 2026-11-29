"""Read an atomically published aggregate beside the stance store; return only public numeric fields."""
import json
import math
from datetime import date

from .bear_history import months


def _price(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def read(path):
    try:
        if path.stat().st_size > 100_000:
            return None
        blob = json.loads(path.read_bytes())
        end = date.fromisoformat(blob["asOf"])
        method = blob["method"]
        if method not in ("s1-bare-author-month-text-review-v1", "s1-bare-author-month-final-v1"):
            return None
        expected = months(end.isoformat())
        if [r["month"] for r in blob["months"]] != expected:
            return None
        out = []
        for r in blob["months"]:
            counts = {k: r[k] for k in ("hours", "authors", "bull", "bear", "neutral", "unknown")}
            if not all(type(v) is int and v >= 0 for v in counts.values()):
                return None
            votes = sum(counts[k] for k in ("bull", "bear", "neutral", "unknown"))
            if votes > counts["authors"] or (method.endswith("review-v1") and votes > 16):
                return None
            day, value = r["priceDate"], r["close"]
            if day is None and value is None:
                pass
            elif not (_price(value) and day.startswith(r["month"] + "-") and date.fromisoformat(day) <= end):
                return None
            out.append(dict(month=r["month"], **counts, priceDate=day, close=value))
        prices = {day: price for day, price in blob["displayCloses"].items()
                  if expected[0] <= day[:7] and date.fromisoformat(day) <= end and _price(price)}
        return dict(asOf=end.isoformat(), method=method, months=out, displayCloses=prices)
    except (AttributeError, ValueError, OSError, KeyError, TypeError, OverflowError):
        return None
