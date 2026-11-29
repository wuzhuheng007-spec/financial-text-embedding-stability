"""Signal-day states, coverage and forward-return tables for the S1 main sample and the ENGAGED tier (protocol qqq-x-10y-s1-returns-v2).

Day states (per tier, separate denominators, each the previous state's subset):
  planned      signal days whose window holds at least one planned S1 hour
  with_posts   of those, days with at least one main-sample (or tier) post on a fetched COMPLETE page
  candidate    of those, days with 10 or more known authors (the upper bound of B + S before labels)
  qualifying   of those, days with final B + S >= 10 (pages and labels complete; frozen page-completeness rule), MEETS_10
Independent market episodes: a drawdown or its rebound counts by its frozen event id; every other phase counts by its
contiguous run of trading days (one NARROW run = one episode).

Outcome: h = 10, entry at the t+1 open, exit at the t+10 close, up if the return > +0.1 % (forecast.direction); only mature
outcomes inside one split (forecast.outcomes).
Every row carries three base rates for the same split x phase, each as numerator / denominator:
  base_all      all mature trading days of that split x phase
  base_tier     the mature days that qualify in this row's tier (any bucket)
  base_both     the mature days that qualify in both tiers
Table A (per tier): the tier's own qualifying days by split x phase x p-bucket (and bucket ALL): what each tier covers.
Table B (same days): only the days qualifying in both tiers, each tier's own bucket. Bucket switches on those days are split
by cause: authors filtered out by the tier only, votes of retained authors changed only (their non-tier posts dropped),
or both. A vs B shows the part of the tier difference that comes from different days; within B, from the same day's authors.
Interval: 95 % block bootstrap of p_up(cell) - base_all. Blocks of max(h, 20) consecutive TRADING days are drawn from the
whole mature calendar of the split first; phase and bucket are applied to each draw afterwards, so two drawdowns months
apart never share a block. ENGAGED rows are marked post-hoc sensitivity.
Coverage flag: COVERAGE_THRESHOLD_MET means only that the preset coverage (>= 30 days, >= 6 calendar months, >= 3
independent episodes) is reached; otherwise INSUFFICIENT (证据不足). It says nothing about predictive power, which is read
separately from the held-out splits (VAL, TEST), the increment over base_all and its interval.
"""
from __future__ import annotations

import csv
import random
from collections import Counter, defaultdict
from datetime import date
from statistics import mean

from . import forecast as F
from . import sentiment as SE

PROTOCOL = "qqq-x-10y-s1-returns-v2"
H = F.MAIN_H
MIN_DAYS, MIN_MONTHS, MIN_EPISODES = 30, 6, 3
STATES = ("planned", "with_posts", "candidate", "qualifying")
BUCKETS = ("P1", "P2", "P3", "P4", "ALL")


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


def qualifying(sig, pos) -> dict:
    """{trading-day index: row} of MEETS_10 days."""
    return {pos[r["signal_day"]]: r for r in sig if r["status"] == "MEETS_10" and r["signal_day"] in pos}


def bucket_of(r) -> str:
    return SE.bucket(r["B"] / (r["B"] + r["S"]))


def calendar_blocks(seq: list[int], block: int, rng: random.Random) -> list[list[int]]:
    """One bootstrap draw: blocks of `block` consecutive entries of the calendar sequence `seq` (circular), until len(seq)."""
    n, out, got = len(seq), [], 0
    while got < n:
        s = rng.randrange(n)
        b = [seq[(s + j) % n] for j in range(min(block, n - got))]
        out.append(b); got += len(b)
    return out


def bootstrap_diff(cal: list[int], cell: set, base: set, up: dict, block: int, draws=F.DRAWS, seed=F.SEED):
    """95 % interval of p_up(cell) - p_up(base): draw calendar blocks first, then keep the cell and base days of each draw."""
    if len(cell) < 2 or not base or not cal:
        return None, None
    rng, diffs = random.Random(seed), []
    for _ in range(draws):
        pick = [i for b in calendar_blocks(cal, block, rng) for i in b]
        c = [i for i in pick if i in cell]; bs = [i for i in pick if i in base]
        if c and bs:
            diffs.append(sum(up[i] for i in c) / len(c) - sum(up[i] for i in bs) / len(bs))
    if len(diffs) < draws * 0.5:
        return None, None
    diffs.sort()
    return diffs[int(0.025 * len(diffs))], diffs[int(0.975 * len(diffs)) - 1]


def _rate(ix, up):
    n = len(ix); k = sum(up[i] for i in ix)
    return k, n, (round(k / n, 4) if n else None)


