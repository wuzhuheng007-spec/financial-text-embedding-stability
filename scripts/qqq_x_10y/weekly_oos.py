"""qqq-x-weekly-oos-v1 (results/qqq_x_10y_20261128/weekly_oos_config_v1.json): does a rise in the weekly bearish share
S/(B+S+N) precede QQQ weakness, raw and against beta * SPY, over the next 10 trading days; and does adding the share
improve on a price-only model, out of sample, on the same test weeks.

  python -B -m scripts.qqq_x_10y.weekly_oos --table T.json --qqq US.QQQ.csv --spy US.SPY.csv --config C.json --out DIR

Writes weekly_rows_private.csv (per week, private: prices and returns) and weekly_oos.json (counts, rates, Brier only)."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path

from .surprise_exp import fit, predict

H, BAND, BETA_DAYS, BETA_MIN, MIN_TRAIN, DRAWS, SEED, BLOCK_WEEKS = 10, 0.001, 252, 120, 15, 2000, 20261128, 4
PRICE = ("mom20", "vol20", "dd63", "relmom20")
SENT = PRICE + ("share", "change")


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load_prices(path):
    out = {}
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r.get("research_eligible", "1") == "1":
                out[r["local_date"]] = (float(r["open"]), float(r["close"]))
    return out


def wilson(k, n, z=1.959964):
    if not n:
        return None
    p = k / n; d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 4), round(c + h, 4)]


def shares(w):
    e = w["bull"] + w["bear"] + w["neutral"]
    d = w["bull"] + w["bear"]
    ok = e > 0 and not w.get("reason")
    return (100 * w["bear"] / e if ok else None), (100 * w["bear"] / d if ok and d else None)


def build_rows(table, q, s):
    days = sorted(set(q) & set(s))
    idx = {d: i for i, d in enumerate(days)}
    rows, prev = [], None
    for w in table["weeks"]:
        share, share_dir = shares(w)
        p_share = prev[0] if prev else None
        p_dir = prev[1] if prev else None
        change = share - p_share if share is not None and p_share is not None else None
        change_dir = share_dir - p_dir if share_dir is not None and p_dir is not None else None
        prev = (share, share_dir)
        sunday = (date.fromisoformat(w["week"]) + timedelta(days=6)).isoformat()
        last = max((i for d, i in idx.items() if d <= sunday), default=None)
        entry = last + 1 if last is not None and last + 1 < len(days) else None
        r = dict(week=w["week"], status=w.get("reason") or "SHOWN", bull=w["bull"], bear=w["bear"], neutral=w["neutral"],
                 share=share, share_dir=share_dir, change=change, change_dir=change_dir,
                 entry=days[entry] if entry is not None else None, exit=None, r_q=None, r_s=None, beta=None, resid=None)
        if last is not None and last >= BETA_MIN + 1:
            lo = max(1, last - BETA_DAYS + 1)
            xs = [s[days[i]][1] / s[days[i - 1]][1] - 1 for i in range(lo, last + 1)]
            ys = [q[days[i]][1] / q[days[i - 1]][1] - 1 for i in range(lo, last + 1)]
            if len(xs) >= BETA_MIN:
                mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
                r["beta"] = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / sum((a - mx) ** 2 for a in xs)
            c = lambda i: q[days[i]][1]
            if last >= 63:
                rets = [c(i) / c(i - 1) - 1 for i in range(last - 19, last + 1)]
                m = sum(rets) / 20
                r["mom20"] = c(last) / c(last - 20) - 1
                r["vol20"] = math.sqrt(sum((x - m) ** 2 for x in rets) / 19) * math.sqrt(252)
                r["dd63"] = c(last) / max(c(i) for i in range(last - 62, last + 1)) - 1
                if r["beta"] is not None:
                    r["relmom20"] = r["mom20"] - r["beta"] * (s[days[last]][1] / s[days[last - 20]][1] - 1)
        if entry is not None and entry + H - 1 < len(days):
            e, x = days[entry], days[entry + H - 1]
            r["exit"] = x
            r["r_q"] = q[x][1] / q[e][0] - 1
            r["r_s"] = s[x][1] / s[e][0] - 1
            if r["beta"] is not None:
                r["resid"] = r["r_q"] - r["beta"] * r["r_s"]
        r["q_down"] = None if r["r_q"] is None else int(r["r_q"] < -BAND)
        r["q_up"] = None if r["r_q"] is None else int(r["r_q"] > BAND)
        r["rel_weak"] = None if r["resid"] is None else int(r["resid"] < -BAND)
        r["rel_strong"] = None if r["resid"] is None else int(r["resid"] > BAND)
        rows.append(r)
    return rows


def standardise(train, keys):
    mu = {k: sum(r[k] for r in train) / len(train) for k in keys}
    sd = {k: math.sqrt(sum((r[k] - mu[k]) ** 2 for r in train) / max(1, len(train) - 1)) or 1.0 for k in keys}
    return lambda r: [(r[k] - mu[k]) / sd[k] for k in keys]


def oos(rows, target):
    usable = [r for r in rows if r["change"] is not None and r[target] is not None and all(r.get(k) is not None for k in PRICE)]
    preds = []
    for k in usable:
        train = [r for r in usable if r["exit"] < k["entry"]]
        if len(train) < MIN_TRAIN:
            continue
        y = [r[target] for r in train]
        base = sum(y) / len(y)
        f2, f3 = standardise(train, PRICE), standardise(train, SENT)
        w2, w3 = fit([f2(r) for r in train], y), fit([f3(r) for r in train], y)
        preds.append(dict(week=k["week"], entry=k["entry"], y=k[target], train=len(train), M1=base, M2=predict(w2, f2(k)), M3=predict(w3, f3(k))))
    return preds


def brier(ps, m):
    return sum((p[m] - p["y"]) ** 2 for p in ps) / len(ps) if ps else None


def block_boot(items, stat, week_of, draws=DRAWS, seed=SEED, block=BLOCK_WEEKS):
    """Circular moving blocks of `block` calendar weeks over the span of `items`; a draw keeps the items in its weeks."""
    if not items:
        return None
    first = date.fromisoformat(min(week_of(i) for i in items)); last = date.fromisoformat(max(week_of(i) for i in items))
    cal = [(first + timedelta(days=7 * j)).isoformat() for j in range((last - first).days // 7 + 1)]
    by = {}
    for i in items:
        by.setdefault(week_of(i), []).append(i)
    rng = random.Random(seed); n = len(cal); out = []
    for _ in range(draws):
        pick = []
        while len(pick) < n:
            s0 = rng.randrange(n)
            pick += [cal[(s0 + j) % n] for j in range(block)]
        sample = [i for wk in pick[:n] for i in by.get(wk, [])]
        v = stat(sample)
        if v is not None:
            out.append(v)
    out.sort()
    return [round(out[int(0.025 * len(out))], 4), round(out[int(0.975 * len(out)) - 1], 4)] if len(out) > 20 else None


def describe(rows, target, signal="change"):
    pairs = [r for r in rows if r[signal] is not None and r[target] is not None]
    rose = [r for r in pairs if r[signal] > 0]; other = [r for r in pairs if r[signal] <= 0]
    k1, k0, kall = sum(r[target] for r in rose), sum(r[target] for r in other), sum(r[target] for r in pairs)
    rate = lambda xs: sum(r[target] for r in xs) / len(xs) if xs else None

    def diff(sample):
        a = [r for r in sample if r[signal] > 0]; b = [r for r in sample if r[signal] <= 0]
        return rate(a) - rate(b) if a and b else None
    return dict(pairs=len(pairs), rose=dict(events=k1, n=len(rose), rate=round(k1 / len(rose), 4) if rose else None, wilson95=wilson(k1, len(rose))),
                not_rose=dict(events=k0, n=len(other), rate=round(k0 / len(other), 4) if other else None, wilson95=wilson(k0, len(other))),
                all_pairs=dict(events=kall, n=len(pairs), rate=round(kall / len(pairs), 4) if pairs else None),
                diff_pp=round(100 * diff(pairs), 2) if diff(pairs) is not None else None,
                diff_block95_pp=[round(100 * x, 2) for x in (block_boot(pairs, diff, lambda r: r["week"]) or [])] or None,
                weeks=[r["week"] for r in pairs])


def main(argv=None):
    ap = argparse.ArgumentParser()
    for k in ("table", "qqq", "spy", "config", "out"):
        ap.add_argument("--" + k, type=Path, required=True)
    a = ap.parse_args(argv)
    table = json.loads(a.table.read_bytes())
    q, s = load_prices(a.qqq), load_prices(a.spy)
    rows = build_rows(table, q, s)
    res = dict(protocol="qqq-x-weekly-oos-v1", label="EXPLORATORY",
               inputs=dict(table_sha256=sha(a.table), qqq_sha256=sha(a.qqq), spy_sha256=sha(a.spy), config_sha256=sha(a.config),
                           price_last_day=max(set(q) & set(s))),
               weeks=len(rows), weeks_with_share=sum(1 for r in rows if r["share"] is not None),
               adjacent_pairs=sum(1 for r in rows if r["change"] is not None),
               adjacent_pairs_matured=sum(1 for r in rows if r["change"] is not None and r["r_q"] is not None))
    for target, name in (("q_down", "qqq_raw_down"), ("rel_weak", "qqq_weaker_than_beta_spy")):
        d = describe(rows, target)
        d_dir = describe(rows, target, "change_dir")
        p = oos(rows, target)
        b = {m: brier(p, m) for m in ("M1", "M2", "M3")}
        dd = lambda m1, m2: (lambda smp: (brier(smp, m1) - brier(smp, m2)) if smp else None)
        res[name] = dict(descriptive_change_all=d, descriptive_change_dir_sensitivity={k: d_dir[k] for k in d_dir if k != "weeks"},
                         oos=dict(test_weeks=len(p), events=sum(x["y"] for x in p), first_test_week=p[0]["week"] if p else None,
                                  last_test_week=p[-1]["week"] if p else None,
                                  brier={m: round(v, 4) if v is not None else None for m, v in b.items()},
                                  M3_minus_M2=round(b["M3"] - b["M2"], 4) if p else None,
                                  M3_minus_M2_block95=block_boot(p, dd("M3", "M2"), lambda x: x["week"]),
                                  M2_minus_M1=round(b["M2"] - b["M1"], 4) if p else None,
                                  M2_minus_M1_block95=block_boot(p, dd("M2", "M1"), lambda x: x["week"]),
                                  judgeable=len(p) >= 30))
        res[name]["oos"]["predictions_private"] = p
    a.out.mkdir(parents=True, exist_ok=True)
    pub = json.loads(json.dumps(res))
    for name in ("qqq_raw_down", "qqq_weaker_than_beta_spy"):
        pub[name]["oos"].pop("predictions_private")
    (a.out / "weekly_oos.json").write_text(json.dumps(pub, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
    (a.out / "weekly_oos_private.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
    keys = list(rows[0].keys()) + [k for k in PRICE if k not in rows[0]]
    with (a.out / "weekly_rows_private.csv").open("w", encoding="utf-8", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore"); wr.writeheader(); wr.writerows(rows)
    print(json.dumps({k: pub[k] for k in ("weeks", "weeks_with_share", "adjacent_pairs", "adjacent_pairs_matured")}))
    for name in ("qqq_raw_down", "qqq_weaker_than_beta_spy"):
        d = pub[name]["descriptive_change_all"]; o = pub[name]["oos"]
        print(name, "rose", d["rose"], "not_rose", d["not_rose"], "diff_pp", d["diff_pp"], d["diff_block95_pp"])
        print(name, "OOS", {k: o[k] for k in ("test_weeks", "events", "first_test_week", "brier", "M3_minus_M2", "M3_minus_M2_block95", "M2_minus_M1", "M2_minus_M1_block95", "judgeable")})


if __name__ == "__main__":
    main()
