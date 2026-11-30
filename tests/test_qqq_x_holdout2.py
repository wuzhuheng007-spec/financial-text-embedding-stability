"""Synthetic tests for the second blind holdout draw."""
import unittest

from scripts.qqq_x_10y import holdout2 as h


def p(pid, author, text):
    return dict(post_id=pid, author=author, text=text, signal_day="2021-01-04")


class Holdout2(unittest.TestCase):
    def setUp(self):
        self.first = [p("1", "alice", "QQQ will drop hard this week $QQQ http://x.co")]
        self.pool = {("2020-2022", "DRAWDOWN", "LOW"): [
            p("1", "alice", "already in the first pack"),
            p("2", "alice", "same author as the first pack"),
            p("3", "bob", "qqq will drop hard this week $SPY 50%"),          # first-pack template
            p("4", "carol", "I am buying the dip in tech today honestly"),
            p("5", "carol", "I am buying the dip in tech today, honestly!"),
            p("6", "dan", "I am buying the dip in tech today honestly"),     # same template as carol's
            p("7", "erin", "ok"),
            p("8", "", "no author id")],
            ("2023-2026", "REBOUND", "ENGAGED"): [p("9", "dan", "another stratum, dan again"), p("10", "fay", "fresh voice here")]}

    def test_isolation_and_probability(self):
        drawn, design = h.draw(self.pool, self.first, per=8)
        ids = {r["post_id"] for r in drawn}
        self.assertFalse(ids & {"1", "2", "3", "8"})
        authors = [r["author"] for r in drawn]
        self.assertEqual(len(authors), len(set(authors)))
        tpls = [h.skeleton(r["text"]) for r in drawn if len(h.skeleton(r["text"]).split()) >= 4]
        self.assertEqual(len(tpls), len(set(tpls)))
        d = {(x["era"], x["phase"]): x for x in design}
        self.assertEqual(d[("2020-2022", "DRAWDOWN")]["eligible_units"], 3)      # carol, dan, erin
        self.assertEqual(d[("2020-2022", "DRAWDOWN")]["drawn"], 2)               # dan or carol drops on the shared template
        self.assertAlmostEqual(d[("2020-2022", "DRAWDOWN")]["inclusion_probability"], 2 / 3)
        self.assertTrue(all(r["blind_id"].startswith("H") for r in drawn))

    def test_deterministic(self):
        a, _ = h.draw(self.pool, self.first); b, _ = h.draw(self.pool, self.first)
        self.assertEqual([r["post_id"] for r in a], [r["post_id"] for r in b])

    def test_skeleton_matches_noise_filter_definition(self):
        self.assertEqual(h.skeleton("Buy $QQQ now!! 50% up https://t.co/x #tech @bob"), "buy now up")


if __name__ == "__main__":
    unittest.main()
