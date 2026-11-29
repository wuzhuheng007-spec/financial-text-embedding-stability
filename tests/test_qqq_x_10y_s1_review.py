from scripts.qqq_x_10y import s1_classify as SC


def _pack():
    key, strata = [], []
    for cell, pool in ((("2016-2019", "NARROW", "LOW"), 800), (("2023-2026", "DRAWDOWN", "ENGAGED"), 200)):
        strata.append({"era": cell[0], "phase": cell[1], "engagement": cell[2], "pool_posts": pool, "planned": 8, "drawn": 8, "shortfall": 0})
        for i in range(8):
            key.append({"blind_id": f"{cell[1][0]}{i}", "post_id": f"{cell[1]}-{i}", "era": cell[0], "phase": cell[1], "engagement": cell[2]})
    return key, strata


def test_eight_drawn_one_completed_is_partial_with_every_count():
    key, strata = _pack()
    r1, r2 = {"N0": "bullish"}, {"N0": "bullish"}
    rows, conf, summ = SC.score_rows(key, strata, r1, r2, {}, {"NARROW-0": "bullish"})
    r = {(x["era"], x["phase"]): x for x in rows}[("2016-2019", "NARROW")]
    assert (r["planned"], r["drawn"], r["double_reviewed"], r["adjudicated"], r["final_human_label"], r["comparable_with_model"]) == (8, 8, 1, 0, 1, 1)
    assert r["status"] == "PARTIAL" and r["model_agrees_with_human"] == 1.0
    assert {(x["era"], x["phase"]): x for x in rows}[("2023-2026", "DRAWDOWN")]["status"] == "NOT_STARTED"
    assert summ["strata_partial"] == 1 and summ["pool_share_covered_by_comparable_strata"] == 0.8


def test_disagreement_needs_adjudication_confusion_matrix_and_pool_weights():
    key, strata = _pack()
    r1 = {f"N{i}": "bullish" for i in range(8)} | {f"D{i}": "bearish" for i in range(8)}
    r2 = dict(r1); r2["N0"] = "neutral"; r2["D0"] = "bullish"
    model = {f"NARROW-{i}": "bullish" for i in range(8)} | {f"DRAWDOWN-{i}": ("failure" if i < 4 else "bearish") for i in range(8)}
    rows, conf, summ = SC.score_rows(key, strata, r1, r2, {}, model)
    n = {(x["era"], x["phase"]): x for x in rows}[("2016-2019", "NARROW")]
    assert (n["reviewers_disagree"], n["adjudicated"], n["final_human_label"], n["status"]) == (1, 0, 7, "PARTIAL")
    rows, conf, summ = SC.score_rows(key, strata, r1, r2, {"N0": "bullish", "D0": "bearish"}, model)
    n = {(x["era"], x["phase"]): x for x in rows}
    a, d = n[("2016-2019", "NARROW")], n[("2023-2026", "DRAWDOWN")]
    assert (a["adjudicated"], a["comparable_with_model"], a["status"], a["model_agrees_with_human"]) == (1, 8, "COMPLETE", 1.0)
    assert (d["model_failures"], d["model_agrees_with_human"]) == (4, 0.5)
    c = {x["human"]: x for x in conf}
    assert c["bullish"]["model_bullish"] == 8 and c["bearish"]["model_failure"] == 4 and c["bearish"]["model_bearish"] == 4
    assert summ["raw_agreement_blind_sample_only"] == 0.75                    # 12 / 16, equal-size strata
    assert summ["weighted_agreement_s1_estimate"] == 0.9                      # 0.8 * 1.0 + 0.2 * 0.5
    assert n[("ALL", "ALL")]["planned"] == 16


def test_bearish_recall_and_precision_name_where_the_missed_bearish_posts_went():
    key, strata = _pack()
    human = {f"D{i}": "bearish" for i in range(8)} | {f"N{i}": "neutral" for i in range(8)}
    model = ({"DRAWDOWN-0": "bearish", "DRAWDOWN-1": "bearish", "DRAWDOWN-2": "bullish", "DRAWDOWN-3": "bullish", "DRAWDOWN-4": "bullish",
              "DRAWDOWN-5": "neutral", "DRAWDOWN-6": "irrelevant", "DRAWDOWN-7": "failure"}
             | {f"NARROW-{i}": ("bearish" if i == 0 else "neutral") for i in range(8)})
    b = SC.score_rows(key, strata, human, dict(human), {}, model)[2]["bearish"]
    assert (b["human_bearish"], b["model_correct"], b["model_said_bullish"], b["model_said_neutral"], b["model_said_irrelevant"], b["model_failed"]) == (8, 2, 3, 1, 1, 1)
    assert (b["model_bearish"], b["model_bearish_human_not_bearish"], b["recall"], b["precision"]) == (3, 1, 0.25, 0.667)
    none = SC.score_rows(key, strata, {}, {}, {}, model)[2]["bearish"]                      # nothing reviewed yet: no rate, not zero
    assert none["human_bearish"] == 0 and none["recall"] is None and none["precision"] is None
