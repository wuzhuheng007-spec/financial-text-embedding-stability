from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from scripts.qqq_x_10y import s1_signal as G

ET = ZoneInfo("America/New_York")
A = G.Attributor(date(2016, 11, 1), date(2026, 12, 31))


def at(y, m, d, hh, mm, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=ET).astimezone(timezone.utc)


def test_close_and_after_belong_to_the_next_trading_day():
    r = A.assign(at(2020, 3, 2, 15, 59, 59)); assert (r["signal_day"], r["part"]) == (date(2020, 3, 2), "REGULAR")
    r = A.assign(at(2020, 3, 2, 16, 0, 0)); assert (r["signal_day"], r["part"]) == (date(2020, 3, 3), "AFTER_PREV_CLOSE")
    assert r["entry_day"] == date(2020, 3, 4) and A.exit_day(date(2020, 3, 3), 10) == date(2020, 3, 17)


def test_the_nine_oclock_hour_splits_at_0930():
    assert A.assign(at(2020, 3, 3, 9, 29, 59))["part"] == "PRE_OPEN"
    assert A.assign(at(2020, 3, 3, 9, 30, 0))["part"] == "REGULAR"
    assert A.assign(at(2020, 3, 3, 9, 0))["signal_day"] == A.assign(at(2020, 3, 3, 9, 45))["signal_day"] == date(2020, 3, 3)


def test_weekend_holiday_and_early_close():
    r = A.assign(at(2020, 3, 7, 12, 0)); assert (r["signal_day"], r["part"]) == (date(2020, 3, 9), "NON_TRADING_DAY")
    r = A.assign(at(2020, 3, 6, 17, 0)); assert (r["signal_day"], r["part"]) == (date(2020, 3, 9), "AFTER_PREV_CLOSE")
    r = A.assign(at(2019, 12, 25, 10, 0)); assert (r["signal_day"], r["part"]) == (date(2019, 12, 26), "NON_TRADING_DAY")
    r = A.assign(at(2019, 11, 29, 12, 59)); assert r["signal_day"] == date(2019, 11, 29) and r["early_close_signal_day"]
    r = A.assign(at(2019, 11, 29, 13, 0)); assert (r["signal_day"], r["part"]) == (date(2019, 12, 2), "AFTER_PREV_CLOSE")
    h = A.window_hours(date(2020, 3, 9))                       # Fri 16:00 .. Mon 16:00, clocks spring forward on Sunday
    assert h == {"AFTER_PREV_CLOSE": 8.0, "NON_TRADING_DAY": 47.0, "PRE_OPEN": 9.5, "REGULAR": 6.5}
    assert A.window_hours(date(2019, 12, 2))["AFTER_PREV_CLOSE"] == 11.0   # after the 13:00 early close


def _units(day, hours):
    us = []
    for h in hours:
        s = int(datetime(*map(int, day.split("-")), h, 0, tzinfo=ET).timestamp())
        for q in ("Q_BARE", "Q_CASH"):
            us.append({"unit_id": f"s1:{day}:{h:02d}:{q}", "slice_id": f"{day}:{h:02d}", "month": day[:7], "day": day, "hour_et": h,
                       "session": "X", "query_id": q, "since_time": s, "until_time": s + 3600})
    return us


def _set(ids, authors):
    return {"MAIN": {i: {"id": i, "author": {"id": a}} for i, a in zip(ids, authors)}}


def test_funnel_maps_after_close_slices_to_the_next_signal_day_and_sorts_statuses():
    us = _units("2017-03-01", [10, 11, 17])
    by = {(u["hour_et"], u["query_id"]): u["unit_id"] for u in us}
    ust = {k: ("COMPLETE", 1, None) for k in by.values()}
    sets = {by[(10, "Q_BARE")]: _set([f"p{i}" for i in range(12)], [f"a{i}" for i in range(11)] + ["a0"]),
            by[(10, "Q_CASH")]: _set(["p0"], ["a0"]),
            by[(11, "Q_BARE")]: _set([], []), by[(11, "Q_CASH")]: _set([], []),
            by[(17, "Q_BARE")]: _set(["q1", "q2"], ["b1", "b1"]), by[(17, "Q_CASH")]: None}
    ust[by[(17, "Q_CASH")]] = ("FAILED", 0, "HTTP_503_NOT_CHARGED")
    summ, days, sig = G.funnel(us, sets, ust, A)
    assert summ["planned_sample_days"] == 1 and days[0]["planned_hours"] == 3 and days[0]["paired_complete_hours"] == 2
    s = {r["signal_day"]: r for r in sig}
    assert set(s) == {"2017-03-01", "2017-03-02"}
    assert s["2017-03-01"]["known_authors"] == 11 and s["2017-03-01"]["posts"] == 12 and s["2017-03-01"]["status"] == "MISSING_LABELS"
    assert s["2017-03-02"]["status"] == "MISSING_PAGES" and s["2017-03-02"]["parts"] == "AFTER_PREV_CLOSE"
    lab = {f"p{i}": ("bullish" if i < 6 else "bearish") for i in range(12)}         # a0 posts bullish and bearish: tie -> neutral
    summ, _, sig = G.funnel(us, sets, ust, A, labels=lab)
    r = {x["signal_day"]: x for x in sig}["2017-03-01"]
    assert (r["B"], r["S"], r["status"]) == (5, 5, "MEETS_10")
    lab["p7"] = "neutral"
    r = {x["signal_day"]: x for x in G.funnel(us, sets, ust, A, labels=lab)[2]}["2017-03-01"]
    assert (r["B"] + r["S"], r["status"]) == (9, "BELOW_10_OBSERVED")
