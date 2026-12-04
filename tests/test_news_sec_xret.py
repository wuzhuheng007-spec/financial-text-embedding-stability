"""Synthetic tests for the news + SEC -> market-adjusted return pilot. No real data, prices, text or identifiers."""
from __future__ import annotations

import json
import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from scripts.news_sec_xret import experiment as E
from scripts.news_sec_xret import forward_log as FL
from scripts.news_sec_xret import model as M
from scripts.news_sec_xret import panel as P
from scripts.news_sec_xret.sec_fetch import Fetcher, StopRun, select_filings

CFG = json.loads((Path(__file__).resolve().parents[1] / "configs" / "news_sec_xret_pilot_v1.json").read_text(encoding="utf-8"))
UTC = timezone.utc


def bdays(n, start=date(2021, 1, 4)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def synth(n_days=520, tickers=("AAA", "BBB", "CCC", "DDD"), news_signal=0.0, seed=7):
    rng = random.Random(seed)
    days = bdays(n_days)
    rm = [rng.gauss(0.0004, 0.01) for _ in days]
    rets, arts = {"BEN": rm}, []
    for t in tickers:
        b = rng.uniform(0.8, 1.3)
        sig = []
        for k, d in enumerate(days):
            s = rng.choice([0, 1]) if news_signal else 0
            sig.append(s)
            if s:  # an article before the day-k cutoff; it moves the day k+1 return
                c = P.cutoff_utc(d) - timedelta(hours=2)
                arts.append(P.Article(f"{t}-{k}", (t,), c, c + timedelta(seconds=3), "x", "stream"))
        rets[t] = [b * rm[k] + rng.gauss(0, 0.012) + (news_signal * sig[k - 1] if k else 0) for k in range(len(days))]
    return days, rets, list(tickers), arts


def full_cov(days):
    return P.Coverage([(P.cutoff_utc(days[0]) - timedelta(days=2), P.cutoff_utc(days[-1]) + timedelta(days=2))])


def build(days, rets, tickers, arts, cov, title_vec=None):
    rows = P.build_rows(days, rets, tickers, "BEN", {}, arts, cov, datetime(2020, 1, 1, tzinfo=UTC),
                        {"window_trading_days": 60, "min_observations": 40})
    ctx = {"sec_vecs": np.zeros((1, 4)), "k_sec": 2, "title_vec": title_vec or {}, "k_news": 2}
    return rows, ctx


def test_cutoff_is_1530_new_york_across_dst():
    assert P.cutoff_utc(date(2024, 1, 30)).isoformat() == "2024-01-30T20:30:00+00:00"
    assert P.cutoff_utc(date(2024, 7, 1)).isoformat() == "2024-07-01T19:30:00+00:00"


def test_sec_time_takes_the_later_reading():
    t = P.sec_time("2024-02-01T15:00:00.000Z")
    assert t == datetime(2024, 2, 1, 20, 0, tzinfo=UTC)  # 15:00 read as New York time (EST)


def test_after_close_news_goes_to_next_prediction_and_status_kinds():
    days = bdays(3)
    cov = P.Coverage([(P.cutoff_utc(days[0]) - timedelta(days=1), P.cutoff_utc(days[1]) + timedelta(minutes=1))])
    after_close = P.cutoff_utc(days[0]) + timedelta(hours=1)
    a = P.Article("k#1", ("AAA",), after_close, after_close)
    lo, hi = P.news_window(days, 0)
    assert P.assign_news([a], "AAA", lo, hi, cov)[0] == "NO_NEWS"
    lo, hi = P.news_window(days, 1)
    st, got = P.assign_news([a], "AAA", lo, hi, cov)
    assert st == "HAS_NEWS" and got == [a]
    lo, hi = P.news_window(days, 2)  # source stopped one minute after day-1 cutoff
    assert P.assign_news([a], "AAA", lo, hi, cov)[0] == "SOURCE_MISSING"


def test_received_late_uses_received_time():
    days = bdays(2)
    cov = full_cov(days)
    c = P.cutoff_utc(days[0])
    a = P.Article("k#1", ("AAA",), c - timedelta(hours=1), c + timedelta(seconds=1))
    lo, hi = P.news_window(days, 0)
    assert P.assign_news([a], "AAA", lo, hi, cov)[0] == "NO_NEWS"


def test_beta_ignores_day_t_and_later():
    rng = random.Random(1)
    rm = [rng.gauss(0, 0.01) for _ in range(200)]
    ri = [1.2 * x + rng.gauss(0, 0.005) for x in rm]
    b1, _ = P.beta_at(ri, rm, 150, 100, 50)
    ri2 = ri[:150] + [9.9] * 50
    b2, _ = P.beta_at(ri2, rm, 150, 100, 50)
    assert b1 == b2
    assert P.beta_at(ri, rm, 30, 100, 50)[0] is None


def test_latest_filing_by_availability():
    fs = [P.Filing("AAA", "a1", "10-Q", "2024-01-10T10:00:00.000Z", datetime(2026, 1, 1, tzinfo=UTC), 0, True),
          P.Filing("AAA", "a2", "10-K", "2024-02-01T15:20:00.000Z", datetime(2026, 1, 1, tzinfo=UTC), 1, True)]
    # 15:20 literal read as New York time is before a 15:30 cutoff on that day
    f, prev = P.latest_filing(fs, P.cutoff_utc(date(2024, 2, 1)))
    assert f.accession == "a2" and prev.accession == "a1"
    f, _ = P.latest_filing(fs, P.cutoff_utc(date(2024, 1, 31)))
    assert f.accession == "a1"


def test_late_article_changes_neither_features_nor_predictions():
    days, rets, tickers, arts = synth(news_signal=0.004)
    cov = full_cov(days)
    rows0, ctx = build(days, rets, tickers, arts, cov)
    t0, p0, _ = E.walk_forward(rows0, ctx, CFG, days[300])
    probe = t0[len(t0) // 2]
    d = date.fromisoformat(probe["date"])
    cut = P.cutoff_utc(d)
    late = arts + [P.Article("late#1", (probe["ticker"],), cut + timedelta(seconds=1), cut + timedelta(seconds=1)),
                   P.Article("late#2", (probe["ticker"],), cut - timedelta(minutes=1), cut + timedelta(seconds=2))]
    rows1, ctx1 = build(days, rets, tickers, late, cov)
    t1, p1, _ = E.walk_forward(rows1, ctx1, CFG, days[300])
    r0 = next(r for r in rows0 if r["row_id"] == probe["row_id"])
    r1 = next(r for r in rows1 if r["row_id"] == probe["row_id"])
    for k in ("news_status", "news_count", "news_keys", *M.PRICE):
        assert r0[k] == r1[k]
    for g in p0:
        assert p0[g][probe["row_id"]] == p1[g][probe["row_id"]]
    nxt = next(r for r in rows1 if r["ticker"] == probe["ticker"] and r["date"] > probe["date"])
    assert {"late#1", "late#2"} <= set(nxt["news_keys"])


def test_purge_and_identical_rows_across_groups():
    days, rets, tickers, arts = synth()
    rows, ctx = build(days, rets, tickers, arts, full_cov(days))
    test, preds, folds = E.walk_forward(rows, ctx, CFG, days[300])
    assert all(set(preds[g]) == set(preds["A"]) for g in preds)
    for f in folds:
        tr = E.purge_before([r for r in E.eligible(rows) if r["date"] < f["test_start"]], f["test_start"])
        assert all(r["label_matures_date"] < f["test_start"] for r in tr)
        assert len(tr) == f["n_train"]


def test_machinery_detects_a_planted_news_effect_and_reports_pairs():
    days, rets, tickers, arts = synth(news_signal=0.01)
    rows, ctx = build(days, rets, tickers, arts, full_cov(days))
    test, preds, _ = E.walk_forward(rows, ctx, CFG, days[300])
    s = E.summarize(test, preds, CFG)
    assert s["groups"]["C"]["mse"] < s["groups"]["A"]["mse"]
    assert s["pairs"]["D-A"]["ci95"][1] < 0
    assert set(s["pairs"]) == {"D-A", "D-B", "D-C", "B-A", "C-A"}
    assert s["daily_rank_correlation"].startswith("NOT_REPORTED")


def test_no_news_vs_source_missing_are_different_features():
    days = bdays(3)
    rows_ok = [{"news_status": "NO_NEWS", "news_count": 0, "news_keys": []}]
    rows_miss = [{"news_status": "SOURCE_MISSING", "news_count": 0, "news_keys": []}]
    a = M.block_news(rows_ok, rows_ok, {}, 2)
    b = M.block_news(rows_miss, rows_miss, {}, 2)
    assert not np.array_equal(a, b)


def test_forward_log_is_append_only(tmp_path):
    p = tmp_path / "log.jsonl"
    h = FL.append_prediction(p, "r", "2026-01-02T20:30:00+00:00", {"x": "1"}, {"m": 1}, "cfg",
                             {"A": {"AAA": 0.01}}, generated_utc="2026-01-02T20:00:00+00:00")
    with pytest.raises(FL.LedgerError):
        FL.append_prediction(p, "r", "2026-01-02T20:30:00+00:00", {}, {}, "cfg", {"A": {"AAA": 0.5}},
                             generated_utc="2026-01-02T20:00:00+00:00")
    with pytest.raises(FL.LedgerError):
        FL.append_prediction(p, "r2", "2026-01-02T20:30:00+00:00", {}, {}, "cfg", {"A": {}},
                             generated_utc="2026-01-02T21:00:00+00:00")
    with pytest.raises(FL.LedgerError):
        FL.append_score(p, h, "2026-01-05T21:00:00+00:00", {"AAA": 0.0}, scored_utc="2026-01-05T20:00:00+00:00")
    FL.append_score(p, h, "2026-01-05T21:00:00+00:00", {"AAA": 0.0}, scored_utc="2026-01-05T22:00:00+00:00")
    recs = FL.read(p)
    assert [r["kind"] for r in recs] == ["PREDICTION", "SCORE"]
    assert recs[0]["predictions"]["A"]["AAA"] == 0.01
    lines = p.read_bytes().splitlines()
    p.write_bytes(lines[0].replace(b"0.01", b"0.02") + b"\n" + lines[1] + b"\n")
    with pytest.raises(FL.LedgerError):
        FL.read(p)


def test_sec_fetch_stops_on_429_without_retry(tmp_path):
    from urllib.error import HTTPError
    calls = []

    def opener(req, timeout):
        calls.append(req.full_url)
        raise HTTPError(req.full_url, 429, "Too Many", {}, None)
    f = Fetcher(tmp_path, 0.0, opener=opener, ua="test agent test@test.invalid")
    with pytest.raises(StopRun):
        f.get("https://data.sec.gov/submissions/CIK0000000001.json")
    assert len(calls) == 1
    with pytest.raises(StopRun):
        f.get("https://example.org/x")


def test_select_filings_original_forms_only():
    rows = [{"accessionNumber": "1", "form": "10-Q", "acceptanceDateTime": "2020-05-01T20:00:00.000Z"},
            {"accessionNumber": "2", "form": "10-Q/A", "acceptanceDateTime": "2020-05-02T20:00:00.000Z"},
            {"accessionNumber": "3", "form": "8-K", "acceptanceDateTime": "2020-05-03T20:00:00.000Z"},
            {"accessionNumber": "4", "form": "10-K", "acceptanceDateTime": "2018-05-03T20:00:00.000Z"}]
    assert [r["accessionNumber"] for r in select_filings(rows, ["10-K", "10-Q"], "2019-01-01", "2026-02-27")] == ["1"]


def test_moving_block_ci_keeps_days_whole_and_is_reproducible():
    x = np.array([0.0, 1.0] * 50)
    a = M.moving_block_ci(x, 5, 200, 3)
    b = M.moving_block_ci(x, 5, 200, 3)
    assert a == b and a[1] <= a[0] <= a[2]


def test_month_blocks_cover_the_range():
    s = E.month_starts(date(2026, 8, 1), date(2026, 11, 20))
    assert [d.isoformat() for d in s] == ["2026-08-01", "2026-09-01", "2026-10-01", "2026-11-01"]
    assert E.month_starts(date(2025, 12, 1), date(2026, 1, 5))[-1] == date(2026, 1, 1)
