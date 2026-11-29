"""Language volume probe: two S1 hours per month, five languages, its own ledger and caps (USD 1). No network."""
from scripts.qqq_x_10y import probe as P


def _s1():
    units = []
    for m in ("2024-11", "2024-12", "2025-01"):
        for h in range(4):
            sid = f"{m}-05:{10 + h:02d}"
            units.append(dict(slice_id=sid, month=m, day=f"{m}-05", hour_et=10 + h, session="REGULAR", since_time=1000 + h, until_time=4600 + h,
                              unit_id=f"s1:{sid}:Q_BARE", query_id="Q_BARE"))
    return units


def test_plan_takes_two_s1_hours_per_month_in_five_languages():
    u = P.plan_ml(_s1(), first="2024-12", last="2025-01")
    assert len(u) == 2 * 2 * 5 and {x["month"] for x in u} == {"2024-12", "2025-01"}
    assert {x["lang"] for x in u} == {"zh", "ja", "ko", "ar", "es"}
    assert all(f"lang:{x['lang']}" in x["query"] and "since_time:" in x["query"] and "-filter:replies" in x["query"] for x in u)
    assert len({x["unit_id"] for x in u}) == len(u)
    assert P.plan_ml(_s1(), first="2024-12", last="2025-01") == u                   # fixed by hashes, not by the clock
    assert (P.ML_MAX_REQUESTS, P.ML_MAX_CREDITS) == (400, 100_000)


def test_full_plan_takes_every_s1_hour_in_two_languages_without_the_eggplant_word():
    u = P.plan_ml2(_s1())
    assert len(u) == 2 * 4 * 2 and {x["lang"] for x in u} == {"zh", "ja"}                  # 2 months in range x 4 hours x 2 languages
    assert all(x["unit_id"].startswith("ml2:") for x in u)
    ja = next(x["query"] for x in u if x["lang"] == "ja")
    assert "ナス100" not in ja and "ナスダック100" in ja and "lang:ja" in ja
    assert P.plan_ml(_s1(), first="2024-12", last="2025-01") == P.plan_ml(_s1(), first="2024-12", last="2025-01")   # the probe plan is unchanged
    assert (P.ML2_MAX_REQUESTS, P.ML2_MAX_CREDITS) == (2_600, 100_000)
