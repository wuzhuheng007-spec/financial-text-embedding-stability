"""Read an atomically published aggregate beside the stance store; return only public numeric fields."""
import json
import math
from datetime import date, timedelta

from .bear_history import WEEK_REASONS, months, weeks


def _price(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


from .bear_history import FINAL_EXTRA as EXTRA


def _final_extra(r, counts, method):
    """The final build's per-period extras (noise-filtered posts, likes of bullish and bearish posts, long-post votes):
    all or none, only from the final build, non-negative integers, long votes within the period's authors."""
    present = [k for k in EXTRA if k in r]
    if not present:
        return {}
    if len(present) != len(EXTRA) or method != "s1-bare-author-month-final-v1":
        return None
    more = {k: r[k] for k in EXTRA}
    if not all(type(v) is int and v >= 0 for v in more.values()):
        return None
    if more["long_bull"] + more["long_bear"] + more["long_neutral"] > counts["authors"]:
        return None
    if more["raw_bull"] + more["raw_bear"] + more["raw_neutral"] + more["raw_unknown"] != more["raw_authors"] or             more["raw_authors"] - more["authors_dropped"] != counts["authors"] or more["bear_dropped"] > more["authors_dropped"]:
        return None                                       # before and after the filter must describe the same authors
    if (more["bull_posts"] == 0 and more["bull_likes"]) or (more["bear_posts"] == 0 and more["bear_likes"]):
        return None
    return more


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
            more = _final_extra(r, counts, method)
            if more is None:
                return None
            out.append(dict(month=r["month"], **counts, **more, priceDate=day, close=value))
        week_rows = None
        if "weeks" in blob:                                   # only the final full-S1 build has weeks
            if method != "s1-bare-author-month-final-v1" or [r["week"] for r in blob["weeks"]] != weeks(end.isoformat()):
                return None
            week_rows = []
            for r in blob["weeks"]:
                counts = {k: r[k] for k in ("hours", "authors", "bull", "bear", "neutral", "unknown")}
                if not all(type(v) is int and v >= 0 for v in counts.values()):
                    return None
                if sum(counts[k] for k in ("bull", "bear", "neutral", "unknown")) > counts["authors"] or (counts["hours"] == 0 and counts["authors"]):
                    return None
                day, value, first = r["priceDate"], r["close"], date.fromisoformat(r["week"])
                if not (day is None and value is None) and not (
                        _price(value) and first <= date.fromisoformat(day) <= min(end, first + timedelta(days=6))):
                    return None
                extra = {k: r[k] for k in ("planned_days", "planned_hours", "posts") if k in r}
                if not all(type(v) is int and v >= 0 for v in extra.values()):
                    return None
                reason = r.get("reason")
                has_share = counts["bull"] + counts["bear"] + counts["neutral"] > 0
                if reason not in (None,) + WEEK_REASONS or (reason is not None) == has_share and "reason" in r:
                    return None                                   # a reason exactly when there is no share
                if extra.get("planned_hours") == 0 and counts["hours"]:
                    return None
                more = _final_extra(r, counts, method)
                if more is None:
                    return None
                week_rows.append(dict(week=r["week"], **counts, **extra, **more, **({"reason": reason} if "reason" in r else {}), priceDate=day, close=value))
        prices = {day: price for day, price in blob["displayCloses"].items()
                  if expected[0] <= day[:7] and date.fromisoformat(day) <= end and _price(price)}
        result = dict(asOf=end.isoformat(), method=method, months=out, displayCloses=prices)
        if "filter" in blob:                                  # noise filter and likes cap of the final build
            if method != "s1-bare-author-month-final-v1" or blob["filter"] not in ("noise-filter-v1",):
                return None
            meta = {k: blob[k] for k in ("likeCap", "longWords", "filtered_posts", "posts", "repeatedHindsightOnly")}
            if not all(type(v) is int and v >= 0 for v in meta.values()) or meta["filtered_posts"] > meta["posts"]:
                return None
            result.update(filter=blob["filter"], repeatRule=str(blob.get("repeatRule", ""))[:200], **meta)
        if week_rows is not None:
            result["weeks"] = week_rows
        return result
    except (AttributeError, ValueError, OSError, KeyError, TypeError, OverflowError):
        return None
