"""Signal-day attribution for S1 posts and the sampling-day / signal-day coverage funnel (protocol qqq-x-10y-s1-signal-v1).

Attribution follows the frozen sample protocol (coverage.SignalDays): trading day t takes the posts created in
[close(t-1), close(t)); the close is 16:00 America/New_York, 13:00 on an early-close day. A post at or after a close
belongs to the next trading day; weekend and holiday posts belong to the next trading day. Within t's window each post is
tagged by part:
  AFTER_PREV_CLOSE   on the previous trading day's ET date, at or after its close
  NON_TRADING_DAY    on a weekend or holiday ET date
  PRE_OPEN           on t's ET date before 09:30 (so 09:00-09:29 is pre-open)
  REGULAR            on t's ET date from 09:30 to before the close (09:30-09:59 is regular)
The outcome follows the frozen forecast protocol: entry at the regular open of t+1, exit at the close of t+h.

Design coverage: S1 samples one-hour ET slices of trading days only, so the NON_TRADING_DAY part of a window can never be
sampled. A sampled trading day d feeds two signal days: d itself (its hours before the close) and the next trading day
(its hours from the close to midnight). Sampling days and signal days are therefore counted with separate denominators.

Funnel (per signal day): planned sampled hours that fall in the window, of which both queries are COMPLETE; deduplicated
main-sample posts; distinct known authors; posts with a label record (any class, failures included: classification runs
once); B / S / N by the frozen author vote (one vote per author, majority, tie neutral).
Two flags and two counts per day (protocol qqq-x-10y-s1-signal-v2):
  pages_complete        every planned hour of the window paired COMPLETE for both queries
  labels_complete       every post of the day (of this tier) has a label record
  provisional B/S/N     the vote over the posts labelled so far (missing before any label)
  final B/S/N           the same vote, only when pages and labels are both complete; otherwise missing
A provisional count can still fall: one more post from an author can turn that author's vote into a tie (neutral).
Status, in this order:
  MEETS_10              final B + S >= 10
  BELOW_10_OBSERVED     pages complete and (fewer than 10 known authors, which bounds B + S, or final B + S < 10)
  PROVISIONAL_10        provisional B + S >= 10 while pages or labels are incomplete (never counted as qualifying)
  MISSING_PAGES         pages incomplete and not decided above
  MISSING_LABELS        pages complete, 10 or more known authors, labels incomplete
Before classification the reachable upper bound is "known authors >= 10"; only labels give the real count.

Extra tier ENGAGED (protocol qqq-x-10y-s1-tier-engaged-v1, added 2026-11-29 at the owner's request; an added layer, never a
replacement of the main sample): a main-sample post that has likeCount >= 10, or whose author has followers >= 5000.
Both counts are observed at backfill time (2026-11), not as of the post's date; the direction of the historical bias is
unknown (likes can accrue or be removed, accounts can grow, shrink, be suspended or deleted), so the tier is a post-hoc
sensitivity analysis. A missing count is treated as 0 and the posts with a missing field are counted apart. The tier is
built only from pages already fetched; it adds no request.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from . import calendar_us as cal
from . import coverage as C
from . import sentiment as SE

ET = ZoneInfo("America/New_York")
PROTOCOL = "qqq-x-10y-s1-signal-v2"
STATUSES = ("MEETS_10", "BELOW_10_OBSERVED", "PROVISIONAL_10", "MISSING_PAGES", "MISSING_LABELS")
MIN_DIRECTIONAL = 10
TIER_PROTOCOL = "qqq-x-10y-s1-tier-engaged-v1"
TIER_MIN_LIKES, TIER_MIN_FOLLOWERS = 10, 5000


def _num(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def engagement(t: dict) -> dict:
    """likes, followers (None when the field is missing) and which conditions of the ENGAGED tier hold."""
    a = t.get("author") if isinstance(t.get("author"), dict) else {}
    lk, fo = _num(t.get("likeCount")), _num(a.get("followers"))
    by_l, by_f = (lk or 0) >= TIER_MIN_LIKES, (fo or 0) >= TIER_MIN_FOLLOWERS
    return {"likes": lk, "followers": fo, "by_likes": by_l, "by_followers": by_f, "engaged": by_l or by_f}


def tier_sets(sets: dict) -> dict:
    """The same per-unit sets with MAIN kept only for ENGAGED posts; unit statuses are unchanged (a slice stays COMPLETE)."""
    return {k: (v if v is None else {**v, "MAIN": {i: t for i, t in v["MAIN"].items() if engagement(t)["engaged"]}})
            for k, v in sets.items()}


def tier_by_year(units: list[dict], sets: dict, ust: dict) -> list[dict]:
    """Per year over COMPLETE units (either query, deduplicated): main posts and authors against the ENGAGED tier."""
    from .probe_summary import author_id
    by = defaultdict(dict)
    for u in units:
        if ust.get(u["unit_id"], ("",))[0] == "COMPLETE" and sets.get(u["unit_id"]):
            by[u["month"][:4]].update(sets[u["unit_id"]]["MAIN"])
    rows = []
    for y, posts in sorted(by.items()):
        e = {i: engagement(t) for i, t in posts.items()}
        keep = [i for i in posts if e[i]["engaged"]]
        rows.append({"year": y, "main_posts": len(posts), "main_known_authors": len({author_id(t) for t in posts.values()} - {None}),
                     "engaged_posts": len(keep), "engaged_known_authors": len({author_id(posts[i]) for i in keep} - {None}),
                     "by_likes_10": sum(x["by_likes"] for x in e.values()), "by_followers_5000": sum(x["by_followers"] for x in e.values()),
                     "by_both": sum(x["by_likes"] and x["by_followers"] for x in e.values()),
                     "likes_only": sum(x["by_likes"] and not x["by_followers"] for x in e.values()),
                     "followers_only": sum(x["by_followers"] and not x["by_likes"] for x in e.values()),
                     "neither": sum(not x["engaged"] for x in e.values()),
                     "followers_field_missing": sum(x["followers"] is None for x in e.values()),
                     "likes_field_missing": sum(x["likes"] is None for x in e.values()),
                     "engaged_share": round(len(keep) / len(posts), 4) if posts else None})
    return rows


class Attributor:
    def __init__(self, start: date, end: date):
        self.sd = C.SignalDays(start, end)
        self.pos = {d: i for i, d in enumerate(self.sd.days)}

    def assign(self, ts: datetime) -> dict:
        ts = ts.astimezone(timezone.utc)
        t = self.sd.of(ts)
        loc = ts.astimezone(ET)
        ed = loc.date()
        if t is None:
            return {"signal_day": None, "part": "AFTER_CALENDAR_END"}
        if ed == t:
            part = "REGULAR" if cal.open_utc(t) <= ts < cal.close_utc(t) else "PRE_OPEN"
        elif cal.is_trading_day(ed):
            part = "AFTER_PREV_CLOSE"
        else:
            part = "NON_TRADING_DAY"
        i = self.pos[t]
        nxt = self.sd.days[i + 1] if i + 1 < len(self.sd.days) else None
        return {"signal_day": t, "part": part, "et_local": loc, "et_date": ed, "signal_day_close_et": cal.close_time_et(t),
                "early_close_signal_day": t in cal.early_closes(t.year), "entry_day": nxt}

    def exit_day(self, t: date, h: int):
        i = self.pos[t] + h
        return self.sd.days[i] if i < len(self.sd.days) else None

    def window_hours(self, t: date) -> dict:
        """Hours of t's window by part, in half-hour steps (the open is at :30, every close on the hour; real elapsed
        time, so a weekend with the spring clock change has 47 hours)."""
        lo, hi = self.sd.window(t)
        out = defaultdict(float)
        if lo is None:
            return {}
        x = lo
        while x < hi:
            y = min(x + timedelta(minutes=30), hi)
            out[self.assign(x)["part"]] += (y - x).total_seconds() / 3600
            x = y
        return dict(out)


def slice_signal_day(att: Attributor, u: dict) -> date:
    """All S1 slices are whole ET hours and every close is on the hour, so a slice lies in one signal window."""
    a = att.assign(datetime.fromtimestamp(u["since_time"], timezone.utc))["signal_day"]
    b = att.assign(datetime.fromtimestamp(u["until_time"] - 1, timezone.utc))["signal_day"]
    assert a == b, u["slice_id"]
    return a


def funnel(units: list[dict], sets: dict, ust: dict, att: Attributor, labels: dict | None = None,
           first: str = "2016-12", last: str = "2019-12") -> tuple[dict, list[dict], list[dict]]:
    """labels: {post_id: 'bullish'|'bearish'|'neutral'|other}; None means no classification has run."""
    labels = labels or {}
    from .probe_summary import pairs_of, author_id
    pairs = {k: q for k, q in pairs_of(units, ust).items() if first <= next(iter(q.values()))[0]["month"] <= last}
    day_rows = defaultdict(lambda: {"planned_hours": 0, "paired_complete_hours": 0, "bare_complete_hours": 0, "cash_complete_hours": 0,
                                    "truncated_hours": 0, "posts": {}})
    sig = defaultdict(lambda: {"planned_hours": 0, "paired_complete_hours": 0, "posts": {}, "sample_days": set(), "parts": set()})
    for k, q in pairs.items():
        u0 = next(iter(q.values()))[0]
        (cu, cs), (bu, bs) = q.get("Q_CASH", (None, None)), q.get("Q_BARE", (None, None))
        t = slice_signal_day(att, u0)
        dr, sr = day_rows[u0["day"]], sig[t]
        dr["planned_hours"] += 1; sr["planned_hours"] += 1; sr["sample_days"].add(u0["day"])
        sr["parts"].add(att.assign(datetime.fromtimestamp(u0["since_time"], timezone.utc))["part"])
        both = cs == bs == "COMPLETE"
        dr["paired_complete_hours"] += both; sr["paired_complete_hours"] += both
        dr["bare_complete_hours"] += bs == "COMPLETE"; dr["cash_complete_hours"] += cs == "COMPLETE"
        dr["truncated_hours"] += "TRUNCATED" in (cs, bs)
        for uu, ss in ((cu, cs), (bu, bs)):
            if ss == "COMPLETE":
                m = sets[uu["unit_id"]]["MAIN"]; dr["posts"].update(m); sr["posts"].update(m)
    sample_days = []
    for d, r in sorted(day_rows.items()):
        au = {author_id(p) for p in r["posts"].values()} - {None}
        sample_days.append({"sample_day": d, "planned_hours": r["planned_hours"], "paired_complete_hours": r["paired_complete_hours"],
                            "bare_complete_hours": r["bare_complete_hours"], "cash_complete_hours": r["cash_complete_hours"],
                            "truncated_hours": r["truncated_hours"], "posts": len(r["posts"]), "known_authors": len(au)})
    signal_days = []
    for t, r in sorted(sig.items()):
        posts = r["posts"]
        au = {author_id(p) for p in posts.values()} - {None}
        lab = [{"signal_day": t, "author_id": author_id(p), "label_class": labels[i]} for i, p in posts.items()
               if i in labels and author_id(p)]
        labelled = sum(1 for i in posts if i in labels)
        by_author = defaultdict(list)
        for x in lab:
            by_author[x["author_id"]].append(x["label_class"])
        votes = {a: v for a, v in ((a, SE.author_vote(c)) for a, c in by_author.items()) if v}
        pB = pS = pN = None
        if labelled:
            row = SE.daily(lab).get(t, {}); pB, pS, pN = row.get("B", 0), row.get("S", 0), row.get("N", 0)
        pages_ok = r["paired_complete_hours"] == r["planned_hours"]
        labels_ok = labelled == len(posts)
        fB, fS, fN = (pB or 0, pS or 0, pN or 0) if pages_ok and labels_ok else (None, None, None)
        if fB is not None and fB + fS >= MIN_DIRECTIONAL:
            status = "MEETS_10"
        elif pages_ok and (len(au) < MIN_DIRECTIONAL or fB is not None):
            status = "BELOW_10_OBSERVED"
        elif pB is not None and pB + pS >= MIN_DIRECTIONAL:
            status = "PROVISIONAL_10"
        elif not pages_ok:
            status = "MISSING_PAGES"
        else:
            status = "MISSING_LABELS"
        signal_days.append({"signal_day": t.isoformat(), "planned_hours": r["planned_hours"], "paired_complete_hours": r["paired_complete_hours"],
                            "sample_days": len(r["sample_days"]), "parts": "+".join(sorted(r["parts"])), "posts": len(posts),
                            "known_authors": len(au), "upper_bound_reaches_10": len(au) >= MIN_DIRECTIONAL,
                            "pages_complete": pages_ok, "labels_complete": labels_ok, "posts_labelled": labelled,
                            "prov_B": pB, "prov_S": pS, "prov_N": pN, "B": fB, "S": fS, "N": fN, "status": status,
                            "_votes": votes})                  # {author: vote}, in memory only (never written out)
    n_plan_days = len({u["day"] for u in units if first <= u["month"] <= last})
    allp = {}
    for r in day_rows.values():
        allp.update(r["posts"])
    summ = {"planned_sample_days": n_plan_days, "planned_hours": sum(r["planned_hours"] for r in sample_days),
            "paired_complete_hours": sum(r["paired_complete_hours"] for r in sample_days),
            "bare_complete_hours": sum(r["bare_complete_hours"] for r in sample_days),
            "cash_complete_hours": sum(r["cash_complete_hours"] for r in sample_days),
            "truncated_hours": sum(r["truncated_hours"] for r in sample_days),
            "dedup_main_posts": len(allp), "known_authors": len({author_id(p) for p in allp.values()} - {None}),
            "posts_missing_author": sum(1 for p in allp.values() if not author_id(p)),
            "posts_labelled": sum(1 for i in allp if i in labels),
            "signal_days_touched": len(signal_days),
            "signal_days_upper_bound_reaches_10": sum(r["upper_bound_reaches_10"] for r in signal_days),
            "signal_days_by_status": {s: sum(r["status"] == s for r in signal_days) for s in STATUSES},
            "trading_days_in_range": sum(1 for d in att.sd.days if first <= d.isoformat()[:7] <= last)}
    return summ, sample_days, signal_days


def design_parts(att: Attributor, first: date, last: date) -> dict:
    """Hours of every signal window in [first, last] by part, and how many windows contain non-trading-day hours."""
    tot = defaultdict(float); n = 0; with_nt = 0; early = 0
    for t in att.sd.days:
        if not (first <= t <= last):
            continue
        h = att.window_hours(t)
        if not h:
            continue
        n += 1; with_nt += h.get("NON_TRADING_DAY", 0) > 0; early += t in cal.early_closes(t.year)
        for k, v in h.items():
            tot[k] += v
    return {"signal_windows": n, "windows_with_non_trading_hours": with_nt, "early_close_signal_days": early,
            "hours_by_part": {k: round(v, 1) for k, v in sorted(tot.items())},
            "share_not_samplable": round(tot["NON_TRADING_DAY"] / sum(tot.values()), 4) if tot else None}
