"""Ten-year S1 signal days: market phase x frozen p bucket (p = B / (B + S), P1 [0,1/3) P2 [1/3,1/2) P3 [1/2,2/3) P4 [2/3,1]),
10-day QQQ direction (forecast-v1: r = close[t+10] / open[t+1] - 1, up > +0.1 %, down < -0.1 %). Descriptive and
EXPLORATORY (the days were scored once on interim labels). Phases come from qqq-x-10y-regimes-v1; DRAWDOWN / REBOUND are
known at the signal-day close, but the episode boundaries are a historical description, not a live signal.

Per cell: up, down, flat, n, P(up), same-phase base rate (all signal days of that phase in the same scope), difference in
percentage points, 95 % interval of the difference (moving blocks of 20 trading days on the trading calendar, circular,
2000 draws, seed 20261128), calendar months and independent episodes; cells with n < 30 or fewer than 6 months are marked
INSUFFICIENT (forecast-v1 evidence rule).

  python -B -m scripts.qqq_x_10y.phase_bins --days DAYS.csv --calendar regime_daily_private.csv --out OUT.csv [--scope ALL|DEV|VAL|TEST]"""
from __future__ import annotations

import argparse
import csv
import random
from pathlib import Path

PHASES = ("NARROW", "DRAWDOWN", "REBOUND", "OTHER")
BUCKETS = ("P1", "P2", "P3", "P4")
FLAT, DRAWS, SEED, BLOCK = 0.001, 2000, 20261128, 20


def bucket(B, S):
    p = B / (B + S)
    return "P1" if p < 1 / 3 else "P2" if p < 1 / 2 else "P3" if p < 2 / 3 else "P4"


def direction(r):
    return "up" if r > FLAT else "down" if r < -FLAT else "flat"


def boot(cal, rows, cell, base, draws=DRAWS, seed=SEED, block=BLOCK):
    pos = {d: i for i, d in enumerate(cal)}
    by = {}
    for r in rows:
        by.setdefault(pos[r["day"]], []).append(r)
    rng = random.Random(seed); n = len(cal); out = []
    rate = lambda xs: sum(x["dir"] == "up" for x in xs) / len(xs) if xs else None
    for _ in range(draws):
        sample = []
        k = 0
        while k < n:
            s0 = rng.randrange(n)
            for j in range(block):
                sample += by.get((s0 + j) % n, [])
            k += block
        a, b = rate([x for x in sample if cell(x)]), rate([x for x in sample if base(x)])
        if a is not None and b is not None:
            out.append(a - b)
    out.sort()
    return [round(100 * out[int(0.025 * len(out))], 1), round(100 * out[int(0.975 * len(out)) - 1], 1)] if len(out) > 100 else None


def table(rows, cal):
    out = []
    for ph in PHASES:
        base = [r for r in rows if r["phase"] == ph]
        if not base:
            continue
        b_up = sum(r["dir"] == "up" for r in base)
        for bk in BUCKETS + ("ALL",):
            cell = base if bk == "ALL" else [r for r in base if r["bucket"] == bk]
            up = sum(r["dir"] == "up" for r in cell); dn = sum(r["dir"] == "down" for r in cell)
            n = len(cell); months = len({r["day"][:7] for r in cell}); eps = len({r["episode"] for r in cell})
            rate = up / n if n else None
            ci = boot(cal, rows, (lambda x, ph=ph, bk=bk: x["phase"] == ph and (bk == "ALL" or x["bucket"] == bk)), lambda x, ph=ph: x["phase"] == ph) \
                if n and bk != "ALL" else None
            out.append(dict(phase=ph, bucket=bk, up=up, down=dn, flat=n - up - dn, n=n, p_up=None if rate is None else round(rate, 4),
                            phase_base_up=b_up, phase_base_n=len(base), phase_base_rate=round(b_up / len(base), 4),
                            diff_pp=None if rate is None or bk == "ALL" else round(100 * (rate - b_up / len(base)), 1),
                            diff_ci95_pp="" if not ci else f"{ci[0]}..{ci[1]}", months=months, episodes=eps,
                            evidence="INSUFFICIENT" if n < 30 or months < 6 else "OK"))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=Path, required=True); ap.add_argument("--calendar", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True); ap.add_argument("--scope", default="ALL")
    a = ap.parse_args(argv)
    rows = []
    with a.days.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["r"] in ("", "None", "nan") or (a.scope != "ALL" and r["split"] != a.scope):
                continue
            B, S = int(r["B"]), int(r["S"])
            rows.append(dict(day=r["day"], split=r["split"], phase=r["phase"], episode=r["episode"], bucket=bucket(B, S), dir=direction(float(r["r"]))))
    with a.calendar.open(encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        key = next(k for k in rd.fieldnames if "date" in k.lower() or k.lower() == "day")
        cal = sorted({r[key] for r in rd})
    lo, hi = min(r["day"] for r in rows), max(r["day"] for r in rows)
    cal = [d for d in cal if lo <= d <= hi]
    cal = sorted(set(cal) | {r["day"] for r in rows})
    out = table(rows, cal)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
    print(f"scope {a.scope}: {len(rows)} signal days, {len({r['day'][:7] for r in rows})} months")
    for r in out:
        print(r)


if __name__ == "__main__":
    main()
