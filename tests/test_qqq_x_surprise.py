"""Surprise experiment (protocol qqq-x-10y-surprise-v1) on synthetic prices and votes only."""
import json
import math
import random
from datetime import date, timedelta

import pytest

from scripts.qqq_x_10y import surprise_exp as X


def _calendar(n=2560, start=date(2016, 11, 28)):
    d, out = start, []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _market(seed=1):
    rng = random.Random(seed)
    dates = _calendar()
    cls, opn, c = [], [], 100.0
    for _ in dates:
        o = c * (1 + rng.gauss(0, 0.002)); c = o * (1 + rng.gauss(0.0003, 0.01)); opn.append(o); cls.append(c)
    phase = ["NARROW" if i % 50 < 30 else "OTHER" for i in range(len(dates))]
    ep = [f"R{i // 50}" for i in range(len(dates))]
    return dates, opn, cls, phase, ep


def test_tiers_follow_the_frozen_and_the_80_percent_rules():
    base = dict(pages_complete=True, posts=10, posts_labelled=10, B=8, S=4, prov_B=8, prov_S=4, status="MEETS_10")
    rows = [dict(base, signal_day="d1"), dict(base, signal_day="d2", status="PROVISIONAL_10", B=None, S=None, posts_labelled=8),
            dict(base, signal_day="d3", status="MISSING_LABELS", B=None, S=None, posts_labelled=7),
            dict(base, signal_day="d4", status="PROVISIONAL_10", pages_complete=False, B=None, S=None, posts_labelled=9),
            dict(base, signal_day="d5", status="BELOW_10_OBSERVED", B=5, S=4, prov_B=5, prov_S=4)]
    assert X.tier_rows(rows, "FORMAL") == {"d1": (8, 4)}
    assert X.tier_rows(rows, "COVER80") == {"d1": (8, 4), "d2": (8, 4)}           # 80 % labelled counts, 70 % and missing pages do not


def test_surprise_uses_only_earlier_days_inside_252_sessions_and_needs_20():
    dates, opn, cls, phase, ep = _market()
    days = {dates[i].isoformat(): (6, 4) for i in range(30, 1800, 5)}           # s = 0.4 every day
    days[dates[400].isoformat()] = (2, 8)                                       # one bearish day: s = 0.8
    rows, drop = X.dataset(dates, opn, cls, phase, ep, days)
    by = {r["i"]: r for r in rows}
    assert min(by) >= 30 + 5 * 20                                               # the first 20 valid days only build history
    assert drop["short_history"] == 20 and drop["no_outcome"] > 0               # split-crossing and immature outcomes dropped
    assert by[400]["surprise"] == pytest.approx(0.4) and by[405]["n_prior"] == 50   # 252 sessions back: days 155..400 in steps of 5
    assert by[405]["surprise"] == pytest.approx(0.4 - (49 * 0.4 + 0.8) / 50)
    assert all(r["y"] == int(r["r"] > 0.001) for r in rows) and all(r["split"] is not None for r in rows)
    for r in rows:                                                              # no holding period crosses a split boundary
        assert X.F.split_of(dates[r["i"]]) == X.F.split_of(dates[r["i"] + 10])


def test_logistic_fit_matches_the_closed_form_gradient_condition_and_penalty():
    rng = random.Random(3)
    X_ = [[rng.gauss(0, 1)] for _ in range(400)]
    y = [int(rng.random() < 1 / (1 + math.exp(-(0.3 + 1.2 * x[0])))) for x in X_]
    w = X.fit(X_, y)
    g0 = sum(1 / (1 + math.exp(-(w[0] + w[1] * x[0]))) - t for x, t in zip(X_, y))
    g1 = sum((1 / (1 + math.exp(-(w[0] + w[1] * x[0]))) - t) * x[0] for x, t in zip(X_, y)) + X.L2 * w[1]
    assert abs(g0) < 1e-8 and abs(g1) < 1e-8 and 0.8 < w[1] < 1.6
    assert abs(X.fit(X_, y, l2=1e6)[1]) < 1e-3                                  # the penalty shrinks the slope, not the intercept


def test_models_evaluate_on_the_same_dates_and_the_interval_is_reproducible():
    dates, opn, cls, phase, ep = _market(5)
    rng = random.Random(7)
    days = {dates[i].isoformat(): (rng.randint(5, 20), rng.randint(1, 10)) for i in range(25, 2540, 3)}
    rows, _ = X.dataset(dates, opn, cls, phase, ep, days)
    rec = X.models(rows)
    res = X.evaluate(rows, rec, dates)
    again = X.evaluate([dict(r) for r in rows], rec, dates)
    assert res == again
    by = {(r["split"], r["pair"]): r for r in res["pairs"]}
    for sp in ("DEV", "VAL", "TEST", "RECENT"):
        n = next(r["days"] for r in res["brier"] if r["split"] == sp)
        assert all(by[(sp, f"{a}-{b}")]["days"] == n for a, b in X.PAIRS)         # every model on the same days
    rec_n = next(r for r in res["brier"] if r["split"] == "RECENT")["days"]
    assert 0 < rec_n < next(r for r in res["brier"] if r["split"] == "TEST")["days"]
    dev = next(r for r in res["brier"] if r["split"] == "DEV")
    assert dev["brier_A"] <= dev["brier_CONST"] + 1e-12                          # in-sample the fitted model is never worse than its intercept
    assert rec["dev_up_rate"] == pytest.approx(sum(r["y"] for r in rows if r["split"] == "DEV") / dev["days"])


def test_prospective_ledger_only_appends(tmp_path):
    dates, opn, cls, phase, ep = _market(9)
    days = {dates[i].isoformat(): (10, 5) for i in range(25, 1899, 4)}
    rows, _ = X.dataset(dates, opn, cls, phase, ep, days)
    for i, r in enumerate(rows):
        r["s"] += 0.001 * (i % 7)
    rec = X.models(rows)
    now, _ = X.dataset(dates, opn, cls, phase, ep, days, need_outcome=False)
    assert any(r["y"] is None for r in now)
    led = tmp_path / "prospective.jsonl"
    n1 = X.prospect(led, rec, now[-3:], "2026-12-04T00:00:00Z", "a" * 64)
    first = led.read_text(encoding="utf-8")
    n2 = X.prospect(led, rec, now[-5:], "2026-12-05T00:00:00Z", "b" * 64)        # later inputs never rewrite earlier lines
    assert (n1, n2) == (3, 2) and led.read_text(encoding="utf-8").startswith(first)
    assert len({json.loads(x)["signal_day"] for x in led.read_text(encoding="utf-8").splitlines()}) == 5
