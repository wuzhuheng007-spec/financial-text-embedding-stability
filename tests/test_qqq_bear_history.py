"""Monthly bear-share sidecar: the reader contract on a synthetic fixture. The regression on the delivered snapshot
lives in the private folder with the snapshot itself; no real monthly figure is in the public tree."""
import json
from pathlib import Path

import pytest

from scripts.x_stance_v1.bear_history import author_votes, months, week_of, weeks
from scripts.x_stance_v1.bear_history_read import read

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "qqq_bear_history_synthetic.json"


def _write(tmp_path, payload):
    p = tmp_path / "qqq_bear_history.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


def test_window_is_driven_by_the_as_of_date():
    assert months("2026-11-29")[0] == "2024-12" and months("2026-11-29")[-1] == "2026-11" and len(months("2026-11-29")) == 24
    assert months("2027-01-03")[0] == "2025-02" and months("2027-01-03")[-1] == "2027-01"


def test_synthetic_sidecar_reads_with_its_edge_cases():
    d = read(FIXTURE)
    rows = {r["month"]: r for r in d["months"]}
    assert len(d["months"]) == 24 and d["method"] == "s1-bare-author-month-text-review-v1"
    assert rows["2025-03"]["bull"] + rows["2025-03"]["bear"] + rows["2025-03"]["neutral"] == 0     # no eligible author: kept, not dropped
    assert rows["2025-06"]["close"] is None and rows["2025-06"]["priceDate"] is None               # no eligible price: kept empty, no neighbour
    assert (rows["2026-10"]["bear"], rows["2026-11"]["bear"]) == (4, 0)


@pytest.mark.parametrize("damage", [
    lambda p: p["months"].pop(5),                                                        # a missing month
    lambda p: p["months"][-1].update(close=10.0, priceDate="2026-11-30"),                 # price after the as-of day
    lambda p: p["months"][3].update(priceDate="2025-04-01"),                              # price dated in another month
    lambda p: p["months"][-1].update(neutral=-1),                                         # negative count
    lambda p: p["months"][2].update(bull=17),                                             # more votes than the 16 drawn
    lambda p: p.update(method="something-else"),                                         # unknown method
    lambda p: p["months"][0].update(close=float("nan")),                                  # not a finite price
])
def test_damaged_sidecar_is_refused(tmp_path, damage):
    payload = json.loads(FIXTURE.read_bytes())
    damage(payload)
    assert read(_write(tmp_path, payload)) is None


def test_unreadable_or_oversized_sidecar_is_refused(tmp_path):
    p = tmp_path / "qqq_bear_history.json"
    p.write_text("{not json", encoding="utf-8")
    assert read(p) is None
    p.write_text(" " * 100_001, encoding="utf-8")
    assert read(p) is None
    assert read(tmp_path / "absent.json") is None


def test_display_closes_stay_inside_the_window():
    d = read(FIXTURE)
    assert all("2024-12" <= day[:7] and day <= d["asOf"] for day in d["displayCloses"])


def test_weeks_run_monday_to_sunday_inside_the_window():
    w = weeks("2026-11-29")
    assert (len(w), w[0], w[-1]) == (104, "2024-12-02", "2026-11-23")        # first Monday on or after 2024-12-01
    assert weeks("2026-11-30")[-1] == "2026-11-30" and week_of("2026-11-29") == "2026-11-23" and week_of("2026-11-23") == "2026-11-23"


def test_one_vote_per_author_per_period_ties_neutral():
    groups = {"2026-11-23": {"a": {"1": "bear", "2": "bear", "3": "bull"}, "b": {"4": "bull", "5": "bear"},
                             "c": {"6": "unknown"}, "d": {"7": "neutral", "8": "unknown"}}}
    assert dict(author_votes(groups)["2026-11-23"]) == {"bear": 1, "neutral": 2, "unknown": 1}


