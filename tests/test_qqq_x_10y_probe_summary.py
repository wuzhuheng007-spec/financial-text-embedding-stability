import gzip
import json
from datetime import datetime, timezone

from scripts.qqq_x_10y import probe_summary as S

S0 = int(datetime(2020, 3, 2, 16, 0, tzinfo=timezone.utc).timestamp())
E0 = S0 + 3600


def tw(i, minute=10, text="$QQQ looks weak", lang="en", author="a1", reply=False):
    t = datetime.fromtimestamp(S0 + minute * 60, timezone.utc).strftime("%a %b %d %H:%M:%S +0000 %Y")
    d = {"id": i, "createdAt": t, "text": text, "lang": lang, "isReply": reply}
    if author is not None:
        d["author"] = {"id": author}
    return d


def test_three_id_levels_differ():
    s = S.unit_sets([tw("1"), tw("2", minute=70), tw("3", text="$TQQQ only"), tw("4", reply=True), {"text": "no id"}], S0, E0)
    assert set(s["ALL"]) == {"1", "2", "3", "4"} and set(s["HOUR"]) == {"1", "3", "4"} and set(s["MAIN"]) == {"1"}
    assert s["_no_id"] == 1


def test_intersection_union_and_exclusive_counts_per_level():
    c = S.unit_sets([tw("1"), tw("2"), tw("9", minute=70)], S0, E0)
    b = S.unit_sets([tw("2"), tw("3", text="QQQ calls"), tw("9", minute=70)], S0, E0)
    r_all = S.compare(c["ALL"], b["ALL"], "COMPLETE", "COMPLETE")
    r_main = S.compare(c["MAIN"], b["MAIN"], "COMPLETE", "COMPLETE")
    assert (r_all["cash_only"], r_all["bare_only"], r_all["both"], r_all["union"]) == (1, 1, 2, 4)
    assert (r_main["cash_only"], r_main["bare_only"], r_main["both"], r_main["union"]) == (1, 1, 1, 3)
    assert abs(r_main["bare_new_share"] - 1 / 3) < 1e-12 and r_main["pairing"] == "PAIRED_COMPLETE"


def test_pairing_rules_truncated_is_lower_bound_half_missing_is_na_and_zero_union_is_na():
    c = S.unit_sets([tw("1")], S0, E0)["MAIN"]
    assert S.compare(c, c, "COMPLETE", "TRUNCATED")["pairing"] == "PAIRED_LOWER_BOUND"
    r = S.compare(c, None, "COMPLETE", "FAILED")
    assert r["pairing"] == "HALF_MISSING" and r["union"] is None and r["bare_new_share"] is None
    assert S.compare({}, {}, "COMPLETE", "COMPLETE")["bare_new_share"] is None
    assert S.na(None) == "NA"


def test_authors_count_only_non_empty_ids():
    s = S.unit_sets([tw("1", author="x"), tw("2", author="x"), tw("3", author=None), tw("4", author="")], S0, E0)
    r = S.compare(s["MAIN"], {}, "COMPLETE", "COMPLETE")
    assert (r["union_authors"], r["union_missing_author"]) == (1, 2)


def _s1_units(days, hours):
    us = []
    for d, day in enumerate(days):
        for h in hours:
            s = S0 + d * 86400 + h * 3600
            for q in ("Q_BARE", "Q_CASH"):
                us.append({"unit_id": f"s1:{day}:{h:02d}:{q}", "slice_id": f"{day}:{h:02d}", "month": day[:7], "day": day,
                           "hour_et": h, "session": "REGULAR", "query_id": q, "since_time": s, "until_time": s + 3600})
    return us


def _post(i, s, author="a1", text="$QQQ looks weak"):
    t = datetime.fromtimestamp(s + 600, timezone.utc).strftime("%a %b %d %H:%M:%S +0000 %Y")
    return {"id": i, "createdAt": t, "text": text, "lang": "en", "isReply": False, **({"author": {"id": author}} if author is not None else {})}


def _write(tmp_path, unit_id, tweets):
    (tmp_path / "pages").mkdir(exist_ok=True)
    with gzip.open(tmp_path / "pages" / f"{unit_id.replace(':', '_')}_01.json.gz", "wt", encoding="utf-8") as f:
        json.dump({"tweets": tweets, "has_next_page": False, "next_cursor": None}, f)


def test_s1_month_pools_every_slice_4_days_x_6_hours(tmp_path):
    days = ["2020-03-02", "2020-03-03", "2020-03-04", "2020-03-05"]
    us = _s1_units(days, range(10, 16))
    ust = {}
    for u in us:                                   # one distinct post per hour, returned by both queries
        _write(tmp_path, u["unit_id"], [_post(f"p-{u['slice_id']}", u["since_time"], author=f"a-{u['slice_id']}")])
        ust[u["unit_id"]] = ("COMPLETE", 1, "END_OF_RESULTS")
    sets = S.load_sets(us, tmp_path, ust)
    m = S.aggregate(us, sets, ust, "month")["2020-03"]
    assert (m["main_union"], m["main_both"], m["main_bare_only"], m["main_cash_only"]) == (24, 24, 0, 0)
    assert m["planned_slices"] == 24 and m["paired_complete"] == 24 and m["pairing"] == "PAIRED_COMPLETE" and m["main_union_authors"] == 24
    d = S.aggregate(us, sets, ust, "day")
    assert len(d) == 4 and all(r["main_union"] == 6 for r in d.values())
    rows, _, _ = S.summarise(us, tmp_path, ust, sets)
    assert len(rows) == 24 and all(r["pairing"] == "PAIRED_COMPLETE" and r["main_union"] == 1 for r in rows)


