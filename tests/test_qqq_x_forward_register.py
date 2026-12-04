"""qqq-x-forward-register-v1: only unobserved dates, on the NYSE calendar, with the weekly_oos timing."""
from datetime import date

from scripts.qqq_x_10y import calendar_us as K
from scripts.qqq_x_10y import forward_register as F


def test_register_holds_only_dates_after_what_was_read():
    r = F.register(weeks=13, days=60)
    assert r["weekly"][0]["week"] > r["labels_as_of"] and all(w["entry"] > r["last_price_day_read"] for w in r["weekly"])
    assert all(d["signal_day"] > r["last_price_day_read"] for d in r["daily"])
    assert r["adjacent_pairs"] == 12 and not r["weekly"][0]["pair_with_previous"]


def test_weekly_timing_matches_weekly_oos():
    r = F.register(weeks=13, days=10)
    for w in r["weekly"]:
        entry, exit_ = date.fromisoformat(w["entry"]), date.fromisoformat(w["exit"])
        assert K.is_trading_day(entry) and K.is_trading_day(exit_)
        assert entry > date.fromisoformat(w["posts_to"]) and not any(K.is_trading_day(d) for d in K.trading_days(date.fromisoformat(w["posts_to"]), entry)[:-1] if d > date.fromisoformat(w["posts_to"]))
        assert len(K.trading_days(entry, exit_)) == 10
    assert "2027-01-18" in r["holidays_in_window"]                       # MLK Day: the 2027-01-11 week enters on Tuesday
    assert next(w for w in r["weekly"] if w["week"] == "2027-01-11")["entry"] == "2027-01-19"
