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


def test_filled_week_reads_and_needs_the_fill_meta(tmp_path):
    from scripts.x_stance_v1.bear_history_read import read_stage
    payload = _stage()
    payload["stage"]["fill"] = dict(protocol="qqq-x-week-fill-v1", planSha256="2" * 64, ledgerSha256="3" * 64, labelsSha256=None)
    payload["weeks"][2].update(hours=6, planned_days=1, planned_hours=6, fill_days=1, fill_hours=6, posts=20, posts_to_classify=19,
                               reason="CLASSIFICATION_PENDING")
    d = read_stage(_write_stage(tmp_path, payload))
    assert d["stage"]["fill"] is True and d["weeks"][2]["fill_hours"] == 6 and d["weeks"][3]["fill_hours"] == 0
    payload["weeks"][2]["fill_hours"] = 7                                                 # more fill hours than planned hours
    assert read_stage(_write_stage(tmp_path, payload)) is None
    payload["weeks"][2]["fill_hours"] = 6
    del payload["stage"]["fill"]                                                          # a filled week with no fill collection named
    assert read_stage(_write_stage(tmp_path, payload)) is None


def _fake_research(tmp_path, monkeypatch):
    """A made-up research package: pages are {unit_id: [(post_id, author, text)]}; no real post."""
    import sys
    import types
    pages = {}
    ps = types.ModuleType("scripts.qqq_x_10y.probe_summary")
    ps.read_pages = lambda snap, uid: pages.get(uid, [])
    ps.unit_sets = lambda rows, a, b: {"MAIN": {pid: dict(author=au, text=tx) for pid, au, tx in rows}}
    ps.author_id = lambda post: post["author"]
    pkg = types.ModuleType("scripts.qqq_x_10y"); pkg.probe_summary = ps
    monkeypatch.setitem(sys.modules, "scripts.qqq_x_10y", pkg)
    monkeypatch.setitem(sys.modules, "scripts.qqq_x_10y.probe_summary", ps)
    from scripts.x_stance_v1 import provider
    monkeypatch.setattr(provider, "normalize_twitterapi_io", lambda post, **_: dict(author_text=post["text"], text_hash="h-" + post["text"]))
    return pages


def _ledger(path, states):
    import sqlite3
    path.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path / "probe_ledger.sqlite3") as db:
        db.execute("CREATE TABLE probe_units (unit_id TEXT, status TEXT)")
        db.executemany("INSERT INTO probe_units VALUES (?,?)", states.items())


