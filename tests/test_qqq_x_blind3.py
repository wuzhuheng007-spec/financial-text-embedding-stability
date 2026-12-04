"""qqq-x-10y-s1-blind3-v1 rules on synthetic posts (no real text or label)."""
from scripts.qqq_x_10y import blind3 as B


def _posts(n=400):
    cls = B.STRATA
    return {str(10_000 + i): dict(text=f"post number {i} about the index and some words {i % 7}", model_class=cls[i % 5]) for i in range(n)}


def test_population_drops_excluded_ids_and_their_templates():
    posts = _posts()
    posts["1"] = dict(text="QQQ $QQQ going down hard this week https://x.co/a", model_class="bullish")
    posts["2"] = dict(text="QQQ going down hard this week $NVDA 42", model_class="bearish")   # same skeleton as "1"
    posts["3"] = dict(text="   ", model_class="neutral")
    pool, why = B.population(posts, {"1"}, [posts["1"]["text"]])
    flat = {p for v in pool.values() for p in v}
    assert "1" not in flat and "2" not in flat and "3" not in flat
    assert why["excluded_id"] == 1 and why["template_of_excluded"] == 1 and why["empty_text"] == 1


def test_draw_is_srswor_by_hash_with_exact_inclusion_probability_and_hidden_order():
    pool, _ = B.population(_posts(), set(), [])
    n = dict(bullish=10, bearish=8, neutral=5, irrelevant=5, failure=4)
    drawn, design = B.draw(pool, n)
    again, _ = B.draw(pool, n)
    assert [r["post_id"] for r in drawn] == [r["post_id"] for r in again]                 # frozen by the seed
    for d in design:
        assert d["n"] == n[d["stratum"]] and abs(d["inclusion_probability"] - d["n"] / d["N"]) < 1e-12
    ids = [r["blind_id"] for r in drawn]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)
    assert [r["stratum"] for r in drawn] != sorted(r["stratum"] for r in drawn)           # the sheet order mixes strata


def test_weighted_recall_uses_population_sizes_not_sample_counts():
    design = [dict(stratum="bullish", N=1000), dict(stratum="bearish", N=100), dict(stratum="neutral", N=100),
              dict(stratum="irrelevant", N=100), dict(stratum="failure", N=100)]
    y = dict(bullish=[1] * 10 + [0] * 90, bearish=[1] * 80 + [0] * 20, neutral=[0] * 50, irrelevant=[0] * 50, failure=[0] * 50)
    r = B.estimate(design, y, draws=300)
    # bearish in population: 1000*0.1 + 100*0.8 = 180; caught by the model 80 -> recall 0.444; unweighted would be 80/90
    assert abs(r["estimate"]["recall"] - 80 / 180) < 1e-12
    assert abs(r["estimate"]["precision"] - 0.8) < 1e-12
    assert abs(r["estimate"]["missed_bearish_posts"] - 100) < 1e-9
    assert r["raw"][0] == dict(stratum="bullish", N=1000, reviewed=100, human_bearish=10)
    lo, hi = r["ci95"]["recall"]
    assert lo < 80 / 180 < hi


def test_planned_halfwidth_shrinks_with_more_rows():
    N = dict(bullish=30000, bearish=4000, neutral=4000, irrelevant=8000, failure=6000)
    pr = dict(bullish=0.15, bearish=0.7, neutral=0.15, irrelevant=0.15, failure=0.05)
    a = B.planned_halfwidths(N, dict(bullish=100, bearish=50, neutral=40, irrelevant=40, failure=40), pr)
    b = B.planned_halfwidths(N, dict(bullish=200, bearish=100, neutral=40, irrelevant=40, failure=40), pr)
    assert b["recall_halfwidth"] < a["recall_halfwidth"] and b["precision_halfwidth"] < a["precision_halfwidth"]
