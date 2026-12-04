"""Third pilot (configs/news_sec_xret_oc_full_v1.json): five companies, primary open-to-close target on daily bars with
an open (2019-11 to 2026-12-03), live news window overlapping the last two weeks.

python -m scripts.news_sec_xret.run_oc_full --config configs/news_sec_xret_oc_full_v1.json --private <dir> --model-dir <MiniLM dir>
<dir> holds US.<T>.csv (moomoo export), sec_manifest.json, sec_text_index.json, sec_vec_*.npy, news_live_export.jsonl.
Writes <dir>/out/results_oc_full.json and forward_log_rehearsal.jsonl.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from . import experiment as E
from . import forward_log as FL
from . import model as M
from . import panel as P
from .run_oc_live import load_display, filings_of, title_vectors, news_rows_table
from .run_pilot import live_articles, coverage_live, sha

PRICES_RETRIEVED_UTC = "2026-12-04T03:45:41Z"   # export_receipt ran_at_utc


def build(cfg, priv, bench, arts, cov, L=128):
    tickers = [c["ticker"] for c in cfg["companies"]]
    oc = load_display(priv, tickers + [bench])
    days = sorted(date.fromisoformat(d) for d in oc[bench])
    rets = {t: [oc[t].get(d.isoformat()) for d in days] for t in tickers + [bench]}
    fs, _ = filings_of(priv)
    rows = P.build_rows(days, rets, tickers, bench, fs, arts, cov, P.parse_utc(PRICES_RETRIEVED_UTC), cfg["beta"],
                        start=date(2020, 1, 2))
    vecs = np.load(priv / f"sec_vec_MiniLM-L6-v2@{L}.npy").astype(np.float64)
    return rows, vecs


def run(cfg, priv, bench, arts, cov, tv, L=128):
    rows, vecs = build(cfg, priv, bench, arts, cov, L)
    ctx = {"sec_vecs": vecs, "k_sec": cfg["features"]["sec"]["k"], "title_vec": tv, "k_news": cfg["features"]["news"]["k"]}
    test, preds, folds = E.walk_forward(rows, ctx, cfg, date(2022, 1, 1))
    return rows, test, preds, folds, ctx


def leakage(cfg, priv, arts, cov, tv, base_rows, base_preds):
    """On a real HAS_NEWS day: add an article 1 s after the cutoff and one published before but received after."""
    cand = [r for r in base_rows if r["news_status"] == "HAS_NEWS" and r["row_id"] in base_preds["A"]]
    r0 = cand[0]
    cut = P.cutoff_utc(date.fromisoformat(r0["date"]))
    late = arts + [P.Article("synthetic-late#1", (r0["ticker"],), cut + timedelta(seconds=1), cut + timedelta(seconds=1), "late"),
                   P.Article("synthetic-late#2", (r0["ticker"],), cut - timedelta(minutes=5), cut + timedelta(seconds=1), "late")]
    rows1, _, preds1, _, _ = run(cfg, priv, "SPY", late, cov, tv)
    r1 = next(r for r in rows1 if r["row_id"] == r0["row_id"])
    same_f = all(r0.get(k) == r1.get(k) for k in ("news_status", "news_count", "news_keys", *M.PRICE, "sec_accession"))
    same_p = all(base_preds[g][r0["row_id"]] == preds1[g][r0["row_id"]] for g in base_preds)
    nxt = next(r for r in rows1 if r["ticker"] == r0["ticker"] and r["date"] > r0["date"])
    return {"row": r0["row_id"], "news_count_that_day": r0["news_count"], "features_unchanged": same_f,
            "predictions_unchanged": same_p, "late_on_next_day": [k for k in nxt["news_keys"] if k.startswith("synthetic")],
            "next_day": nxt["date"]}


def rehearsal(cfg, priv, rows, ctx, cfgsha, commit, inputs, day="2026-12-02", next_close_utc="2026-12-03T21:00:00+00:00"):
    train = E.purge_before([r for r in E.eligible(rows) if r["date"] < day], day)
    test = [r for r in rows if r["date"] == day and all(r.get(c) is not None for c in M.PRICE)]
    ledger = priv / "out" / "forward_log_rehearsal.jsonl"
    if ledger.exists():
        ledger.unlink()
    preds, alphas = {}, {}
    for g, blocks in E.GROUPS.items():
        p, a = E.fit_group(blocks, train, test, ctx, cfg["model"]["alpha_grid"])
        preds[g] = {r["ticker"]: float(v) for r, v in zip(test, p)}; alphas[g] = a
    snap = {"row_inputs_sha256": {r["ticker"]: P.row_hash(r, ["beta", *M.PRICE, "sec_accession", "news_status", "news_keys"]) for r in test},
            "news_status": {r["ticker"]: r["news_status"] for r in test}, **inputs}
    models = {"method": "ridge", "alpha": alphas, "sec_cell": "MiniLM-L6-v2@128", "news_title_encoder": "MiniLM-L6-v2 (title, mean)",
              "train_rows_sha256": hashlib.sha256(",".join(r["row_id"] for r in train).encode()).hexdigest(), "code_commit": commit}
    h = FL.append_prediction(ledger, "oc-full-rehearsal-v1", P.cutoff_utc(date.fromisoformat(day)).isoformat(), snap, models,
                             cfgsha, preds, simulated=True)
    labels = {r["ticker"]: r["label"] for r in test if r.get("label") is not None}
    FL.append_score(ledger, h, next_close_utc, labels)
    return {"day": day, "records": [r["kind"] for r in FL.read(ledger)], "n_companies": len(test), "train_rows": len(train),
            "news_status": snap["news_status"]}


def main(argv=None) -> int:
    import subprocess
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True); ap.add_argument("--private", required=True); ap.add_argument("--model-dir", required=True)
    a = ap.parse_args(argv)
    cfgp = Path(a.config); cfg = json.loads(cfgp.read_text(encoding="utf-8"))
    priv = Path(a.private); (priv / "out").mkdir(exist_ok=True)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    inputs = {p.name: sha(p) for p in sorted(priv.iterdir()) if p.is_file()}
    tick = {c["ticker"] for c in cfg["companies"]}
    arts = [x for x in live_articles(priv, {}) if set(x.tickers) & tick]
    cov = coverage_live()
    tv = title_vectors(arts, Path(a.model_dir))
    res = {"config_sha256": sha(cfgp), "code_commit": commit, "inputs_sha256": inputs}
    base = None
    for bench in ("SPY", "QQQ"):
        rows, test, preds, folds, ctx = run(cfg, priv, bench, arts, cov, tv)
        s = E.summarize(test, preds, cfg)
        res[bench] = {"summary": s, "folds": folds, "panel_rows": len(rows),
                      "news_status_counts": Counter(r["news_status"] for r in rows),
                      "news_rows": news_rows_table(rows, preds)}
        if bench == "SPY":
            base = (rows, test, preds, ctx)
    rows, test, preds, ctx = base
    # news-overlap subset: same rows, all four groups
    sub = [r for r in test if r["news_status"] != "SOURCE_MISSING"]
    if sub:
        y = {r["row_id"]: r["label"] for r in sub}
        res["news_window_subset"] = {"n_rows": len(sub), "days": sorted({r["date"] for r in sub}),
                                     "mse": {g: float(np.mean([(preds[g][k] - v) ** 2 for k, v in y.items()])) for g in preds},
                                     "train_rows_with_news": 0}
    # stability: SEC cell 128 -> 123
    r123 = run(cfg, priv, "SPY", arts, cov, tv, L=123)
    s123 = E.summarize(r123[1], r123[2], cfg)
    by_day = defaultdict(list)
    for r in test:
        by_day[r["date"]].append(r["row_id"])
    res["stability_chunk_axis"] = {g: {"mse@128": res["SPY"]["summary"]["groups"][g]["mse"], "mse@123": s123["groups"][g]["mse"],
                                       "mean_daily_rank_corr": float(np.nanmean([M.spearman([preds[g][k] for k in ks], [r123[2][g][k] for k in ks]) for ks in by_day.values()]))}
                                   for g in ("B", "D")}
    res["stability_chunk_axis"]["B-A"] = {"@128": res["SPY"]["summary"]["pairs"]["B-A"], "@123": s123["pairs"]["B-A"]}
    res["leakage_check"] = leakage(cfg, priv, arts, cov, tv, rows, preds)
    res["rehearsal"] = rehearsal(cfg, priv, rows, ctx, sha(cfgp), commit, inputs)
    res["run_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (priv / "out" / "results_oc_full.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    s = res["SPY"]["summary"]
    print(json.dumps({"rows": s["n_rows"], "days": s["n_trading_days"], "mse": {g: v["mse"] for g, v in s["groups"].items()},
                      "leak": res["leakage_check"], "news": res["SPY"]["news_status_counts"]}, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