def test_s1_duplicates_half_missing_truncated_missing_author_and_zero_results(tmp_path):
    us = _s1_units(["2020-03-02"], range(10, 15))
    by = {(u["hour_et"], u["query_id"]): u for u in us}
    s = lambda h: by[(h, "Q_BARE")]["since_time"]
    ust = {}
    # h10: the same post from both queries plus one bare-only post that holds only the bare word
    _write(tmp_path, by[(10, "Q_BARE")]["unit_id"], [_post("x", s(10)), _post("y", s(10), author="b", text="QQQ calls")])
    _write(tmp_path, by[(10, "Q_CASH")]["unit_id"], [_post("x", s(10))])
    # h11: bare complete, cash failed (half missing)
    _write(tmp_path, by[(11, "Q_BARE")]["unit_id"], [_post("z", s(11), author="c")])
    # h12: cash truncated (lower bound only)
    _write(tmp_path, by[(12, "Q_BARE")]["unit_id"], [_post("w", s(12), author="d")])
    _write(tmp_path, by[(12, "Q_CASH")]["unit_id"], [_post("v", s(12), author="e")])
    # h13: posts without an author id;  h14: both queries return nothing
    _write(tmp_path, by[(13, "Q_BARE")]["unit_id"], [_post("n1", s(13), author=None), _post("n2", s(13), author="")])
    _write(tmp_path, by[(13, "Q_CASH")]["unit_id"], [])
    _write(tmp_path, by[(14, "Q_BARE")]["unit_id"], []); _write(tmp_path, by[(14, "Q_CASH")]["unit_id"], [])
    for u in us:
        ust[u["unit_id"]] = ("COMPLETE", 1, None)
    ust[by[(11, "Q_CASH")]["unit_id"]] = ("FAILED", 1, "HTTP_503_NOT_CHARGED")
    ust[by[(12, "Q_CASH")]["unit_id"]] = ("TRUNCATED", 10, "PAGE_LIMIT_10")
    sets = S.load_sets(us, tmp_path, ust)
    m = S.aggregate(us, sets, ust, "month")["2020-03"]
    assert (m["paired_complete"], m["paired_lower_bound"], m["half_missing"], m["pairing"]) == (3, 1, 1, "PARTIAL")
    assert (m["main_both"], m["main_bare_only"], m["main_cash_only"], m["main_union"]) == (1, 3, 0, 4)   # x; y n1 n2
    assert m["main_bare_only_bare_word_only"] == 1 and m["main_bare_only_text_has_cashtag"] == 2
    assert (m["main_union_authors"], m["main_union_missing_author"]) == (2, 2)                           # a1, b; n1 n2
    assert m["main_union_incl_lower_bound"] == 6                                                           # + w, v
    assert m["bare_solo_main"] == 6 and m["cash_solo_main"] == 1 and m["cash_failed_or_uncertain"] == 1 and m["cash_truncated"] == 1
    assert m["bare_zero_main"] == 1 and m["cash_zero_main"] == 2
    none = S.aggregate(us[:2], sets, {us[0]["unit_id"]: ("NOT_RUN", 0, None)}, "month")["2020-03"]
    assert none["pairing"] == "NONE_PAIRED" and none["main_union"] is None and none["main_bare_only_share"] is None


def test_two_units_of_one_query_in_a_pair_is_refused():
    u = _s1_units(["2020-03-02"], [10])
    import pytest
    with pytest.raises(ValueError):
        S.pairs_of(u + [dict(u[0])], {})


def test_summary_reads_only_existing_gzip_pages(tmp_path):
    (tmp_path / "pages").mkdir()
    units = [{"unit_id": "2020-03:Q_CASH", "month": "2020-03", "day": "2020-03-02", "query_id": "Q_CASH", "since_time": S0, "until_time": E0},
             {"unit_id": "2020-03:Q_BARE", "month": "2020-03", "day": "2020-03-02", "query_id": "Q_BARE", "since_time": S0, "until_time": E0},
             {"unit_id": "2020-04:Q_CASH", "month": "2020-04", "day": "2020-04-01", "query_id": "Q_CASH", "since_time": S0, "until_time": E0},
             {"unit_id": "2020-04:Q_BARE", "month": "2020-04", "day": "2020-04-01", "query_id": "Q_BARE", "since_time": S0, "until_time": E0}]
    for name, ts in (("2020-03_Q_CASH_01", [tw("1"), tw("2")]), ("2020-03_Q_BARE_01", [tw("2"), tw("3", text="QQQ puts")]),
                     ("2020-04_Q_CASH_01", [tw("5")])):
        with gzip.open(tmp_path / "pages" / f"{name}.json.gz", "wt", encoding="utf-8") as f:
            json.dump({"tweets": ts, "has_next_page": False, "next_cursor": None}, f)
    ust = {"2020-03:Q_CASH": ("COMPLETE", 1, None), "2020-03:Q_BARE": ("COMPLETE", 1, None),
           "2020-04:Q_CASH": ("COMPLETE", 1, None), "2020-04:Q_BARE": ("FAILED", 1, "HTTP_503_NOT_CHARGED")}
    rows, by_year, _ = S.summarise(units, tmp_path, ust)
    assert rows[0]["pairing"] == "PAIRED_COMPLETE" and rows[0]["main_union"] == 3 and rows[0]["main_bare_only"] == 1
    assert rows[0]["main_bare_only_bare_word_only"] == 1 and rows[0]["main_bare_only_text_has_cashtag"] == 0   # "QQQ puts"
    assert rows[1]["main_bare_word_gain_share"] is None
    assert rows[1]["pairing"] == "HALF_MISSING" and rows[1]["main_union"] is None
    y = by_year["2020"]
    assert (y["planned_months"], y["paired_complete"], y["half_missing"]) == (2, 1, 1) and y["main_union_mean_per_hour"] == 3.0
