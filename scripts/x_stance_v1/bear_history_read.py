"""Read an atomically published aggregate beside the stance store; return only public numeric fields."""
import json
import math
from datetime import date, timedelta

from .bear_history import MAX_SIDECAR_BYTES, WEEK_REASONS, months, weeks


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
        if path.stat().st_size > MAX_SIDECAR_BYTES:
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


STAGE_INTS = ("hours", "authors", "bull", "bear", "neutral", "unknown", "planned_days", "planned_hours", "incomplete_hours",
              "posts", "posts_to_classify", "posts_classified", "classification_failed", "filtered_posts")


def read_stage(path):
    """The staged weeks of a running S1 pass (a separate file, never the final table). Every week carries FULL or PARTIAL
    and a share, or a reason and no share; a staged week is FULL only when every post that needs a label has one."""
    from .bear_history import STAGE_METHOD, STAGE_REASONS
    try:
        if path.stat().st_size > MAX_SIDECAR_BYTES:
            return None
        blob = json.loads(path.read_bytes())
        end = date.fromisoformat(blob["asOf"])
        meta = blob["stage"]
        if blob["method"] != STAGE_METHOD or meta["kind"] != "STAGE" or meta["status"] != "PARTIAL_NOT_FINAL":
            return None
        if not (type(meta["chunksImported"]) is int and type(meta["chunksTotal"]) is int and 0 < meta["chunksImported"] < meta["chunksTotal"]):
            return None
        info = dict(version=str(meta["version"])[:64], snapshotAt=str(meta["snapshotAt"])[:20], chunksImported=meta["chunksImported"],
                    chunksTotal=meta["chunksTotal"], labelsSha256=str(meta["labelsSha256"])[:64],
                    fill=isinstance(meta.get("fill"), dict) and meta["fill"].get("protocol") == "qqq-x-week-fill-v1")
        if [r["week"] for r in blob["weeks"]] != weeks(end.isoformat()):
            return None
        rows = []
        for r in blob["weeks"]:
            c = {k: r[k] for k in STAGE_INTS}
            c.update({k: r.get(k, 0) for k in ("fill_days", "fill_hours")})   # weeks topped up by the week-fill collection
            if not all(type(v) is int and v >= 0 for v in c.values()):
                return None
            eligible = c["bull"] + c["bear"] + c["neutral"]
            if eligible + c["unknown"] > c["authors"] or c["posts_classified"] > c["posts_to_classify"] or c["posts_to_classify"] > c["posts"] \
                    or c["hours"] + c["incomplete_hours"] != c["planned_hours"] or c["classification_failed"] > c["posts_classified"] \
                    or c["fill_hours"] > c["planned_hours"] or c["fill_days"] > c["planned_days"]:
                return None
            status, reason = r["status"], r["reason"]
            if (status is None) == (reason is None) or status not in (None, "FULL", "PARTIAL") or reason not in (None,) + STAGE_REASONS:
                return None
            if status and (not eligible or c["incomplete_hours"] or (status == "FULL") != (c["posts_classified"] == c["posts_to_classify"])):
                return None                                    # a staged point needs eligible authors and complete plan pages
            day, value, first = r["priceDate"], r["close"], date.fromisoformat(r["week"])
            if not (day is None and value is None) and not (
                    _price(value) and first <= date.fromisoformat(day) <= min(end, first + timedelta(days=6))):
                return None
            if c["fill_hours"] and not info["fill"]:
                return None                                    # a filled week needs the fill collection named in the meta
            rows.append(dict(week=r["week"], **c, status=status, reason=reason, priceDate=day, close=value))
        return dict(asOf=end.isoformat(), method=blob["method"], stage=info, weeks=rows)
    except (AttributeError, ValueError, OSError, KeyError, TypeError, OverflowError):
        return None


def with_weeks(main, stage):
    """The page's weeks: the final table's own weeks when it has valid ones; otherwise the staged weeks of the same as-of
    day, marked as staged. The monthly panel is never taken from the staged file."""
    if main is None:
        return None
    if main.get("weeks"):
        return dict(main, weeksSource="FINAL")
    if stage is not None and stage["asOf"] == main["asOf"]:
        return dict(main, weeks=stage["weeks"], weeksSource="STAGE", weeksStage=stage["stage"])
    return main