def _with_weeks():
    payload = json.loads(FIXTURE.read_bytes())
    payload["method"] = "s1-bare-author-month-final-v1"
    payload["weeks"] = [dict(week=w, hours=0 if i % 3 == 2 else 6, authors=0 if i % 3 == 2 else 9, bull=0 if i % 3 == 2 else 3,
                             bear=0 if i % 3 == 2 else 2, neutral=0 if i % 3 == 2 else 3, unknown=0 if i % 3 == 2 else 1,
                             planned_days=0 if i % 3 == 2 else 1, planned_hours=0 if i % 3 == 2 else 6, posts=0 if i % 3 == 2 else 20,
                             reason="NOT_SAMPLED" if i % 3 == 2 else None,
                             priceDate=w if i % 3 == 2 else w, close=611.0 if i % 3 == 2 else 500.0 + i)
                        for i, w in enumerate(weeks(payload["asOf"]))]
    return payload


def test_final_sidecar_with_weeks_reads(tmp_path):
    d = read(_write(tmp_path, _with_weeks()))
    assert len(d["weeks"]) == 104 and d["weeks"][2]["hours"] == 0 and d["weeks"][2]["reason"] == "NOT_SAMPLED"
    assert d["weeks"][2]["close"] == 611.0                                       # a week with no sentiment sample keeps its own price
    assert d["weeks"][0]["planned_hours"] == 6 and d["weeks"][0]["reason"] is None
    assert "weeks" not in read(FIXTURE)


@pytest.mark.parametrize("damage", [
    lambda p: p.update(method="s1-bare-author-month-text-review-v1"),                    # weeks only come with the final build
    lambda p: p["weeks"].pop(7),                                                         # a missing week
    lambda p: p["weeks"][3].update(priceDate="2024-12-30"),                              # price dated in another week
    lambda p: p["weeks"][-1].update(priceDate="2026-11-30", close=1.0),                  # price after the as-of day
    lambda p: p["weeks"][2].update(authors=3, bear=3),                                   # votes in a week with no search hour
    lambda p: p["weeks"][0].update(bull=99),                                             # more votes than authors
    lambda p: p["weeks"][0].update(reason="NOT_SAMPLED"),                                # a reason next to a share
    lambda p: p["weeks"][2].update(reason=None),                                         # no share and no reason
    lambda p: p["weeks"][2].update(reason="WHATEVER"),                                   # unknown reason
    lambda p: p["weeks"][0].update(planned_hours=0),                                     # collected hours in an unsampled week
])
def test_damaged_weeks_are_refused(tmp_path, damage):
    payload = _with_weeks()
    damage(payload)
    assert read(_write(tmp_path, payload)) is None


def test_week_reason_names_why_a_week_has_no_share():
    from collections import Counter
    from scripts.x_stance_v1.bear_history import week_reason
    assert week_reason(dict(planned_hours=0, hours=0)) == "NOT_SAMPLED"
    assert week_reason(dict(planned_hours=6, hours=0)) == "NOT_COLLECTED"
    assert week_reason(dict(planned_hours=6, hours=6), None, pending=True) == "CLASSIFICATION_PENDING"
    assert week_reason(dict(planned_hours=6, hours=6), Counter(unknown=3)) == "NO_ELIGIBLE_AUTHOR"
    assert week_reason(dict(planned_hours=6, hours=6), Counter(bear=1)) is None          # 1 / 1 is a share (100 %)


def _with_filter():
    p = _with_weeks()
    p.update(filter="noise-filter-v1", likeCap=250, longWords=40, filtered_posts=40, posts=400, repeatedHindsightOnly=3, repeatRule="as-of")
    for r in p["months"] + p["weeks"]:
        n = r["authors"]                                                                  # one extra author drops out after the filter
        r.update(filtered_posts=1, bull_posts=r["bull"], bear_posts=r["bear"], bull_likes=10 * r["bull"], bear_likes=7 * r["bear"],
                 long_bull=0, long_bear=min(1, r["bear"]), long_neutral=0,
                 raw_bull=r["bull"], raw_bear=r["bear"], raw_neutral=r["neutral"], raw_unknown=n + 1 - r["bull"] - r["bear"] - r["neutral"], raw_authors=n + 1,
                 authors_dropped=1, bear_dropped=0, bear_to_neutral=0, bear_to_bull=0, bear_to_excluded=0, to_bear=0)
    return p


