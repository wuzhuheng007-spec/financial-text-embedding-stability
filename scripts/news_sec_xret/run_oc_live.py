"""Second pilot (configs/news_sec_xret_oc_live_v1.json): primary open-to-close target on the moomoo daily export, with
the live Benzinga window overlapping the last days. Also the QQQ-benchmark sensitivity for both pilots.

python -m scripts.news_sec_xret.run_oc_live --config configs/news_sec_xret_oc_live_v1.json \
    --private <local_only>/news_sec_xret_20261204/oc_live --model-dir <pinned MiniLM dir> \
    [--crsp-qqq <local_only>/news_sec_xret_20261204/qqq_sens --crsp-config configs/news_sec_xret_pilot_v1.json --crsp-private <local_only>/news_sec_xret_20261204]
Writes <private>/out/results_oc_live.json and (with --crsp-qqq) results_qqq_sensitivity.json. Titles stay private.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

from . import experiment as E
from . import model as M
from . import panel as P
from .run_pilot import NEWS_SOURCE_START, NEWS_SOURCE_STOP, live_articles, coverage_live, sha
from .prices import load as load_crsp

DISPLAY_RETRIEVED_UTC = "2026-11-24T01:22:01Z"  # export_receipt ran_at_utc


def load_display(priv: Path, tickers):
    """ticker -> {date: open-to-close return}, research_eligible rows only."""
    out = {}
    for t in tickers:
        with open(priv / f"US.{t}.csv", newline="", encoding="utf-8") as f:
            d = {}
            for r in csv.DictReader(f):
                o, c = float(r["open"]), float(r["close"])
                if r["research_eligible"] == "1" and o > 0 and c > 0:
                    d[r["local_date"]] = c / o - 1.0
        out[t] = d
    return out


def filings_of(priv: Path):
    idx = json.loads((priv / "sec_text_index.json").read_text(encoding="utf-8"))
    fs = defaultdict(list)
    for i, r in enumerate(idx["rows"]):
        fs[r["ticker"]].append(P.Filing(r["ticker"], r["accessionNumber"], r["form"], r["acceptanceDateTime"],
                                        P.parse_utc(r["retrieved_utc"]), i, r["mdna_status"] == "OK"))
    return fs, idx


def title_vectors(arts, model_dir: Path):
    from .sec_text import MiniLM
    enc = MiniLM(model_dir)
    keys = [a.key for a in arts]
    V = enc.embed_short([a.title or "" for a in arts]) if arts else np.zeros((0, 384))
    return {k: V[i] for i, k in enumerate(keys)}


def run_display(cfg, priv, bench, arts, cov, title_vec, first_test):
    tickers = [c["ticker"] for c in cfg["companies"]]
    oc = load_display(priv, tickers + [bench])
    days = sorted(date.fromisoformat(d) for d in oc[bench])
    rets = {t: [oc[t].get(d.isoformat()) for d in days] for t in tickers + [bench]}
    fs, _ = filings_of(priv)
    rows = P.build_rows(days, rets, tickers, bench, fs, arts, cov, P.parse_utc(DISPLAY_RETRIEVED_UTC), cfg["beta"], start=days[0])
    vecs = np.load(priv / "sec_vec_MiniLM-L6-v2@128.npy").astype(np.float64)
    ctx = {"sec_vecs": vecs, "k_sec": cfg["features"]["sec"]["k"], "title_vec": title_vec, "k_news": cfg["features"]["news"]["k"]}
    test, preds, folds = E.walk_forward(rows, ctx, cfg, first_test, blocks="month")
    return rows, test, preds, folds


def news_rows_table(rows, preds):
    out = []
    for r in rows:
        if r["news_status"] == "HAS_NEWS" or (r["news_status"] == "NO_NEWS"):
            out.append({"row_id": r["row_id"], "news_status": r["news_status"], "news_count": r["news_count"],
                        "label_available": r.get("label") is not None, "scored": r["row_id"] in preds["A"],
                        "data_class": r["data_class"],
                        **({f"pred_{g}": preds[g][r["row_id"]] for g in preds} if r["row_id"] in preds["A"] else {})})
    return out


def crsp_qqq(cfg_path: Path, crsp_priv: Path, qqq_priv: Path):
    """Benchmark sensitivity on the first pilot: identical everything, SPY replaced by QQQ (beta and label)."""
    from .run_pilot import load_inputs
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    _, _, tickers, _, filings, vecs, _ = load_inputs(cfg, crsp_priv, 128)
    raw = load_crsp(qqq_priv / "crsp_pilot_daily.csv")
    out = {}
    for bench in ("SPY", "QQQ"):
        days = sorted(date.fromisoformat(d) for d in raw["SPY"])
        rets = {t: [raw[t].get(d.isoformat()) for d in days] for t in tickers + [bench]}
        rows = P.build_rows(days, rets, tickers, bench, filings, [], P.Coverage(), P.parse_utc("2026-11-11T00:00:00Z"),
                            cfg["beta"], start=date(2020, 1, 2))
        ctx = {"sec_vecs": vecs, "k_sec": 4, "title_vec": {}, "k_news": 4}
        test, preds, _ = E.walk_forward(rows, ctx, cfg, date(2022, 1, 1))
        s = E.summarize(test, preds, cfg)
        out[bench] = {"n_rows": s["n_rows"], "mse": {g: v["mse"] for g, v in s["groups"].items()},
                      "mse_zero_forecast": s["mse_zero_forecast"], "B-A": s["pairs"]["B-A"], "D-A": s["pairs"]["D-A"],
                      "mean_beta": float(np.mean([r["beta"] for r in test]))}
    out["input_sha256"] = sha(qqq_priv / "crsp_pilot_daily.csv")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--private", required=True)
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--crsp-qqq")
    ap.add_argument("--crsp-config")
    ap.add_argument("--crsp-private")
    a = ap.parse_args(argv)
    cfgp = Path(a.config); cfg = json.loads(cfgp.read_text(encoding="utf-8"))
    priv = Path(a.private); (priv / "out").mkdir(exist_ok=True)
    arts = [x for x in live_articles(priv, {}) if set(x.tickers) & {"NVDA", "MU"}]
    cov = coverage_live()
    tv = title_vectors(arts, Path(a.model_dir))
    res = {"config_sha256": sha(cfgp), "inputs_sha256": {n.name: sha(n) for n in sorted(priv.glob("US.*.csv"))},
           "news_export_sha256": sha(priv / "news_live_export.jsonl"), "sec_manifest_sha256": sha(priv / "sec_manifest.json")}
    for bench in ("SPY", "QQQ"):
        rows, test, preds, folds = run_display(cfg, priv, bench, arts, cov, tv, date(2026, 8, 1))
        s = E.summarize(test, preds, cfg)
        res[bench] = {"summary": s, "folds": folds, "news_rows": news_rows_table(rows, preds),
                      "news_status_counts": Counter(r["news_status"] for r in rows),
                      "data_class_counts": Counter(r["data_class"] for r in rows), "panel_rows": len(rows),
                      "first_beta_day": min((r["date"] for r in rows if r.get("beta") is not None), default=None)}
    if a.crsp_qqq:
        q = crsp_qqq(Path(a.crsp_config), Path(a.crsp_private), Path(a.crsp_qqq))
        (Path(a.crsp_private) / "out" / "results_qqq_sensitivity.json").write_text(json.dumps(q, indent=1), encoding="utf-8")
        res["crsp_qqq_sensitivity"] = q
    res["run_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (priv / "out" / "results_oc_live.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    s = res["SPY"]["summary"]
    print(json.dumps({"rows": s["n_rows"], "days": s["n_trading_days"], "mse": {g: v["mse"] for g, v in s["groups"].items()},
                      "news": res["SPY"]["news_status_counts"]}, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
