"""Week-fill plan: one trading day for every week of the window that S1 left unsampled, S1's hour rule, the main query only,
and a page-limited S1 hour searched again in four 15-minute parts. Synthetic S1 units only."""
from datetime import date, timedelta

from scripts.qqq_x_10y.probe import WF_PROTOCOL, plan_s1, plan_wf


def _weeks(units):
    return {date.fromisoformat(u["day"]) - timedelta(days=date.fromisoformat(u["day"]).weekday()) for u in units}


def test_every_unsampled_week_gets_one_day_of_six_hours_and_sampled_weeks_none():
    s1 = plan_s1(first="2024-12", last="2026-11", data_end=date(2026, 11, 29))
    wf = plan_wf(s1, {})
    s1_weeks = _weeks([u for u in s1 if u["query_id"] == "Q_BARE"])
    assert not _weeks(wf) & s1_weeks
    days = {}
    for u in wf:
        days.setdefault(u["day"], []).append(u)
        assert u["query_id"] == "Q_BARE" and u["until_time"] - u["since_time"] == 3600 and "refills" not in u
    assert len(days) == len(_weeks(wf)) and all(len(v) == 6 for v in days.values())
    assert all(sorted(x["session"] for x in v) == ["OFF", "OFF", "REGULAR", "REGULAR", "REGULAR", "REGULAR"] for v in days.values())
    first = date(2024, 12, 2)
    allw = {first + timedelta(days=7 * i) for i in range(104)}
    assert _weeks(wf) | (s1_weeks & allw) == allw                      # every week of the window has a sampled day now
    assert plan_wf(s1, {}) == wf and WF_PROTOCOL in "qqq-x-week-fill-v1"  # deterministic


def test_a_page_limited_hour_is_searched_again_in_four_quarter_hours():
    s1 = plan_s1(first="2024-12", last="2026-11", data_end=date(2026, 11, 29))
    cut = next(u for u in s1 if u["query_id"] == "Q_BARE" and u["month"] == "2025-03")
    parts = [u for u in plan_wf(s1, {cut["unit_id"]: "TRUNCATED"}) if u.get("refills") == cut["unit_id"]]
    assert [(u["since_time"], u["until_time"]) for u in sorted(parts, key=lambda u: u["since_time"])] == \
        [(cut["since_time"] + 900 * q, cut["since_time"] + 900 * (q + 1)) for q in range(4)]
