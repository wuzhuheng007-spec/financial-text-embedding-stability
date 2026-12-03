"""Does the S1 bearish share, and its surprise against its own recent past, add to a momentum-only forecast of QQQ?
(protocol qqq-x-10y-surprise-v1, frozen 2026-12-04 before any model was fitted on S1 labels; PROTOCOL_surprise_zh.md).

Everything here is fixed before computing. Results on history are exploratory; only predictions written by `prospect`
after the freeze, from inputs available when they were written, are prospective.

Signal days (protocol qqq-x-10y-s1-signal-v2, unchanged): trading day t takes the posts of [close(t-1), close(t)); one
vote per author (majority of the author's posts, ties neutral). B bullish, S bearish authors.
  s_t = S / (B + S): the bearish share among directional authors. The web weekly line divides by B + S + N instead (it
  keeps neutral authors in the denominator), so the two are different numbers and are never compared or joined.
Tiers (each its own table; a day is in at most the tiers it meets):
  FORMAL   the frozen rule: plan pages complete, every post of the day labelled, B + S >= 10 (status MEETS_10).
  COVER80  exploratory: pages complete, at least 80 % of the day's posts labelled, B + S >= 10 over the labelled posts.
Surprise: surprise_t = s_t - mean(s_j) over the tier's valid signal days j with t-252 <= j < t (trading-day positions);
  defined only with at least 20 such days; the count is kept. Never filled with zero: a day without it is not in the sample.
Target (forecast protocol, unchanged): r = close[t+10] / open[t+1] - 1; up when r > +0.1 %. Only mature outcomes whose
  holding days stay in t's split (DEV 2016-11-28..2021-12-31, VAL 2022..2023, TEST 2024..): crossing labels are dropped.
Momentum: m_t = close[t] / close[t-20] - 1 (the 20 trading days up to the signal-day close).
Models, logistic regression, all fitted on DEV only, on the same dates (days with an outcome, m_t, s_t and surprise_t):
  CONST  P(up) = DEV up-rate
  A      m_t
  B      m_t + s_t
  C      m_t + s_t + surprise_t
  Features standardised with DEV means and standard deviations; L2 penalty 0.5 * ||w||^2 on the standardised slopes (not
  the intercept), the same for every model; Newton steps to a gradient below 1e-10.
Evaluation per split (DEV in-sample, VAL, TEST, and RECENT = TEST days from 2024-11-18, a subset of TEST, not a new split):
  Brier score (primary), up / total, paired same-day differences B-A, C-B, C-A, A-CONST (negative = lower Brier = better),
  95 % interval by a moving-block bootstrap: blocks of 20 consecutive trading days of the split's calendar (circular),
  the signal days inside the drawn blocks, 2000 draws, seed 20261128.
  Market phases (regimes protocol qqq-x-10y-regimes-v1, known at the signal-day close): NARROW (chop), DRAWDOWN, REBOUND,
  OTHER; days and independent episodes (a drawdown with its rebound by event id, other phases by contiguous run).
  High-bearish groups fixed by the frozen buckets of p = B / (B + S): P1 (p < 1/3, i.e. s > 2/3) and P2 (1/3 <= p < 1/2):
  up / total and each model's mean probability; no other threshold is looked at.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
from datetime import date

from . import forecast as F

PROTOCOL = "qqq-x-10y-surprise-v1"
H, FLAT, MIN_DIR, COVER, LOOKBACK, MIN_PRIOR, MOM = 10, 0.001, 10, 0.80, 252, 20, 20
L2, BLOCK, DRAWS, SEED = 1.0, 20, 2000, 20261128
RECENT_START = date(2024, 11, 18)
MODELS = {"A": ("mom",), "B": ("mom", "s"), "C": ("mom", "s", "surprise")}
PAIRS = (("B", "A"), ("C", "B"), ("C", "A"), ("A", "CONST"))
PHASES = ("NARROW", "DRAWDOWN", "REBOUND", "OTHER")


def tier_rows(sig: list[dict], tier: str) -> dict:
    """{signal_day iso: (B, S)} of the days that meet the tier (rows of s1_signal.funnel)."""
    out = {}
    for r in sig:
        if tier == "FORMAL":
            if r["status"] == "MEETS_10":
                out[r["signal_day"]] = (r["B"], r["S"])
        elif tier == "COVER80":
            B, S = r.get("prov_B"), r.get("prov_S")
            if r["pages_complete"] and r["posts"] and r["posts_labelled"] / r["posts"] >= COVER and B is not None and B + S >= MIN_DIR:
                out[r["signal_day"]] = (B, S)
        else:
            raise ValueError(tier)
    return out


def dataset(dates, opn, cls, phase, ep, days: dict, need_outcome: bool = True) -> tuple[list[dict], dict]:
    """One row per signal day that has an outcome, momentum, s and surprise; plus counts of what was dropped and why.
    need_outcome=False keeps days whose outcome is not mature yet (r and y None): the rows a prospective prediction uses."""
    pos = {d.isoformat(): i for i, d in enumerate(dates)}
    valid = sorted((pos[d], B, S) for d, (B, S) in days.items() if d in pos)
    s_at = {i: S / (B + S) for i, B, S in valid}
    out_r = F.outcomes(dates, opn, cls, H)
    rows, drop = [], {"no_price_day": sum(1 for d in days if d not in pos), "no_outcome": 0, "no_momentum": 0, "short_history": 0}
    idx = [i for i, _, _ in valid]
    for k, (i, B, S) in enumerate(valid):
        prior = [s_at[j] for j in idx[:k] if j >= i - LOOKBACK]
        if i not in out_r and need_outcome:
            drop["no_outcome"] += 1; continue
        if i < MOM:
            drop["no_momentum"] += 1; continue
        if len(prior) < MIN_PRIOR:
            drop["short_history"] += 1; continue
        r = out_r.get(i)
        rows.append({"i": i, "day": dates[i].isoformat(), "split": F.split_of(dates[i]), "phase": phase[i], "episode": ep[i],
                     "B": B, "S": S, "s": s_at[i], "surprise": s_at[i] - sum(prior) / len(prior), "n_prior": len(prior),
                     "mom": cls[i] / cls[i - MOM] - 1, "r": r, "y": None if r is None else int(r > FLAT),
                     "bucket": "P1" if B / (B + S) < 1 / 3 else "P2" if B / (B + S) < 1 / 2 else "P3+"})
    return rows, drop


def _solve(a, b):
    n = len(b); m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c])); m[c], m[p] = m[p], m[c]
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                m[r] = [x - f * y for x, y in zip(m[r], m[c])]
    return [m[i][n] / m[i][i] for i in range(n)]


def fit(X: list[list[float]], y: list[int], l2: float = L2) -> list[float]:
    """Penalised logistic regression by Newton steps; X has no intercept column, w[0] is the intercept (not penalised)."""
    k = len(X[0]) + 1 if X else 1
    w = [0.0] * k
    for _ in range(100):
        g, h = [0.0] * k, [[0.0] * k for _ in range(k)]
        for x, t in zip(X, y):
            z = [1.0] + x
            p = 1 / (1 + math.exp(-sum(a * b for a, b in zip(w, z))))
            for a in range(k):
                g[a] += (p - t) * z[a]
                for b in range(k):
                    h[a][b] += p * (1 - p) * z[a] * z[b]
        for a in range(1, k):
            g[a] += l2 * w[a]; h[a][a] += l2
        if max(abs(v) for v in g) < 1e-10:
            break
        step = _solve(h, g)
        w = [a - b for a, b in zip(w, step)]
    return w


def predict(w, x):
    return 1 / (1 + math.exp(-(w[0] + sum(a * b for a, b in zip(w[1:], x)))))


def models(rows: list[dict]) -> dict:
    """Fit CONST, A, B, C on DEV rows; return the frozen model record (scalers and weights)."""
    dev = [r for r in rows if r["split"] == "DEV"]
    if len(dev) < 2 or len({r["y"] for r in dev}) < 2:
        raise ValueError("DEV has too few rows or one class only")
    rec = {"protocol": PROTOCOL, "dev_rows": len(dev), "dev_up_rate": sum(r["y"] for r in dev) / len(dev), "scale": {}, "weights": {}}
    for f in ("mom", "s", "surprise"):
        v = [r[f] for r in dev]; mu = sum(v) / len(v); sd = (sum((x - mu) ** 2 for x in v) / len(v)) ** 0.5 or 1.0
        rec["scale"][f] = (mu, sd)
    for name, feats in MODELS.items():
        X = [[(r[f] - rec["scale"][f][0]) / rec["scale"][f][1] for f in feats] for r in dev]
        rec["weights"][name] = fit(X, [r["y"] for r in dev])
    rec["sha256"] = hashlib.sha256(json.dumps({k: rec[k] for k in ("protocol", "dev_rows", "dev_up_rate", "scale", "weights")},
                                              sort_keys=True).encode()).hexdigest()
    return rec


def probs(rec: dict, r: dict) -> dict:
    out = {"CONST": rec["dev_up_rate"]}
    for name, feats in MODELS.items():
        out[name] = predict(rec["weights"][name], [(r[f] - rec["scale"][f][0]) / rec["scale"][f][1] for f in feats])
    return out


def _subset(rows, split):
    if split == "RECENT":                                  # a subset of TEST, not a split of its own
        return [r for r in rows if r["split"] == "TEST" and r["day"] >= RECENT_START.isoformat()]
    return [r for r in rows if r["split"] == split]


def boot(rows: list[dict], calendar: list[int], a: str, b: str, draws=DRAWS, seed=SEED, block=BLOCK):
    """95 % interval of mean(brier_a - brier_b) over signal days, by blocks of consecutive calendar trading days."""
    by_i = {}
    for r in rows:
        by_i.setdefault(r["i"], []).append((r["p"][a] - r["y"]) ** 2 - (r["p"][b] - r["y"]) ** 2)
    if not by_i or not calendar:
        return None, None
    rng, n, out = random.Random(seed), len(calendar), []
    for _ in range(draws):
        tot = cnt = got = 0
        while got < n:
            s = rng.randrange(n)
            for j in range(min(block, n - got)):
                for d in by_i.get(calendar[(s + j) % n], ()):
                    tot += d; cnt += 1
            got += min(block, n - got)
        if cnt:
            out.append(tot / cnt)
    if len(out) < draws * 0.5:
        return None, None
    out.sort()
    return out[int(0.025 * len(out))], out[int(0.975 * len(out)) - 1]


def evaluate(rows: list[dict], rec: dict, dates) -> dict:
    for r in rows:
        r["p"] = probs(rec, r)
    res = {"brier": [], "pairs": [], "phases": [], "groups": []}
    for sp in ("DEV", "VAL", "TEST", "RECENT"):
        sub = _subset(rows, sp)
        lo = RECENT_START if sp == "RECENT" else next(a for n, a, _ in F.SPLITS if n == sp)
        hi = next(b for n, _, b in F.SPLITS if n == ("TEST" if sp == "RECENT" else sp))
        cal = [i for i, d in enumerate(dates) if lo <= d <= hi]
        row = {"split": sp, "days": len(sub), "up": sum(r["y"] for r in sub), "months": len({r["day"][:7] for r in sub}),
               "episodes": len({r["episode"] for r in sub})}
        for m in ("CONST", "A", "B", "C"):
            row[f"brier_{m}"] = F.brier([r["p"][m] for r in sub], [r["y"] for r in sub])
        res["brier"].append(row)
        for a, b in PAIRS:
            d = [(r["p"][a] - r["y"]) ** 2 - (r["p"][b] - r["y"]) ** 2 for r in sub]
            l, h = boot(sub, cal, a, b)
            res["pairs"].append({"split": sp, "pair": f"{a}-{b}", "days": len(d), "mean_diff": sum(d) / len(d) if d else None,
                                 "ci95_lo": l, "ci95_hi": h, "ci_includes_zero": None if l is None else l <= 0 <= h})
        for ph in PHASES:
            ps = [r for r in sub if r["phase"] == ph]
            res["phases"].append({"split": sp, "phase": ph, "days": len(ps), "episodes": len({r["episode"] for r in ps}),
                                  "up": sum(r["y"] for r in ps), **{f"brier_{m}": F.brier([r["p"][m] for r in ps], [r["y"] for r in ps])
                                                                     for m in ("CONST", "A", "B", "C")}})
        for g in ("P1", "P2"):
            gs = [r for r in sub if r["bucket"] == g]
            res["groups"].append({"split": sp, "group": g, "days": len(gs), "up": sum(r["y"] for r in gs),
                                  **{f"mean_p_{m}": (sum(r["p"][m] for r in gs) / len(gs) if gs else None) for m in ("CONST", "A", "B", "C")}})
    return res


def prospect(ledger_path, rec: dict, rows_now: list[dict], generated_at_utc: str, inputs_sha256: str) -> int:
    """Append a prediction for every row whose signal day is not in the ledger yet. Rows must be built only from labels and
    prices available at generation time. Lines already written are never rewritten: an existing day is skipped, and a
    ledger whose lines do not parse stops the call."""
    from pathlib import Path
    p = Path(ledger_path)
    seen = set()
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            seen.add(json.loads(line)["signal_day"])
    n = 0
    with p.open("a", encoding="utf-8", newline="\n") as f:
        for r in sorted(rows_now, key=lambda r: r["day"]):
            if r["day"] in seen:
                continue
            pr = probs(rec, r)
            f.write(json.dumps({"protocol": PROTOCOL, "signal_day": r["day"], "generated_at_utc": generated_at_utc, "model_sha256": rec["sha256"],
                                "inputs_sha256": inputs_sha256, "s": r["s"], "surprise": r["surprise"], "n_prior": r["n_prior"],
                                "mom": r["mom"], **{f"p_{k}": v for k, v in pr.items()}}, sort_keys=True) + "\n")
            n += 1
    return n
