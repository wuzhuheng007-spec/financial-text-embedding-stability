"""Walk-forward A/B/C/D comparison on identical company-days, and the first result table."""
from __future__ import annotations

from collections import defaultdict
from datetime import date

import numpy as np

from . import model as M

GROUPS = {"A": ["price"], "B": ["price", "sec"], "C": ["price", "news"], "D": ["price", "sec", "news"]}


def eligible(rows):
    """Same rows for every group: all price features present and a mature label."""
    return [r for r in rows if r.get("label") is not None and all(r.get(c) is not None for c in M.PRICE)]


def quarter_starts(first: date, last: date):
    out, y, q = [], first.year, (first.month - 1) // 3
    while True:
        d = date(y, 3 * q + 1, 1)
        if d > last:
            return out
        out.append(d)
        q += 1
        if q == 4:
            y, q = y + 1, 0


def month_starts(first: date, last: date):
    out, y, m = [], first.year, first.month
    while date(y, m, 1) <= last:
        out.append(date(y, m, 1))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def purge_before(rows, first_test: str):
    """Training rows whose label window ends before the first test day (label_matures_date < first_test)."""
    return [r for r in rows if r["label_matures_date"] < first_test]


def fit_group(blocks, train, test, ctx, grid, val_frac=0.2):
    days = sorted({r["date"] for r in train})
    cut = days[int(len(days) * (1 - val_frac))]
    sub = purge_before([r for r in train if r["date"] < cut], cut)
    val = [r for r in train if r["date"] >= cut]
    best = None
    if sub and val:
        Xs, Xv = M.design(blocks, sub, sub, ctx), M.design(blocks, val, sub, ctx)
        Zs, Zv = M.standardize(Xs, Xs), M.standardize(Xs, Xv)
        ys, yv = np.array([r["label"] for r in sub]), np.array([r["label"] for r in val])
        for a in grid:
            mse = float(np.mean((M.ridge_predict(M.ridge_fit(Zs, ys, a), Zv) - yv) ** 2))
            if best is None or mse < best[1] - 1e-18:
                best = (a, mse)
    alpha = best[0] if best else grid[len(grid) // 2]
    Xtr, Xte = M.design(blocks, train, train, ctx), M.design(blocks, test, train, ctx)
    m = M.ridge_fit(M.standardize(Xtr, Xtr), np.array([r["label"] for r in train]), alpha)
    return M.ridge_predict(m, M.standardize(Xtr, Xte)), alpha


def walk_forward(rows, ctx, cfg, first_test: date, groups=GROUPS, blocks="quarter"):
    rows = sorted(eligible(rows), key=lambda r: (r["date"], r["ticker"]))
    last = date.fromisoformat(rows[-1]["date"])
    starts = (month_starts if blocks == "month" else quarter_starts)(first_test, last)
    grid = cfg["model"]["alpha_grid"]
    preds = {g: {} for g in groups}
    folds = []
    for i, s in enumerate(starts):
        e = starts[i + 1].isoformat() if i + 1 < len(starts) else "9999-12-31"
        test = [r for r in rows if s.isoformat() <= r["date"] < e]
        train = purge_before([r for r in rows if r["date"] < s.isoformat()], s.isoformat())
        if not test or not train:
            continue
        f = {"test_start": s.isoformat(), "n_train": len(train), "n_test": len(test), "alpha": {}}
        for g, blocks in groups.items():
            p, a = fit_group(blocks, train, test, ctx, grid)
            f["alpha"][g] = a
            for r, v in zip(test, p):
                preds[g][r["row_id"]] = float(v)
        folds.append(f)
    test_rows = [r for r in rows if r["row_id"] in preds["A"]]
    return test_rows, preds, folds


def summarize(test_rows, preds, cfg, pairs=("D-A", "D-B", "D-C", "B-A", "C-A")):
    ev = cfg["evaluation"]
    y = {r["row_id"]: r["label"] for r in test_rows}
    loss = {g: {k: (p - y[k]) ** 2 for k, p in preds[g].items()} for g in preds}
    by_day = defaultdict(list)
    for r in test_rows:
        by_day[r["date"]].append(r["row_id"])
    days = sorted(by_day)
    out = {"n_companies": len({r["ticker"] for r in test_rows}), "n_rows": len(test_rows),
           "n_trading_days": len(days), "first_day": days[0], "last_day": days[-1],
           "sec_coverage": float(np.mean([r.get("sec_available", 0) for r in test_rows])),
           "news_source_coverage": float(np.mean([r["news_status"] != "SOURCE_MISSING" for r in test_rows])),
           "news_article_coverage": float(np.mean([r["news_count"] > 0 for r in test_rows])),
           "mse_zero_forecast": float(np.mean([v ** 2 for v in y.values()]))}
    out["groups"] = {g: {"mse": float(np.mean(list(loss[g].values()))),
                         "mae": float(np.mean([abs(preds[g][k] - y[k]) for k in y]))} for g in preds}
    out["pairs"] = {}
    for pr in pairs:
        a, b = pr.split("-")
        daily = np.array([np.mean([loss[a][k] - loss[b][k] for k in by_day[d]]) for d in days])
        mean, lo, hi = M.moving_block_ci(daily, ev_block(ev), ev_draws(ev), ev_seed(ev))
        out["pairs"][pr] = {"mean_loss_diff": mean, "ci95": [lo, hi]}
    # per company
    tick = sorted({r["ticker"] for r in test_rows})
    out["per_company"] = {}
    for t in tick:
        ks = [r["row_id"] for r in test_rows if r["ticker"] == t]
        out["per_company"][t] = {pr: float(np.mean([loss[pr[0]][k] - loss[pr[2]][k] for k in ks])) for pr in pairs}
        out["per_company"][t]["n_rows"] = len(ks)
    out["leave_one_company_out"] = {}
    for t in tick:
        ks = [r["row_id"] for r in test_rows if r["ticker"] != t]
        out["leave_one_company_out"][t] = {pr: float(np.mean([loss[pr[0]][k] - loss[pr[2]][k] for k in ks])) for pr in pairs}
    # event check: drop the 5 days with the largest |D-A|
    da = {d: np.mean([loss["D"][k] - loss["A"][k] for k in by_day[d]]) for d in days}
    top = sorted(days, key=lambda d: -abs(da[d]))[:5]
    keep = [d for d in days if d not in top]
    out["event_check"] = {"dropped_days": top, **{pr: float(np.mean([np.mean([loss[pr[0]][k] - loss[pr[2]][k] for k in by_day[d]]) for d in keep])) for pr in pairs}}
    mc = ev["cross_section_rank"]["min_companies_per_day"]
    if out["n_companies"] < mc:
        out["daily_rank_correlation"] = f"NOT_REPORTED: {out['n_companies']} companies per day < {mc}"
    else:
        out["daily_rank_correlation"] = {g: float(np.nanmean([M.spearman([preds[g][k] for k in by_day[d]], [y[k] for k in by_day[d]]) for d in days])) for g in preds}
    return out


def ev_block(ev):
    return 21


def ev_draws(ev):
    return 2000


def ev_seed(ev):
    return 20261204