def _table(name, tier, days_bucket: dict, q_tier: set, q_both: set, reg):
    """days_bucket: {index: bucket} of the days this table scores."""
    dates, opn, cls, phase, ep = reg
    out = F.outcomes(dates, opn, cls, H)
    up = {i: int(F.direction(r) == "up") for i, r in out.items()}
    rows = []
    for sp, _, _ in F.SPLITS:
        cal = sorted(i for i in out if F.split_of(dates[i]) == sp)
        if not cal:
            continue
        for st in sorted({phase[i] for i in cal}) + ["ALL"]:
            base = {i for i in cal if st == "ALL" or phase[i] == st}
            bt, bb = base & q_tier, base & q_both
            for bk in BUCKETS:
                cell = {i for i in base if i in days_bucket and (bk == "ALL" or days_bucket[i] == bk)}
                if not cell:
                    continue
                k, n, p = _rate(cell, up)
                ka, na, pa = _rate(base, up); kt, nt, pt = _rate(bt, up); kb, nb, pb = _rate(bb, up)
                lo, hi = bootstrap_diff(cal, cell, base, up, max(H, 20))
                eps = len({ep[i] for i in cell}); mons = len({(dates[i].year, dates[i].month) for i in cell})
                rs = [out[i] for i in cell]
                rows.append({"table": name, "tier": tier, "sensitivity_post_hoc": tier == "ENGAGED", "h": H, "split": sp, "state": st,
                             "bucket": bk, "signal_days": n, "up": k, "down": sum(F.direction(out[i]) == "down" for i in cell),
                             "flat": sum(F.direction(out[i]) == "flat" for i in cell), "p_up": p, "mean_r": round(mean(rs), 5),
                             "base_all_up": ka, "base_all_days": na, "base_all_rate": pa,
                             "base_tier_up": kt, "base_tier_days": nt, "base_tier_rate": pt,
                             "base_both_up": kb, "base_both_days": nb, "base_both_rate": pb,
                             "diff_vs_base_all_pp": round(100 * (p - pa), 2) if p is not None and pa is not None else None,
                             "ci95_lo_pp": None if lo is None else round(100 * lo, 2), "ci95_hi_pp": None if hi is None else round(100 * hi, 2),
                             "independent_episodes": eps, "months": mons,
                             "coverage": "COVERAGE_THRESHOLD_MET" if n >= MIN_DAYS and mons >= MIN_MONTHS and eps >= MIN_EPISODES else "INSUFFICIENT",
                             "held_out_split": sp in ("VAL", "TEST")})
    return rows


def _setup(sig_by_tier, reg):
    dates = reg[0]
    pos = {d.isoformat(): i for i, d in enumerate(dates)}
    q = {t: qualifying(s, pos) for t, s in sig_by_tier.items()}
    both = set(q["MAIN"]) & set(q["ENGAGED"])
    return q, both


def table_a(sig_by_tier: dict, reg) -> list[dict]:
    q, both = _setup(sig_by_tier, reg)
    rows = []
    for tier, d in q.items():
        rows += _table("A_own_days", tier, {i: bucket_of(r) for i, r in d.items()}, set(d), both, reg)
    return rows


def switch_cause(main_votes: dict, eng_votes: dict) -> tuple[int, int]:
    """(authors filtered out by the tier, retained authors whose vote changed)."""
    removed = sum(1 for a in main_votes if a not in eng_votes)
    changed = sum(1 for a, v in eng_votes.items() if a in main_votes and main_votes[a] != v)
    return removed, changed


def table_b(sig_by_tier: dict, reg) -> tuple[list[dict], list[dict], dict]:
    dates, opn, cls, phase, ep = reg
    q, both = _setup(sig_by_tier, reg)
    out = F.outcomes(dates, opn, cls, H)
    rows = []
    for tier in ("MAIN", "ENGAGED"):
        rows += _table("B_same_days", tier, {i: bucket_of(q[tier][i]) for i in both}, set(q[tier]), both, reg)
    by = defaultdict(lambda: Counter())
    moves = defaultdict(Counter)
    for i in sorted(both):
        m, e = q["MAIN"][i], q["ENGAGED"][i]
        bm, be = bucket_of(m), bucket_of(e)
        rem, chg = switch_cause(m.get("_votes") or {}, e.get("_votes") or {})
        cause = "NO_SWITCH" if bm == be else "FILTERED_ONLY" if rem and not chg else "VOTE_CHANGED_ONLY" if chg and not rem else "BOTH" if rem and chg else "UNEXPLAINED"
        for st in (phase[i], "ALL"):
            c = by[(F.split_of(dates[i]), st)]
            c["same_days"] += 1; c["switched"] += bm != be; c[f"cause_{cause}"] += 1
            c["days_with_filtered_authors"] += rem > 0; c["days_with_changed_retained_votes"] += chg > 0
            c["filtered_authors"] += rem; c["changed_retained_votes"] += chg
            if i in out:
                c["mature"] += 1; c["up"] += F.direction(out[i]) == "up"
            moves[(F.split_of(dates[i]), st)][f"{bm}->{be}"] += 1
    sw = []
    for (sp, st), c in sorted(by.items(), key=lambda kv: (kv[0][0] or "", kv[0][1])):
        sw.append({"split": sp, "state": st, "same_days": c["same_days"], "bucket_switched_days": c["switched"],
                   "switch_filtered_authors_only": c["cause_FILTERED_ONLY"], "switch_retained_votes_changed_only": c["cause_VOTE_CHANGED_ONLY"],
                   "switch_both_causes": c["cause_BOTH"], "switch_unexplained": c["cause_UNEXPLAINED"],
                   "days_with_filtered_authors": c["days_with_filtered_authors"], "days_with_changed_retained_votes": c["days_with_changed_retained_votes"],
                   "filtered_authors": c["filtered_authors"], "changed_retained_votes": c["changed_retained_votes"],
                   "mature_h10": c["mature"], "up_h10": c["up"], "down_or_flat_h10": c["mature"] - c["up"],
                   "bucket_moves_main_to_engaged": ";".join(f"{k}={v}" for k, v in sorted(moves[(sp, st)].items()))})
    summ = {"main_qualifying": len(q["MAIN"]), "engaged_qualifying": len(q["ENGAGED"]), "both": len(both),
            "main_only": len(set(q["MAIN"]) - set(q["ENGAGED"])), "engaged_only": len(set(q["ENGAGED"]) - set(q["MAIN"])),
            "same_day_bucket_switches": sum(bucket_of(q["MAIN"][i]) != bucket_of(q["ENGAGED"][i]) for i in both)}
    return rows, sw, summ
