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


def _ten_bulls_then_a_tie(tier, eleventh_engaged=True):
    """10 authors, one bullish post each; an 11th post by a0 is bearish. Returns the 2017-03-01 row before and after it is labelled."""
    us = _units("2017-03-01", [10])
    ub, uc = (u["unit_id"] for u in us)
    main = {f"p{i}": _tw(f"p{i}", f"a{i}", 50, 0) for i in range(10)}
    main["p10"] = _tw("p10", "a0", 50 if eleventh_engaged else 0, 0)
    sets = {ub: {"MAIN": main}, uc: {"MAIN": {}}}
    if tier == "ENGAGED":
        sets = G.tier_sets(sets)
    ust = {ub: ("COMPLETE", 1, None), uc: ("COMPLETE", 1, None)}
    lab = {f"p{i}": "bullish" for i in range(10)}
    before = G.funnel(us, sets, ust, A, labels=lab)[2][0]
    lab["p10"] = "bearish"
    after = G.funnel(us, sets, ust, A, labels=lab)[2][0]
    return before, after


def test_provisional_ten_falls_to_nine_when_an_eleventh_post_ties_an_author_in_both_tiers():
    for tier in ("MAIN", "ENGAGED"):
        b, a = _ten_bulls_then_a_tie(tier)
        assert (b["pages_complete"], b["labels_complete"], b["posts_labelled"], b["posts"]) == (True, False, 10, 11), tier
        assert (b["prov_B"], b["prov_S"], b["prov_N"], b["B"], b["status"]) == (10, 0, 0, None, "PROVISIONAL_10"), tier
        assert a["labels_complete"] and (a["prov_B"], a["prov_S"], a["prov_N"]) == (9, 0, 1), tier
        assert (a["B"], a["S"], a["N"], a["status"]) == (9, 0, 1, "BELOW_10_OBSERVED"), tier
    # the same author can vote differently in the two tiers: if the 11th post is below both thresholds, ENGAGED never sees it
    b, a = _ten_bulls_then_a_tie("ENGAGED", eleventh_engaged=False)
    assert (b["status"], a["status"], a["B"], a["N"]) == ("MEETS_10", "MEETS_10", 10, 0)
    b, a = _ten_bulls_then_a_tie("MAIN", eleventh_engaged=False)
    assert (a["status"], a["B"], a["N"]) == ("BELOW_10_OBSERVED", 9, 1)


def test_provisional_while_pages_are_incomplete_and_never_final():
    us = _units("2017-03-01", [10])
    ub, uc = (u["unit_id"] for u in us)
    main = {f"p{i}": _tw(f"p{i}", f"a{i}", 50, 0) for i in range(10)}
    sets = {ub: {"MAIN": main}, uc: None}
    ust = {ub: ("COMPLETE", 1, None), uc: ("NOT_RUN", 0, None)}
    r = G.funnel(us, sets, ust, A, labels={f"p{i}": "bullish" for i in range(10)})[2][0]
    assert (r["pages_complete"], r["labels_complete"], r["prov_B"], r["B"], r["status"]) == (False, True, 10, None, "PROVISIONAL_10")


def _tw(i, a, likes=None, fol=None):
    au = {"id": a}
    if fol is not None:
        au["followers"] = fol
    t = {"id": i, "author": au}
    if likes is not None:
        t["likeCount"] = likes
    return t


def test_engaged_tier_is_likes_10_or_followers_5000_with_missing_counts_as_zero():
    e = G.engagement
    assert e(_tw("a", "x", 10, 0))["engaged"] and e(_tw("a", "x", 0, 5000))["engaged"] and e(_tw("a", "x", 10, 5000))["engaged"]
    assert not e(_tw("a", "x", 9, 4999))["engaged"]
    m = e(_tw("a", "x")); assert (m["likes"], m["followers"], m["engaged"]) == (None, None, False)
    assert e(_tw("a", "x", "12", None))["engaged"] and not e({"id": "a", "author": None, "likeCount": 3})["engaged"]


def test_engaged_tier_filters_posts_only_and_keeps_unit_status_and_the_main_sample():
    us = _units("2018-05-01", [10])
    ub, uc = (u["unit_id"] for u in us)
    main = {"p1": _tw("p1", "a1", 10, 5000), "p2": _tw("p2", "a2", 0, 6000), "p3": _tw("p3", "a3", 3, 100), "p4": _tw("p4", "a4")}
    sets = {ub: {"MAIN": dict(main)}, uc: {"MAIN": {"p1": main["p1"], "p3": main["p3"]}}}
    ust = {ub: ("COMPLETE", 1, None), uc: ("COMPLETE", 1, None)}
    ts = G.tier_sets(sets)
    assert set(ts[ub]["MAIN"]) == {"p1", "p2"} and set(ts[uc]["MAIN"]) == {"p1"} and set(sets[ub]["MAIN"]) == set(main)
    s0, _, g0 = G.funnel(us, sets, ust, A, first="2018-01", last="2018-12")
    s1, _, g1 = G.funnel(us, ts, ust, A, first="2018-01", last="2018-12")
    assert (s0["dedup_main_posts"], s1["dedup_main_posts"]) == (4, 2) and s1["paired_complete_hours"] == s0["paired_complete_hours"] == 1
    assert g1[0]["status"] == "BELOW_10_OBSERVED" and g1[0]["known_authors"] == 2
    r = G.tier_by_year(us, sets, ust)[0]
    assert (r["main_posts"], r["engaged_posts"], r["by_likes_10"], r["by_followers_5000"], r["by_both"]) == (4, 2, 1, 2, 1)
    assert (r["followers_field_missing"], r["likes_field_missing"], r["engaged_known_authors"]) == (1, 1, 2)
