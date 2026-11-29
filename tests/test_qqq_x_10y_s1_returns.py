import csv
import random
from datetime import date, timedelta

from scripts.qqq_x_10y import s1_returns as R


def _regimes(tmp_path, n=80, dd=((30, 50, "3"),), rb=((50, 60, "3"),)):
    rows, d, k = [], date(2017, 1, 2), 0
    while len(rows) < n:
        if d.weekday() < 5:
            ph, ev = "NARROW", ""
            for a, b, e in dd:
                if a <= k < b:
                    ph, ev = "DRAWDOWN", e
            for a, b, e in rb:
                if a <= k < b:
                    ph, ev = "REBOUND", e
            px = 100 + k * 0.5 + (3 if k % 7 == 0 else 0)
            rows.append({"date": d.isoformat(), "open": px, "close": px + 0.2, "phase": ph, "event_id": ev})
            k += 1
        d += timedelta(days=1)
    p = tmp_path / "reg.csv"
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0])); w.writeheader(); w.writerows(rows)
    return R.load_regimes(p)


def _row(day, posts, authors, status, B=None, S=None, votes=None):
    return {"signal_day": day, "posts": posts, "known_authors": authors, "status": status, "B": B, "S": S, "_votes": votes or {}}


def _v(b, s, n=0, prefix="a"):
    return {**{f"{prefix}b{i}": "bullish" for i in range(b)}, **{f"{prefix}s{i}": "bearish" for i in range(s)},
            **{f"{prefix}n{i}": "neutral" for i in range(n)}}


def test_episodes_count_a_drawdown_and_its_rebound_once_and_each_narrow_run_once(tmp_path):
    dates, _, _, phase, ep = _regimes(tmp_path)
    assert ep[0] == ep[29] != ep[60] and ep[30] == ep[59] == "E3"
    assert len(set(ep)) == 3


def test_day_states_are_nested_with_named_denominators(tmp_path):
    reg = _regimes(tmp_path)
    d = [x.isoformat() for x in reg[0]]
    sig = [_row(d[0], 0, 0, "MISSING_PAGES"), _row(d[1], 5, 4, "BELOW_10_OBSERVED"), _row(d[2], 30, 12, "PROVISIONAL_10"),
           _row(d[35], 40, 15, "MEETS_10", 8, 4)]
    a = {r["year"]: r for r in R.day_states({"MAIN": sig}, reg)}["ALL"]
    assert (a["planned_days"], a["with_posts_days"], a["candidate_days"], a["qualifying_days"]) == (4, 3, 2, 1)
    assert a["candidate_share_of_with_posts"] == round(2 / 3, 4) and a["qualifying_episodes"] == 1 and a["candidate_episodes"] == 2


def test_three_base_rates_and_same_day_switch_causes(tmp_path):
    reg = _regimes(tmp_path)
    d = [x.isoformat() for x in reg[0]]
    main = [_row(d[1], 30, 12, "MEETS_10", 9, 3, _v(9, 3)),                      # P4
            _row(d[2], 30, 12, "MEETS_10", 6, 6, _v(6, 6)),                      # P3, no switch
            _row(d[3], 30, 12, "MEETS_10", 8, 4, _v(8, 4)),                      # 2/3 is P4 -> engaged P3 by a vote change
            _row(d[5], 30, 12, "MEETS_10", 2, 9, _v(2, 9))]
    e1 = _v(5, 5)                                                                 # four bullish authors filtered out
    e3 = {**_v(8, 4), "ab0": "bearish", "ab1": "bearish"}                         # two retained authors changed vote
    eng = [_row(d[1], 20, 10, "MEETS_10", 5, 5, e1), _row(d[2], 20, 10, "MEETS_10", 6, 6, _v(6, 6)),
           _row(d[3], 20, 12, "MEETS_10", 6, 6, e3), _row(d[4], 20, 10, "MEETS_10", 9, 1, _v(9, 1))]
    rows, sw, summ = R.table_b({"MAIN": main, "ENGAGED": eng}, reg)
    assert summ == {"main_qualifying": 4, "engaged_qualifying": 4, "both": 3, "main_only": 1, "engaged_only": 1, "same_day_bucket_switches": 2}
    a = [r for r in sw if r["state"] == "ALL"][0]
    assert (a["same_days"], a["bucket_switched_days"], a["switch_filtered_authors_only"], a["switch_retained_votes_changed_only"]) == (3, 2, 1, 1)
    assert (a["filtered_authors"], a["changed_retained_votes"]) == (4, 2) and a["bucket_moves_main_to_engaged"] == "P3->P3=1;P4->P3=2"
    ta = R.table_a({"MAIN": main, "ENGAGED": eng}, reg)
    r = [x for x in ta if x["tier"] == "MAIN" and x["state"] == "ALL" and x["bucket"] == "ALL"][0]
    assert (r["signal_days"], r["base_tier_days"], r["base_both_days"]) == (4, 4, 3)
    assert r["base_all_days"] == len([i for i in range(len(reg[0])) if i + 10 < len(reg[0])]) and r["base_all_up"] <= r["base_all_days"]
    assert r["coverage"] == "INSUFFICIENT" and not r["held_out_split"]
    assert all(x["sensitivity_post_hoc"] for x in ta if x["tier"] == "ENGAGED")
    rb = [x for x in rows if x["tier"] == "ENGAGED" and x["state"] == "ALL" and x["bucket"] == "ALL"][0]
    assert rb["signal_days"] == 3 and rb["base_tier_days"] == 4


def test_bootstrap_blocks_come_from_the_calendar_so_two_drawdowns_months_apart_never_share_a_block(tmp_path):
    reg = _regimes(tmp_path, n=260, dd=((30, 40, "1"), (150, 160, "2")), rb=())
    dates, _, _, phase, ep = reg
    cal = list(range(len(dates) - 10))
    dd = {i for i in cal if phase[i] == "DRAWDOWN"}
    rng = random.Random(7)
    for _ in range(300):
        for b in R.calendar_blocks(cal, 20, rng):
            assert len({ep[i] for i in b if i in dd}) <= 1
    # filtering to the phase first would glue the end of the first drawdown to the start of the second
    filtered = sorted(dd)
    assert ep[filtered[9]] != ep[filtered[10]] and filtered[10] - filtered[9] > 100
    up = {i: int(i % 3 == 0) for i in cal}
    lo, hi = R.bootstrap_diff(cal, dd, set(cal), up, 20, draws=400)
    assert lo is not None and lo <= hi
