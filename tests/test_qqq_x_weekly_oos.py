"""qqq-x-weekly-oos-v1 rules on synthetic weeks and prices (no real figure)."""
from datetime import date, timedelta

from scripts.qqq_x_10y import weekly_oos as W


def _prices(n_days=700, start=date(2023, 1, 2)):
    q, s, d, i = {}, {}, start, 0
    while len(q) < n_days:
        if d.weekday() < 5:
            pq = 100 * (1.0004 ** i) * (1 + 0.01 * ((i * 7) % 5 - 2) / 2)
            ps = 200 * (1.0003 ** i) * (1 + 0.008 * ((i * 3) % 5 - 2) / 2)
            q[d.isoformat()] = (pq * 0.999, pq); s[d.isoformat()] = (ps * 0.999, ps); i += 1
        d += timedelta(days=1)
    return q, s


def _table(first_monday, n, gaps=()):
    weeks = []
    for j in range(n):
        wk = (first_monday + timedelta(days=7 * j)).isoformat()
        if j in gaps:
            weeks.append(dict(week=wk, bull=0, bear=0, neutral=0, reason="NOT_SAMPLED"))
        else:
            weeks.append(dict(week=wk, bull=10 + j % 4, bear=2 + j % 3, neutral=3, reason=None))
    return dict(weeks=weeks)


def test_change_only_between_adjacent_weeks_and_never_across_a_gap():
    q, s = _prices()
    rows = W.build_rows(_table(date(2024, 1, 1), 10, gaps=(4,)), q, s)
    assert rows[4]["share"] is None and rows[4]["change"] is None
    assert rows[5]["share"] is not None and rows[5]["change"] is None          # the week after a gap has no change
    assert rows[6]["change"] is not None
    assert rows[0]["change"] is None
    r = rows[1]
    assert abs(r["share"] - 100 * r["bear"] / (r["bull"] + r["bear"] + r["neutral"])) < 1e-12
    assert abs(r["share_dir"] - 100 * r["bear"] / (r["bull"] + r["bear"])) < 1e-12


def test_entry_is_the_first_trading_day_after_sunday_and_exit_ten_trading_days_on():
    q, s = _prices()
    rows = W.build_rows(_table(date(2024, 1, 1), 3), q, s)
    r = rows[1]                                                                 # week of 2024-01-08
    assert r["entry"] == "2024-01-15"                                           # Monday after Sunday 01-14
    days = sorted(q)
    assert days.index(r["exit"]) - days.index(r["entry"]) == W.H - 1
    assert abs(r["r_q"] - (q[r["exit"]][1] / q[r["entry"]][0] - 1)) < 1e-12
    assert abs(r["resid"] - (r["r_q"] - r["beta"] * r["r_s"])) < 1e-12


def test_unmatured_week_has_no_outcome():
    q, s = _prices(n_days=300)
    last_day = date.fromisoformat(max(q))
    monday = last_day - timedelta(days=last_day.weekday())
    rows = W.build_rows(dict(weeks=[dict(week=monday.isoformat(), bull=3, bear=1, neutral=1, reason=None)]), q, s)
    assert rows[0]["r_q"] is None and rows[0]["q_down"] is None


def test_oos_purges_overlapping_outcomes_and_scores_the_same_weeks():
    q, s = _prices()
    rows = W.build_rows(_table(date(2024, 1, 1), 60), q, s)
    preds = W.oos(rows, "q_down")
    assert preds
    by = {r["week"]: r for r in rows}
    for p in preds:
        assert all(m in p for m in ("M1", "M2", "M3"))
        train = [r for r in rows if r["change"] is not None and r["q_down"] is not None and r["exit"] < p["entry"]]
        assert p["train"] == len(train) >= W.MIN_TRAIN
        assert by[p["week"]]["exit"] >= p["entry"]                              # its own outcome is never in its training rows


def test_tie_and_zero_rules_in_describe():
    rows = [dict(week=f"2024-0{m}-01", change=c, q_down=y) for m, c, y in ((1, 1.0, 1), (2, 0.0, 0), (3, None, 1), (4, -2.0, 1))]
    d = W.describe(rows, "q_down")
    assert d["pairs"] == 3 and d["rose"]["n"] == 1 and d["not_rose"]["n"] == 2       # zero change is not a rise; no change is dropped
