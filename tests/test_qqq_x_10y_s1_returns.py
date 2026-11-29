import csv
from datetime import date, timedelta

from scripts.qqq_x_10y import s1_returns as R


def _regimes(tmp_path, n=80):
    rows, d, k = [], date(2017, 1, 2), 0
    while len(rows) < n:
        if d.weekday() < 5:
            ph = "NARROW" if k < 30 else "DRAWDOWN" if k < 50 else "REBOUND" if k < 60 else "NARROW"
            ev = "3" if 30 <= k < 60 else ""
            px = 100 + k * 0.5
            rows.append({"date": d.isoformat(), "open": px, "close": px + 0.2, "phase": ph, "event_id": ev})
            k += 1
        d += timedelta(days=1)
    p = tmp_path / "reg.csv"
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0])); w.writeheader(); w.writerows(rows)
    return R.load_regimes(p)


def _row(day, posts, authors, status, B=None, S=None):
    return {"signal_day": day, "posts": posts, "known_authors": authors, "status": status, "B": B, "S": S}


def test_episodes_count_a_drawdown_and_its_rebound_once_and_each_narrow_run_once(tmp_path):
    dates, _, _, phase, ep = _regimes(tmp_path)
    assert ep[0] == ep[29] != ep[60] and ep[30] == ep[59] == "E3"
    assert len(set(ep)) == 3


def test_day_states_are_nested_with_named_denominators(tmp_path):
    reg = _regimes(tmp_path)
    d = [x.isoformat() for x in reg[0]]
    sig = [_row(d[0], 0, 0, "MISSING_PAGES"), _row(d[1], 5, 4, "BELOW_10_OBSERVED"), _row(d[2], 30, 12, "PROVISIONAL_10"),
           _row(d[35], 40, 15, "MEETS_10", 8, 4)]
    rows = {r["year"]: r for r in R.day_states({"MAIN": sig}, reg)}
    a = rows["ALL"]
    assert (a["planned_days"], a["with_posts_days"], a["candidate_days"], a["qualifying_days"]) == (4, 3, 2, 1)
    assert a["candidate_share_of_with_posts"] == round(2 / 3, 4) and a["qualifying_episodes"] == 1 and a["candidate_episodes"] == 2


def test_same_day_table_counts_bucket_switches_and_only_days_qualifying_in_both(tmp_path):
    reg = _regimes(tmp_path)
    d = [x.isoformat() for x in reg[0]]
    main = [_row(d[1], 30, 12, "MEETS_10", 9, 3), _row(d[2], 30, 12, "MEETS_10", 6, 6), _row(d[3], 30, 12, "MEETS_10", 2, 9)]
    eng = [_row(d[1], 20, 10, "MEETS_10", 5, 5), _row(d[2], 20, 10, "MEETS_10", 6, 6), _row(d[4], 20, 10, "MEETS_10", 9, 1)]
    rows, sw, summ = R.table_b({"MAIN": main, "ENGAGED": eng}, reg)
    assert summ == {"main_qualifying": 3, "engaged_qualifying": 3, "both": 2, "main_only": 1, "engaged_only": 1, "same_day_bucket_switches": 1}
    allrow = [r for r in sw if r["state"] == "ALL"][0]
    assert (allrow["same_days"], allrow["bucket_switched_days"], allrow["up_h10"]) == (2, 1, 2)
    assert "P4->P3=1" in allrow["bucket_moves_main_to_engaged"]
    assert {r["tier"] for r in rows} == {"MAIN", "ENGAGED"} and all(r["evidence"] == "INSUFFICIENT" for r in rows)
    a = R.table_a({"MAIN": main, "ENGAGED": eng}, reg)
    assert sum(r["signal_days"] for r in a if r["tier"] == "MAIN" and r["state"] == "ALL") == 3
    assert all(r["sensitivity"] for r in a if r["tier"] == "ENGAGED")
