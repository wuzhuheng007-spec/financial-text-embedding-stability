"""Signal-day states, coverage and forward-return tables for the S1 main sample and the ENGAGED tier (protocol qqq-x-10y-s1-returns-v1).

Day states (per tier, separate denominators, each the previous state's subset):
  planned      signal days whose window holds at least one planned S1 hour
  with_posts   of those, days with at least one main-sample (or tier) post on a fetched COMPLETE page
  candidate    of those, days with 10 or more known authors (the upper bound of B + S before labels)
  qualifying   of those, days with final B + S >= 10 (pages and labels complete), status MEETS_10
Independent market episodes: a drawdown or its rebound counts by its frozen event id; every other phase counts by its
contiguous run of trading days (one NARROW run = one episode). Each state is reported with its episode count.

Table A (per tier): each tier's own qualifying days, by split x phase x p-bucket, h = 10, entry at the t+1 open, exit at the
t+10 close (forecast.table). It answers what each tier can cover.
Table B (same days): only the days that qualify in BOTH tiers. For each day the two buckets are compared (bucket switches),
and the forecast table is run on that one day set with each tier's bucket. The difference between the two tiers in table A
splits into the part from different days (A vs B) and the part from dropping authors on the same day (B main vs B engaged).
ENGAGED is a post-hoc sensitivity analysis (counts observed at backfill time, direction of the historical bias unknown).
Evidence: a cell is OK only with >= 30 days, >= 6 calendar months and >= 3 independent episodes; otherwise INSUFFICIENT.
"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from datetime import date

from . import forecast as F
from . import sentiment as SE

PROTOCOL = "qqq-x-10y-s1-returns-v1"
H = F.MAIN_H
MIN_EPISODES = 3
STATES = ("planned", "with_posts", "candidate", "qualifying")


def load_regimes(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    dates = [date.fromisoformat(r["date"]) for r in rows]
    opn = [float(r["open"]) for r in rows]
    cls = [float(r["close"]) for r in rows]
    phase = [r["phase"] for r in rows]
    ep, run, prev = [], 0, None
    for r in rows:
        if r["event_id"] and r["phase"] in ("DRAWDOWN", "REBOUND"):
            ep.append(f"E{r['event_id']}")
        else:
            if r["phase"] != prev:
                run += 1
            ep.append(f"R{run}:{r['phase']}")
        prev = r["phase"]
    return dates, opn, cls, phase, ep


def states_of(row: dict) -> list[str]:
    s = ["planned"]
    if row["posts"]:
        s.append("with_posts")
        if row["known_authors"] >= SE.MIN_DIRECTIONAL_AUTHORS:
            s.append("candidate")
            if row["status"] == "MEETS_10":
                s.append("qualifying")
    return s


def day_states(sig_by_tier: dict, reg) -> list[dict]:
    """Per tier x year (and ALL): days and independent episodes in each state; denominators are named."""
    dates, _, _, phase, ep = reg
    pos = {d.isoformat(): i for i, d in enumerate(dates)}
    out = []
    for tier, sig in sig_by_tier.items():
        by = defaultdict(lambda: {s: set() for s in STATES})
        eps = defaultdict(lambda: {s: set() for s in STATES})
        for r in sig:
            y = r["signal_day"][:4]
            i = pos.get(r["signal_day"])
            for s in states_of(r):
                for k in (y, "ALL"):
                    by[k][s].add(r["signal_day"])
                    if i is not None:
                        eps[k][s].add(ep[i])
        for k in sorted(by, key=lambda k: (k == "ALL", k)):
            row = {"tier": tier, "year": k}
            prev = None
            for s in STATES:
                n = len(by[k][s])
                row[f"{s}_days"] = n
                row[f"{s}_episodes"] = len(eps[k][s])
                if prev is not None:
                    row[f"{s}_share_of_{prev}"] = round(n / row[f"{prev}_days"], 4) if row[f"{prev}_days"] else None
                prev = s
            out.append(row)
    return out


def _bucket_days(sig, pos):
    bucket, elig = {}, set()
    for r in sig:
        i = pos.get(r["signal_day"])
        if i is None or r["status"] != "MEETS_10":
            continue
        p = r["B"] / (r["B"] + r["S"])
        bucket[i] = SE.bucket(p); elig.add(i)
    return bucket, elig


def _evidence(rows, dates, cell_days, ep):
    for r in rows:
        days = cell_days.get((r["split"], r["state"], r["bucket"]), [])
        r["independent_episodes"] = len({ep[i] for i in days})
        r["months"] = len({(dates[i].year, dates[i].month) for i in days})
        r.pop("event_rounds", None)
        r["evidence"] = "OK" if r["signal_days"] >= 30 and r["months"] >= 6 and r["independent_episodes"] >= MIN_EPISODES else "INSUFFICIENT"
    return rows


def _cells(dates, phase, out, bucket, elig):
    cd = defaultdict(list)
    for i in out:
        if i in elig:
            sp = F.split_of(dates[i])
            for st in (phase[i], "ALL"):
                cd[(sp, st, bucket[i])].append(i)
    return cd


def table_a(sig_by_tier: dict, reg) -> list[dict]:
    dates, opn, cls, phase, ep = reg
    pos = {d.isoformat(): i for i, d in enumerate(dates)}
    state_of = dict(enumerate(phase))
    out = F.outcomes(dates, opn, cls, H)
    rows = []
    for tier, sig in sig_by_tier.items():
        bucket, elig = _bucket_days(sig, pos)
        t = F.table(dates, opn, cls, state_of, bucket, {}, elig, horizons=(H,))
        t = [r for r in t if r["signal_days"]]
        _evidence(t, dates, _cells(dates, phase, out, bucket, elig), ep)
        rows += [{"table": "A_own_days", "tier": tier, "sensitivity": tier == "ENGAGED", **r} for r in t]
    return rows


def table_b(sig_by_tier: dict, reg) -> tuple[list[dict], list[dict], dict]:
    dates, opn, cls, phase, ep = reg
    pos = {d.isoformat(): i for i, d in enumerate(dates)}
    state_of = dict(enumerate(phase))
    out = F.outcomes(dates, opn, cls, H)
    bm, em = _bucket_days(sig_by_tier["MAIN"], pos)
    be, ee = _bucket_days(sig_by_tier["ENGAGED"], pos)
    both = em & ee
    rows = []
    for tier, bk in (("MAIN", bm), ("ENGAGED", be)):
        t = [r for r in F.table(dates, opn, cls, state_of, bk, {}, both, horizons=(H,)) if r["signal_days"]]
        _evidence(t, dates, _cells(dates, phase, out, bk, both), ep)
        rows += [{"table": "B_same_days", "tier": tier, "sensitivity": tier == "ENGAGED", **r} for r in t]
    sw = []
    by = defaultdict(lambda: {"same_days": 0, "bucket_switched": 0, "mature_h10": 0, "up_h10": 0, "episodes": set(), "moves": Counter()})
    for i in sorted(both):
        sp = F.split_of(dates[i])
        for st in (phase[i], "ALL"):
            c = by[(sp, st)]
            c["same_days"] += 1; c["bucket_switched"] += bm[i] != be[i]; c["episodes"].add(ep[i])
            c["moves"][f"{bm[i]}->{be[i]}"] += 1
            if i in out:
                c["mature_h10"] += 1; c["up_h10"] += F.direction(out[i]) == "up"
    for (sp, st), c in sorted(by.items(), key=lambda kv: (kv[0][0] or "", kv[0][1])):
        base = [i for i in out if F.split_of(dates[i]) == sp and (st == "ALL" or phase[i] == st)]
        sw.append({"split": sp, "state": st, "same_days": c["same_days"], "bucket_switched_days": c["bucket_switched"],
                   "independent_episodes": len(c["episodes"]), "mature_h10": c["mature_h10"], "up_h10": c["up_h10"],
                   "down_or_flat_h10": c["mature_h10"] - c["up_h10"],
                   "p_up_same_days": round(c["up_h10"] / c["mature_h10"], 4) if c["mature_h10"] else None,
                   "base_days": len(base), "base_up_rate": round(sum(F.direction(out[i]) == "up" for i in base) / len(base), 4) if base else None,
                   "bucket_moves_main_to_engaged": ";".join(f"{k}={v}" for k, v in sorted(c["moves"].items()))})
    summ = {"main_qualifying": len(em), "engaged_qualifying": len(ee), "both": len(both), "main_only": len(em - ee), "engaged_only": len(ee - em),
            "same_day_bucket_switches": sum(bm[i] != be[i] for i in both)}
    return rows, sw, summ
