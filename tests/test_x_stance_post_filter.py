"""noise-filter-v1 and the final build's filtered votes, long-post votes and likes. All posts here are made up."""
from types import SimpleNamespace

from scripts.x_stance_v1 import post_filter as F
from scripts.x_stance_v1.bear_history import final_counts

LONG = ("Nothing in my plan has changed. If we tag the upper level I add the second and final piece of longer dated puts, "
        "sized at a small part of each fund. Invalidation is an hourly close above the high; the target stays where it was "
        "and I am not moving it because of one green day or adding early out of fear of missing the move.")


def test_rules_on_made_up_examples():
    posts = {
        "ticker": ("Big moves coming. $AAA $BBB $CCC $QQQ $DDD", "a1", "2026-01-05"),
        "link": ("New video is up https://t.co/x $QQQ", "a2", "2026-01-05"),
        "promo": ("A member earned +$500 on $XYZ! Start your 14-day FREE trial now https://t.co/y $QQQ $SPY", "a3", "2026-01-05"),
        "long": (LONG + " $SPY $QQQ", "a4", "2026-01-05"),
        "plain": ("QQQ looks heavy into the close, I expect lower prices tomorrow", "a5", "2026-01-05"),
    }
    for i, day in enumerate(("2026-01-05", "2026-01-12", "2026-01-19")):          # one template on three different days
        posts[f"rep{i}"] = (f"Top money flow today for the busy session {i + 10}% https://t.co/z{i} $QQQ $AMZN", "bot", day)
    posts["same_day"] = ("Top money flow today for the busy session 99% https://t.co/w $QQQ $AMZN", "bot2", "2026-01-05")
    f = F.flag(posts)
    assert f["ticker"]["reasons"] == ["TICKER_PILE"]
    assert "LINK_LINE" in f["link"]["reasons"]
    assert "PROMO_WORDING" in f["promo"]["reasons"]
    # as of each post's day: the first two copies cannot know about the third; only the third is a repeated template
    assert ["REPEATED_TEMPLATE" in f[f"rep{i}"]["reasons"] for i in range(3)] == [False, False, True]
    assert "REPEATED_TEMPLATE" not in f["same_day"]["reasons"]                       # a same-day copy is not an earlier day
    hind = F.flag(posts, as_of=False)                                                 # hindsight: all three, kept only to measure it
    assert all("REPEATED_TEMPLATE" in hind[f"rep{i}"]["reasons"] for i in range(3))
    assert f["long"] == {"reasons": [], "long": True, "words": f["long"]["words"]} and f["long"]["words"] >= 40
    assert f["plain"]["reasons"] == [] and not f["plain"]["long"]


def test_final_counts_leave_filtered_posts_out_and_cap_likes():
    args = SimpleNamespace(as_of="2026-11-29")
    e = lambda author, pid, vote, text, likes: ("2026-11", "2026-11-16", author, pid, vote, text, likes, "2026-11-17")
    entries = [e("a1", "p1", "bear", "QQQ looks heavy into the close, I expect lower prices tomorrow", 10),
               e("a2", "p2", "bull", "Dip bought, QQQ should squeeze higher into the end of the month", 3),
               e("a3", "p3", "bull", "Free signals group, join now https://t.co/q $QQQ $SPY $AAA $BBB", 900),   # filtered: never a vote
               e("a4", "p4", "bear", LONG, 5)]
    word = lambda i: "".join(chr(97 + (i // 26 ** k) % 26) for k in range(3))        # aaa, baa, ...: 200 different posts
    entries += [e(f"x{i}", f"n{i}", "neutral", f"QQQ flat today, {word(i)} {word(i + 7)} {word(i + 13)} watching closely", 1) for i in range(200)]
    entries.append(e("v", "viral", "bull", "QQQ to new highs this week, no doubt about it at all", 100000))
    entries += [e("a5", "b1", "bear", "Lower. $AAA $BBB $CCC $QQQ", 1), e("a5", "b2", "bear", "Down. $DDD $EEE $FFF $QQQ", 1),   # two filtered bear posts
                e("a5", "b3", "neutral", "Holding QQQ through the data, no view either way for now", 1)]                      # and one kept neutral
    from collections import defaultdict
    hours, whours = defaultdict(set, {"2026-11": {"h"}}), defaultdict(set, {"2026-11-16": {"h"}})
    wplan = defaultdict(lambda: dict(days=set(), hours=set(), posts=0), {"2026-11-16": dict(days={"d"}, hours={"h"}, posts=205)})
    counts, cov, (wcounts, wcov) = final_counts(args, entries, hours, whours, wplan)
    m = cov["2026-11"]
    assert m["filtered_posts"] == 3 and counts["2026-11"]["bull"] == 2 and counts["2026-11"]["bear"] == 2   # a3 and a5's two are not counted
    assert m["authors"] == 205 and (m["long_bear"], m["long_bull"]) == (1, 0)
    # the same posts before the filter: a3 votes bull and a5 votes bear (two bear posts against one neutral)
    assert (m["raw_bull"], m["raw_bear"], m["raw_authors"]) == (3, 3, 206)
    assert (m["authors_dropped"], m["bear_dropped"], m["bear_to_neutral"], m["bear_to_bull"], m["to_bear"]) == (1, 0, 1, 0, 0)
    cap = args.filter_meta["likeCap"]                                                 # 99th percentile of the kept posts' likes
    assert cap == 5 and m["bear_likes"] == min(10, cap) + min(5, cap) and m["bull_posts"] == 2
    assert m["bull_likes"] == min(3, cap) + cap                                       # the viral post counts as the cap, not 100,000
    assert args.filter_meta["filter"] == "noise-filter-v1" and args.filter_meta["filtered_posts"] == 3
    assert args.filter_meta["repeatedHindsightOnly"] == 0 and args.filter_meta["repeatRule"].startswith("as-of")
    assert wcov["2026-11-16"]["filtered_posts"] == 3 and wcounts["2026-11-16"]["bear"] == 2
