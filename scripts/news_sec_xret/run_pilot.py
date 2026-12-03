"""Re-run the whole pilot from the frozen private inputs. Writes only into --private/out.

python -m scripts.news_sec_xret.run_pilot --config configs/news_sec_xret_pilot_v1.json --private <local_only dir>

Inputs (all hash-recorded in out/run_receipt.json): crsp_pilot_daily.csv, sec_manifest.json, sec_text_index.json,
sec_vec_MiniLM-L6-v2@{128,123}.npy, news_live_export.jsonl.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from . import experiment as E
from . import forward_log as FL
from . import model as M
from . import panel as P
from .prices import load as load_prices
from scripts.qqq_x_10y import calendar_us as cal

NEWS_SOURCE_START = "2026-11-19T06:36:15Z"   # first stored Benzinga item (production news store)
NEWS_SOURCE_STOP = "2026-12-01T07:24:50Z"    # first FORBIDDEN error; the source has been down since
CRSP_RETRIEVED_UTC = "2026-11-11T00:00:00Z"  # earliest CRSP segment download day (M5 receipts); conservative


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load_inputs(cfg, priv: Path, cell_L: int = 128):
    raw = load_prices(priv / "crsp_pilot_daily.csv")
    bench = cfg["benchmark"]["ticker"]
    days = sorted(date.fromisoformat(d) for d in raw[bench])
    tickers = [c["ticker"] for c in cfg["companies"]]
    rets = {t: [raw.get(t, {}).get(d.isoformat()) for d in days] for t in tickers + [bench]}
    idx = json.loads((priv / "sec_text_index.json").read_text(encoding="utf-8"))
    filings = defaultdict(list)
    for i, r in enumerate(idx["rows"]):
        filings[r["ticker"]].append(P.Filing(r["ticker"], r["accessionNumber"], r["form"], r["acceptanceDateTime"],
                                             P.parse_utc(r["retrieved_utc"]), i, r["mdna_status"] == "OK"))
    vecs = np.load(priv / f"sec_vec_MiniLM-L6-v2@{cell_L}.npy").astype(np.float64)
    return days, rets, tickers, bench, filings, vecs, idx


def live_articles(priv: Path, aliases: dict) -> list[P.Article]:
    arts = []
    for line in (priv / "news_live_export.jsonl").read_text(encoding="utf-8").splitlines():
        j = json.loads(line)
        if "upstream_id" not in j:
            continue
        hits = set(j["symbols_hit"])
        if "GOOG" in hits:
            hits.add("GOOGL")
        if "FB" in hits:
            hits.add("META")
        arts.append(P.Article(f"{j['upstream_id']}#{j['version']}", tuple(sorted(hits)),
                              P.parse_utc(j["provider_created_at"]), P.parse_utc(j["received_at"]),
                              j.get("title") or "", j["via"]))
    return arts


def coverage_live() -> P.Coverage:
    return P.Coverage([(P.parse_utc(NEWS_SOURCE_START), P.parse_utc(NEWS_SOURCE_STOP))])


def run(cfg, priv: Path, cell_L: int, articles, cov, first_test=date(2022, 1, 1), title_vec=None):
    days, rets, tickers, bench, filings, vecs, _ = load_inputs(cfg, priv, cell_L)
    rows = P.build_rows(days, rets, tickers, bench, filings, articles, cov, P.parse_utc(CRSP_RETRIEVED_UTC),
                        cfg["beta"], start=date(2020, 1, 2))
    ctx = {"sec_vecs": vecs, "k_sec": cfg["features"]["sec"]["k"], "title_vec": title_vec or {},
           "k_news": cfg["features"]["news"]["k"]}
    test_rows, preds, folds = E.walk_forward(rows, ctx, cfg, first_test)
    return rows, test_rows, preds, folds, ctx


def coverage_table(cfg, priv, rows, idx, arts):
    days_all = sorted({r["date"] for r in rows})
    out = []
    raw = load_prices(priv / "crsp_pilot_daily.csv")
    for c in cfg["companies"] + [{"ticker": "SPY", "cik": "(ETF)"}]:
        t = c["ticker"]
        pr = raw.get(t, {})
        ds = sorted(pr)
        fil = [r for r in idx["rows"] if r["ticker"] == t]
        a = [x for x in arts if t in x.tickers]
        rr = [r for r in rows if r["ticker"] == t]
        out.append({
            "ticker": t, "cik": c["cik"],
            "prices_source": "CRSP daily (private extract)", "prices_first": ds[0] if ds else None,
            "prices_last": ds[-1] if ds else None, "price_days": len(ds),
            "price_days_unusable_return": sum(v is None for v in pr.values()),
            "open_price_available": "NO (field not in extract)",
            "sec_source": "SEC EDGAR primary documents (public)" if fil else "n/a",
            "sec_10k": sum(r["form"] == "10-K" for r in fil), "sec_10q": sum(r["form"] == "10-Q" for r in fil),
            "sec_first_accept": min((r["acceptanceDateTime"] for r in fil), default=None),
            "sec_last_accept": max((r["acceptanceDateTime"] for r in fil), default=None),
            "sec_mdna_ok": sum(r["mdna_status"] == "OK" for r in fil),
            "sec_first_received_by_system": min((r["retrieved_utc"] for r in fil), default=None),
            "news_historical": "SOURCE_MISSING (no historical news source connected)",
            "news_live_source": "Benzinga real-time stream + REST gap fill (production store)",
            "news_live_articles": len({x.key.split('#')[0] for x in a}),
            "news_live_first_published": min((x.published_at.isoformat() for x in a), default=None),
            "news_live_last_published": max((x.published_at.isoformat() for x in a), default=None),
            "panel_rows_2020_2026": len(rr),
            "panel_rows_with_label_and_price_features": sum(r.get("label") is not None and r.get("beta") is not None for r in rr),
            "khalil_export": "NOT_PROVIDED",
        })
    return out


def live_alignment(cfg, arts, cov):
    days = cal.trading_days(date(2026, 11, 19), date(2026, 12, 3))
    out = []
    for k, d in enumerate(days):
        lo, hi = P.news_window(days, k)
        for c in cfg["companies"]:
            t = c["ticker"]
            st, got = P.assign_news(arts, t, lo, hi, cov)
            after = [a for a in arts if t in a.tickers and hi < a.available_at <= hi + timedelta(hours=18)]
            delays = sorted((a.received_at - a.published_at).total_seconds() for a in got)
            out.append({"ticker": t, "date": d.isoformat(), "cutoff_utc": hi.isoformat(), "news_status": st,
                        "articles_in_window": len({a.key.split("#")[0] for a in got}), "versions_in_window": len(got),
                        "of_which_published_before_previous_cutoff_but_received_after": sum(a.published_at <= lo for a in got),
                        "gap_fill_or_replay_versions": sum(a.via != "stream" for a in got),
                        "median_receive_delay_s": delays[len(delays) // 2] if delays else None,
                        "articles_after_cutoff_moved_to_next_day": len(after),
                        "prices": "NOT_AVAILABLE (no regular-session daily bars for these firms in this window)",
                        "label": "NOT_SCOREABLE_YET"})
    return out


def leakage_check(cfg, priv, base_rows, base_preds, test_rows):
    """Add one article for one company that arrives 1 second after a test-day cutoff (and one only published before
    but received after). The day's features and all four predictions must not change."""
    d = test_rows[len(test_rows) // 2]["date"]
    t = test_rows[len(test_rows) // 2]["ticker"]
    cut = P.cutoff_utc(date.fromisoformat(d))
    start = cut - timedelta(days=3)
    cov = P.Coverage([(start, cut + timedelta(days=3))])
    late = [P.Article("synthetic-late#1", (t,), cut + timedelta(seconds=1), cut + timedelta(seconds=1), "late"),
            P.Article("synthetic-late#2", (t,), cut - timedelta(minutes=5), cut + timedelta(seconds=1), "late2")]
    rows0, test0, preds0, _, _ = run(cfg, priv, 128, [], cov)
    rows1, test1, preds1, _, _ = run(cfg, priv, 128, late, cov)
    rid = f"{t}|{d}"
    r0 = next(r for r in rows0 if r["row_id"] == rid); r1 = next(r for r in rows1 if r["row_id"] == rid)
    feats_same = all(r0.get(k) == r1.get(k) for k in ("news_status", "news_count", "news_keys", *M.PRICE, "sec_accession"))
    pred_same = all(abs(preds0[g][rid] - preds1[g][rid]) == 0 for g in preds0)
    nxt = [r for r in rows1 if r["ticker"] == t and r["date"] > d][0]
    return {"row": rid, "cutoff_utc": cut.isoformat(), "features_unchanged": feats_same,
            "predictions_unchanged": pred_same, "late_articles_land_on_next_day": nxt["news_keys"],
            "next_day": nxt["date"]}


def rehearsal(cfg, priv, rows, ctx, config_sha, commit, inputs):
    """One complete simulated trading day: predict at the 2026-02-26 cutoff, then score after the 2026-02-27 close."""
    d = "2026-02-26"
    pool = [r for r in E.eligible(rows)]
    train = E.purge_before([r for r in pool if r["date"] < d], d)
    test = [r for r in rows if r["date"] == d and r.get("beta") is not None and all(r.get(c) is not None for c in M.PRICE)]
    ledger = priv / "out" / "forward_log_rehearsal.jsonl"
    if ledger.exists():
        ledger.unlink()  # rehearsal ledger only; a real forward ledger is never deleted
    preds, alphas = {}, {}
    for g, blocks in E.GROUPS.items():
        p, a = E.fit_group(blocks, train, test, ctx, cfg["model"]["alpha_grid"])
        preds[g] = {r["ticker"]: float(v) for r, v in zip(test, p)}
        alphas[g] = a
    models = {"method": "ridge", "alpha": alphas, "sec_encoder": {"cell": "MiniLM-L6-v2@128", "onnx_sha256": "6fd5d72f…"},
              "train_rows_sha256": hashlib.sha256(",".join(r["row_id"] for r in train).encode()).hexdigest(),
              "code_commit": commit}
    snap = {"row_inputs_sha256": {r["ticker"]: P.row_hash(r, ["beta", *M.PRICE, "sec_accession", "news_status", "news_keys"]) for r in test},
            **inputs}
    h = FL.append_prediction(ledger, "pilot-rehearsal-v1", P.cutoff_utc(date.fromisoformat(d)).isoformat(), snap,
                             models, config_sha, preds, simulated=True)
    labels = {r["ticker"]: r["label"] for r in test if r.get("label") is not None}
    matured = datetime(2026, 2, 27, 21, 0, tzinfo=timezone.utc).isoformat()
    FL.append_score(ledger, h, matured, labels)
    refused = []
    for fn in (lambda: FL.append_prediction(ledger, "pilot-rehearsal-v1", P.cutoff_utc(date.fromisoformat(d)).isoformat(), snap, models, config_sha, preds, simulated=True),
               lambda: FL.append_score(ledger, h, matured, labels)):
        try:
            fn(); refused.append(False)
        except FL.LedgerError:
            refused.append(True)
    recs = FL.read(ledger)
    return {"ledger": ledger.name, "records": [r["kind"] for r in recs], "chain_ok": True,
            "duplicate_prediction_refused": refused[0], "duplicate_score_refused": refused[1],
            "n_companies": len(test), "train_rows": len(train)}


def stability(cfg, priv, base, alt_L=123):
    """Fixed texts, news, companies, dates; only the SEC representation cell changes (chunk length axis)."""
    out = {}
    res = {}
    for L in (128, alt_L):
        rows, test_rows, preds, folds, ctx = run(cfg, priv, L, [], P.Coverage())
        res[L] = (test_rows, preds, E.summarize(test_rows, preds, cfg))
    t128, p128, s128 = res[128]; t123, p123, s123 = res[alt_L]
    assert [r["row_id"] for r in t128] == [r["row_id"] for r in t123]
    by_day = defaultdict(list)
    for r in t128:
        by_day[r["date"]].append(r["row_id"])
    for g in ("B", "D"):
        rhos = [M.spearman([p128[g][k] for k in ks], [p123[g][k] for k in ks]) for ks in by_day.values()]
        out[g] = {"mse@128": s128["groups"][g]["mse"], f"mse@{alt_L}": s123["groups"][g]["mse"],
                  "mean_daily_rank_corr_128_vs_alt": float(np.nanmean(rhos)),
                  "share_days_identical_rank": float(np.mean([x == 1.0 for x in rhos]))}
    out["D-B"] = {"@128": s128["pairs"]["D-B"], f"@{alt_L}": s123["pairs"]["D-B"]}
    out["D-C"] = {"@128": s128["pairs"]["D-C"], f"@{alt_L}": s123["pairs"]["D-C"]}
    out["B-A"] = {"@128": s128["pairs"]["B-A"], f"@{alt_L}": s123["pairs"]["B-A"]}
    out["pending_cells"] = cfg["representation_cells"]["pending"]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--private", required=True)
    a = ap.parse_args(argv)
    cfgp = Path(a.config)
    cfg = json.loads(cfgp.read_text(encoding="utf-8"))
    priv = Path(a.private)
    (priv / "out").mkdir(exist_ok=True)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    inputs = {n: sha(priv / n) for n in ("crsp_pilot_daily.csv", "sec_manifest.json", "sec_text_index.json",
                                        "sec_vec_MiniLM-L6-v2@128.npy", "sec_vec_MiniLM-L6-v2@123.npy",
                                        "news_live_export.jsonl")}
    arts = live_articles(priv, cfg["identity"]["ticker_aliases"])
    cov = coverage_live()
    # Historical panel: the news source did not exist before 2026-11-19, so every historical window is SOURCE_MISSING.
    rows, test_rows, preds, folds, ctx = run(cfg, priv, 128, arts, cov)
    summary = E.summarize(test_rows, preds, cfg)
    _, _, _, _, _, _, idx = load_inputs(cfg, priv)
    cov_tab = coverage_table(cfg, priv, rows, idx, arts)
    live = live_alignment(cfg, arts, cov)
    leak = leakage_check(cfg, priv, rows, preds, test_rows)
    stab = stability(cfg, priv, summary)
    reh = rehearsal(cfg, priv, rows, ctx, sha(cfgp), commit, inputs)
    status_counts = Counter(r["news_status"] for r in rows)
    data_class = Counter(r["data_class"] for r in rows)
    out = priv / "out"
    with open(out / "panel_private.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps({k: v for k, v in r.items()}, default=str) + "\n")
    for name, tab in (("coverage_by_company.csv", cov_tab), ("live_news_alignment.csv", live)):
        with open(out / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(tab[0].keys()))
            w.writeheader(); w.writerows(tab)
    result = {"config_sha256": sha(cfgp), "code_commit": commit, "inputs_sha256": inputs,
              "target_run": cfg["targets"]["pilot_run"]["name"], "primary_target_status": cfg["targets"]["primary_frozen"]["status_on_current_inputs"],
              "panel_rows": len(rows), "news_status_counts": status_counts, "data_class_counts": data_class,
              "folds": folds, "summary": summary, "leakage_check": leak, "stability_chunk_axis": stab, "rehearsal": reh,
              "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (out / "results.json").write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"rows": len(rows), "test_rows": summary["n_rows"], "days": summary["n_trading_days"],
                      "mse": {g: round(v["mse"], 8) for g, v in summary["groups"].items()},
                      "leak_ok": leak["features_unchanged"] and leak["predictions_unchanged"]}, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