def test_final_sidecar_with_filter_and_likes_reads(tmp_path):
    d = read(_write(tmp_path, _with_filter()))
    assert d["filter"] == "noise-filter-v1" and d["likeCap"] == 250
    assert d["weeks"][0]["bear_likes"] == 7 * d["weeks"][0]["bear"] and "long_bear" in d["months"][0]


@pytest.mark.parametrize("damage", [
    lambda p: p.update(method="s1-bare-author-month-text-review-v1", weeks=None) or p.pop("weeks"),   # extras only from the final build
    lambda p: p["months"][0].pop("bull_likes"),                                          # all extras or none
    lambda p: p["months"][1].update(long_bull=p["months"][1]["authors"] + 1),              # long votes beyond the authors
    lambda p: p["weeks"][0].update(bear_posts=0, bear_likes=5),                          # likes without posts
    lambda p: p.update(filter="something-else"),                                         # unknown filter version
    lambda p: p.update(filtered_posts=401),                                              # more filtered than posts
    lambda p: p["months"][2].update(raw_authors=p["months"][2]["raw_authors"] + 1),       # before / after not the same authors
    lambda p: p["weeks"][0].update(bear_dropped=p["weeks"][0]["authors_dropped"] + 1),    # more bearish dropped than dropped
])
def test_damaged_filter_fields_are_refused(tmp_path, damage):
    p = _with_filter()
    damage(p)
    assert read(_write(tmp_path, p)) is None


def _stage():
    """A made-up staged file: every third week unsampled, one week with plan pages missing, the rest partly classified,
    except two complete weeks; no real figure."""
    from scripts.x_stance_v1.bear_history import STAGE_METHOD
    rows = []
    for i, w in enumerate(weeks("2026-11-29")):
        off = i % 3 == 2
        r = dict(week=w, hours=0 if off else 6, authors=0 if off else 12, bull=0 if off else 5, bear=0 if off else 2, neutral=0 if off else 3,
                 unknown=0 if off else 2, planned_days=0 if off else 1, planned_hours=0 if off else 6, incomplete_hours=0, posts=0 if off else 40,
                 posts_to_classify=0 if off else 38, posts_classified=0 if off else 30, classification_failed=0 if off else 3, filtered_posts=0 if off else 4,
                 status=None if off else "PARTIAL", reason="NOT_SAMPLED" if off else None, priceDate=None if off else w, close=None if off else 500.0 + i)
        rows.append(r)
    rows[0].update(posts_classified=38, status="FULL")
    rows[1].update(posts_classified=38, status="FULL")
    rows[4].update(hours=5, incomplete_hours=1, status=None, reason="PLAN_INCOMPLETE")
    return dict(asOf="2026-11-29", method=STAGE_METHOD, weeks=rows,
                stage=dict(kind="STAGE", status="PARTIAL_NOT_FINAL", version="stage-20261201T000000Z", snapshotAt="2026-12-01T00:00:00Z",
                           chunksImported=7, chunksTotal=9, labelsSha256="0" * 64, identity="1" * 64, filter="noise-filter-v1"))


def _write_stage(tmp_path, payload):
    p = tmp_path / "qqq_bear_history_stage.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


def test_stage_file_reads(tmp_path):
    from scripts.x_stance_v1.bear_history_read import read_stage
    d = read_stage(_write_stage(tmp_path, _stage()))
    assert len(d["weeks"]) == 104 and d["stage"]["chunksImported"] == 7
    assert [r["status"] for r in d["weeks"][:3]] == ["FULL", "FULL", None] and d["weeks"][4]["reason"] == "PLAN_INCOMPLETE"
    assert d["weeks"][3]["posts_classified"] == 30 and d["weeks"][3]["classification_failed"] == 3


