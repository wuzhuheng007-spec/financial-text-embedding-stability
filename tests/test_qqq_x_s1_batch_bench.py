"""CPU tests for the batch-size bench loop with a stand-in classifier (no model, no GPU)."""
import json
import sys
import types
import unittest

from scripts.qqq_x_10y import s1_batch_bench as B

try:
    from scripts.x_stance_v1 import simple
except ImportError:                                          # production code not on the path
    simple = None


def post(pid, text):
    return {"post_id": pid, "provider": "twitterapi_io", "prompt": "P" + pid,
            "item": {"item_id": pid, "target": "QQQ", "title": "", "text": text}}


class FakeClf:
    """Answers per prompt; 'flaky' prompts give bad JSON on the first call only; records group sizes."""
    def __init__(self, answers, flaky=()):
        self.answers, self.flaky, self.seen, self.groups = answers, set(flaky), set(), []

    def generate(self, prompts):
        self.groups.append(len(prompts))
        out = []
        for p in prompts:
            if p in self.flaky and p not in self.seen:
                self.seen.add(p); txt = "{not json"
            else:
                txt = self.answers[p]
            out.append({"text": txt, "hit_output_limit": False, "vram_peak_mib": 100 * len(prompts)})
        return out


def ok(stance, ev):
    return json.dumps({"relevant": True, "stance": stance, "evidence": ev, "reason": None})


@unittest.skipIf(simple is None, "needs the production simple contract on PYTHONPATH")
class BatchBench(unittest.TestCase):
    def setUp(self):
        self.posts = [post("1", "QQQ will fall"), post("2", "buying QQQ"), post("3", "QQQ flat"), post("4", "lunch")]
        self.answers = {"P1": ok("BEARISH", "QQQ will fall"), "P2": ok("BULLISH", "not in text"), "P3": ok("NEUTRAL", ""),
                        "P4": json.dumps({"relevant": False, "stance": None, "evidence": None, "reason": None})}
        sys.modules.setdefault("torch", types.SimpleNamespace(cuda=types.SimpleNamespace(OutOfMemoryError=MemoryError)))

    def v(self, raw, p):
        lab = simple.validate(raw, item=p["item"])
        return ("failure" if lab["quality_status"] in ("JSON_INVALID", "EVIDENCE_NOT_IN_TEXT") else lab["label"] or "irrelevant"), lab["quality_status"]

    def test_groups_retries_and_evidence(self):
        clf = FakeClf(self.answers, flaky={"P3"})
        rows, tot = B.run_config(clf, self.posts, 2, self.v, simple, 2)
        self.assertEqual(clf.groups, [2, 2, 2])                    # two groups of 2, then posts 2 and 3 retried together
        self.assertEqual(rows["3"]["retries"], 1)
        self.assertEqual(rows["3"]["label_class"], "neutral")
        self.assertEqual(rows["3"]["evidence_check"], "EMPTY")
        self.assertEqual(rows["1"]["evidence_check"], "VERBATIM")
        self.assertEqual(rows["2"]["evidence_check"], "NOT_IN_TEXT")
        self.assertTrue(rows["2"]["failed"])
        self.assertEqual(rows["4"]["quality_status"], "IRRELEVANT")
        self.assertEqual((tot["retries"], tot["failures"], tot["batch_size"]), (2, 1, 2))   # post 2 retried once and still failed

    def test_same_answers_whatever_the_batch(self):
        a = {b: B.run_config(FakeClf(self.answers), self.posts, b, self.v, simple, 2)[0] for b in (1, 2, 4)}
        for b in (2, 4):
            self.assertEqual({k: r["label_class"] for k, r in a[b].items()}, {k: r["label_class"] for k, r in a[1].items()})


if __name__ == "__main__":
    unittest.main()