def test_stage_builder_adds_fill_weeks_and_refilled_hours(tmp_path, monkeypatch):
    import argparse
    import hashlib
    from scripts.x_stance_v1.bear_history import stage
    pages = _fake_research(tmp_path, monkeypatch)
    u = lambda uid, day, hh, **k: dict(unit_id=uid, slice_id=f"{day}:{hh}", month=day[:7], day=day, query_id="Q_BARE", since_time=0, until_time=1, **k)
    s1 = [u("s1:2026-11-18:10:Q_BARE", "2026-11-18", 10), u("s1:2026-11-18:15:Q_BARE", "2026-11-18", 15),
          u("s1:2026-11-04:15:Q_BARE", "2026-11-04", 15)]
    fill = [u("wf:2026-11-11:10:Q_BARE", "2026-11-11", 10)] + \
        [dict(u(f"wf:2026-11-18:15:p{q}:Q_BARE", "2026-11-18", 15), slice_id=f"2026-11-18:15:p{q}", refills="s1:2026-11-18:15:Q_BARE") for q in range(4)] + \
        [dict(u(f"wf:2026-11-04:15:p{q}:Q_BARE", "2026-11-04", 15), slice_id=f"2026-11-04:15:p{q}", refills="s1:2026-11-04:15:Q_BARE") for q in range(4)]
    pages["s1:2026-11-18:10:Q_BARE"] = [("p1", "a1", "qqq bears win the day"), ("p2", "a2", "qqq bulls run hard")]
    pages["s1:2026-11-18:15:Q_BARE"] = [("p9", "a9", "a truncated page must not be read")]
    pages["wf:2026-11-18:15:p0:Q_BARE"] = [("p3", "a3", "qqq looks soft into close")]
    pages["wf:2026-11-11:10:Q_BARE"] = [("p4", "a4", "qqq gap up at the open"), ("p5", "a5", "qqq flat and boring")]
    (tmp_path / "plan.json").write_text(json.dumps(s1)); (tmp_path / "fill.json").write_text(json.dumps(fill))
    _ledger(tmp_path / "s1", {"s1:2026-11-18:10:Q_BARE": "COMPLETE", "s1:2026-11-18:15:Q_BARE": "TRUNCATED", "s1:2026-11-04:15:Q_BARE": "TRUNCATED"})
    _ledger(tmp_path / "wf", {x["unit_id"]: "COMPLETE" for x in fill if "11-04" not in x["day"]} |
            {x["unit_id"]: ("FAILED" if x["slice_id"].endswith("p2") else "COMPLETE") for x in fill if "11-04" in x["day"]})
    ident = "1" * 64
    lab = lambda pid, text, c: json.dumps(dict(post_id=pid, inference_identity=ident, text_hash="h-" + text, label_class=c))
    labels = tmp_path / "s1" / "labels.jsonl"
    labels.write_text(lab("p1", "qqq bears win the day", "bearish") + "\n" + lab("p2", "qqq bulls run hard", "bullish") + "\n")
    (tmp_path / "s1" / "progress_receipt.json").write_text(json.dumps(dict(status="PARTIAL_NOT_FINAL",
                                                           labels_sha256=hashlib.sha256(labels.read_bytes()).hexdigest())))
    fl = tmp_path / "wf" / "labels.jsonl"; fl.write_text(lab("p4", "qqq gap up at the open", "bullish") + "\n")
    args = argparse.Namespace(research=tmp_path, plan=tmp_path / "plan.json", snapshot=tmp_path / "s1", labels=labels, identity=ident,
                              as_of="2026-11-29", fill_plan=tmp_path / "fill.json", fill_snapshot=tmp_path / "wf", fill_labels=fl)
    rows = {r["week"]: r for r in stage(args)[0]}
    w18, w11, w04 = rows["2026-11-16"], rows["2026-11-09"], rows["2026-11-02"]
    assert (w18["planned_hours"], w18["hours"], w18["incomplete_hours"], w18["fill_hours"]) == (2, 2, 0, 0)   # the refilled hour is done
    assert (w18["posts"], w18["posts_classified"], w18["bear"], w18["bull"]) == (3, 2, 1, 1)                   # parts read, truncated page not
    assert (w11["fill_days"], w11["fill_hours"], w11["planned_hours"], w11["posts"], w11["bull"]) == (1, 1, 1, 2, 1)
    assert w11["status"] == "PARTIAL"
    assert (w04["incomplete_hours"], w04["reason"], w04["posts"]) == (1, "NOT_COLLECTED", 0)                   # one part failed: the hour stays missing
    args.fill_labels = None
    assert {r["week"]: r for r in stage(args)[0]}["2026-11-09"]["reason"] == "CLASSIFICATION_PENDING"