@pytest.mark.parametrize("damage", [
    lambda p: p.update(method="s1-bare-author-month-final-v1"),                          # not a staged file
    lambda p: p["stage"].update(status="FINAL"),                                         # a staged file can never say FINAL
    lambda p: p["stage"].update(chunksImported=9),                                       # all chunks in: that is the final table's job
    lambda p: p["weeks"].pop(7),                                                         # a missing week key
    lambda p: p["weeks"][0].update(posts_classified=37),                                 # FULL with posts still to classify
    lambda p: p["weeks"][3].update(posts_classified=38),                                 # PARTIAL with every post classified
    lambda p: p["weeks"][3].update(posts_classified=39),                                 # more classified than to classify
    lambda p: p["weeks"][3].update(reason="NOT_SAMPLED"),                                # a reason next to a status
    lambda p: p["weeks"][2].update(reason=None),                                         # neither status nor reason
    lambda p: p["weeks"][4].update(status="PARTIAL", reason=None),                       # a point with plan pages missing
    lambda p: p["weeks"][3].update(bull=0, bear=0, neutral=0),                           # a point with no eligible author
    lambda p: p["weeks"][3].update(classification_failed=31),                            # more failures than classified posts
    lambda p: p["weeks"][3].update(hours=5),                                             # hours do not add up to the plan
    lambda p: p["weeks"][3].update(priceDate="2024-11-01"),                              # price from another week
])
def test_damaged_stage_file_is_refused(tmp_path, damage):
    from scripts.x_stance_v1.bear_history_read import read_stage
    payload = _stage()
    damage(payload)
    assert read_stage(_write_stage(tmp_path, payload)) is None


def test_final_weeks_win_over_staged_weeks_and_months_never_come_from_the_stage(tmp_path):
    from scripts.x_stance_v1.bear_history_read import read_stage, with_weeks
    stage = read_stage(_write_stage(tmp_path, _stage()))
    sampled = read(FIXTURE)
    assert with_weeks(None, stage) is None                                               # no monthly table: no panel at all
    if sampled["asOf"] == "2026-11-29":
        joined = with_weeks(sampled, stage)
        assert joined["weeksSource"] == "STAGE" and joined["months"] == sampled["months"] and len(joined["weeks"]) == 104
    other = dict(sampled, asOf="2026-10-31")
    assert "weeks" not in with_weeks(other, stage)                                       # a staged file of another as-of day is ignored
    final = read(_write(tmp_path, _with_weeks()))
    joined = with_weeks(final, stage)
    assert joined["weeksSource"] == "FINAL" and joined["weeks"] == final["weeks"] and "weeksStage" not in joined


def test_stage_status_follows_the_page_rules():
    from scripts.x_stance_v1.bear_history import stage_status
    base = dict(planned_hours=6, hours=6, incomplete_hours=0, posts_to_classify=10, posts_classified=10, bull=1, bear=0, neutral=0)
    assert stage_status(base) == ("FULL", None)                                         # 0 bearish of 1 eligible is 0 %, a point
    assert stage_status(dict(base, posts_classified=4)) == ("PARTIAL", None)
    assert stage_status(dict(base, planned_hours=0, hours=0)) == (None, "NOT_SAMPLED")
    assert stage_status(dict(base, hours=0, incomplete_hours=6)) == (None, "NOT_COLLECTED")
    assert stage_status(dict(base, hours=5, incomplete_hours=1)) == (None, "PLAN_INCOMPLETE")
    assert stage_status(dict(base, posts_classified=0, bull=0)) == (None, "CLASSIFICATION_PENDING")
    assert stage_status(dict(base, bull=0)) == (None, "NO_ELIGIBLE_AUTHOR")