def test_fill_posts_never_change_the_noise_filter_of_s1_weeks(tmp_path, monkeypatch):
    """Copies of an S1 post's template in the fill (other days, other accounts) must not flag the S1 post."""
    import argparse
    import hashlib
    from scripts.x_stance_v1.bear_history import stage
    pages = _fake_research(tmp_path, monkeypatch)
    u = lambda uid, day, hh: dict(unit_id=uid, slice_id=f"{day}:{hh}", month=day[:7], day=day, query_id="Q_BARE", since_time=0, until_time=1)
    text = "qqq calls are printing money today folks"
    s1 = [u("s1:2026-11-18:10:Q_BARE", "2026-11-18", 10)]
    fill = [u(f"wf:2026-11-{d:02d}:10:Q_BARE", f"2026-11-{d:02d}", 10) for d in (10, 11, 12)]
    pages["s1:2026-11-18:10:Q_BARE"] = [("p0", "a0", text)]
    for i, x in enumerate(fill):
        pages[x["unit_id"]] = [(f"f{i}", f"b{i}", text)]
    (tmp_path / "plan.json").write_text(json.dumps(s1)); (tmp_path / "fill.json").write_text(json.dumps(fill))
    _ledger(tmp_path / "s1", {"s1:2026-11-18:10:Q_BARE": "COMPLETE"})
    _ledger(tmp_path / "wf", {x["unit_id"]: "COMPLETE" for x in fill})
    ident = "1" * 64
    labels = tmp_path / "s1" / "labels.jsonl"
    labels.write_text(json.dumps(dict(post_id="p0", inference_identity=ident, text_hash="h-" + text, label_class="bearish")) + "\n")
    (tmp_path / "s1" / "progress_receipt.json").write_text(json.dumps(dict(status="PARTIAL_NOT_FINAL",
                                                           labels_sha256=hashlib.sha256(labels.read_bytes()).hexdigest())))
    base = dict(research=tmp_path, plan=tmp_path / "plan.json", snapshot=tmp_path / "s1", labels=labels, identity=ident, as_of="2026-11-29")
    alone = {r["week"]: r for r in stage(argparse.Namespace(**base, fill_plan=None, fill_snapshot=None, fill_labels=None))[0]}
    both = {r["week"]: r for r in stage(argparse.Namespace(**base, fill_plan=tmp_path / "fill.json", fill_snapshot=tmp_path / "wf", fill_labels=None))[0]}
    assert alone["2026-11-16"] == {**both["2026-11-16"]} and both["2026-11-16"]["bear"] == 1 and both["2026-11-16"]["filtered_posts"] == 0
    assert both["2026-11-09"]["fill_hours"] == 3


def _real_sized():
    """The 104-week final table with real-sized counts and likes: compact it is well under the bound, but indented and
    written in Windows text mode (CRLF) it goes over it, which is what refused the 2026-11-29 final table."""
    p = _with_filter()
    for r in p["months"] + p["weeks"]:
        r.update(bull_likes=123456 * r["bull"], bear_likes=98765 * r["bear"], filtered_posts=12)
    return p


def test_indented_crlf_table_goes_over_the_bound_and_is_refused(tmp_path):
    from scripts.x_stance_v1.bear_history import MAX_SIDECAR_BYTES
    p = _real_sized()
    old = json.dumps(p, indent=2).replace("\n", "\r\n").encode()                    # the old writer's bytes on Windows
    assert len(old) > MAX_SIDECAR_BYTES
    f = tmp_path / "qqq_bear_history.json"
    f.write_bytes(old)
    assert read(f) is None                                                           # the reader keeps its bound


def test_publish_writes_compact_lf_bytes_the_reader_accepts(tmp_path):
    from scripts.x_stance_v1.bear_history import MAX_SIDECAR_BYTES, publish_json
    p = _real_sized()
    f = tmp_path / "qqq_bear_history.json"
    n = publish_json(p, f)
    data = f.read_bytes()
    assert n == len(data) <= MAX_SIDECAR_BYTES and b"\r" not in data and b"\n" not in data
    d = read(f)
    assert d is not None and len(d["weeks"]) == 104
    assert [w["bear"] for w in d["weeks"]] == [w["bear"] for w in p["weeks"]]
    assert json.loads(data) == p                                                     # same content, only the layout changed


def test_publish_refuses_an_oversized_table_and_keeps_the_old_file(tmp_path):
    from scripts.x_stance_v1.bear_history import SidecarTooLarge, publish_json
    f = tmp_path / "qqq_bear_history.json"
    f.write_bytes(b"old")
    big = _real_sized()
    big["displayCloses"] = {f"2026-{m:02d}-{d:02d}x{i}": 600.0 + i for i in range(40) for m in range(1, 13) for d in range(1, 29)}
    with pytest.raises(SidecarTooLarge):
        publish_json(big, f)
    assert f.read_bytes() == b"old" and [x.name for x in tmp_path.iterdir()] == ["qqq_bear_history.json"]
