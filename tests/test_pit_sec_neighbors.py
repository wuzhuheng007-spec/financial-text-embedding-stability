"""Synthetic tests for chunking, pooling and neighbour metrics (numpy only)."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pit_sec_neighbors as nb  # noqa: E402

try:
    import pit_sec_embed as em  # noqa: E402
except ImportError:                                  # pragma: no cover
    em = None


class Neighbours(unittest.TestCase):
    def test_turnover_and_spearman(self):
        self.assertEqual(nb.turnover(["A", "B", "C"], ["B", "A", "C"]), 0.0)
        self.assertEqual(nb.turnover(["A", "B", "C"], ["A", "C", "B"]), 0.5)
        self.assertEqual(nb.turnover(["A", "B", "C"], ["C", "D", "A"]), 1.0)
        self.assertEqual(nb.spearman(["A", "B", "C", "D"], ["A", "B", "C", "D"]), 1.0)
        self.assertEqual(nb.spearman(["A", "B", "C", "D"], ["D", "C", "B", "A"]), -1.0)

    def test_self_removed_and_exact_tie_order(self):
        v = np.array([[1, 0], [1, 0], [0, 1], [0.6, 0.8], [0.6, 0.8]], dtype=np.float32)
        v /= np.linalg.norm(v, axis=1, keepdims=True)
        r = nb.ranking(v, list(nb.ORDER))
        self.assertNotIn("AAPL", r["AAPL"]["order"])
        self.assertEqual(r["MSFT"]["order"][0], "AAPL")
        self.assertEqual(r["AMZN"]["order"][:2], ["GOOGL", "META"])    # exact tie, fixed company order
        self.assertEqual(r["AMZN"]["exact_ties"], 2)   # GOOGL=META and AAPL=MSFT
        self.assertIn(0, r["AMZN"]["near_ties"])

    def test_compare_and_reversal_flag(self):
        base = {c: dict(order=[x for x in nb.ORDER if x != c]) for c in nb.ORDER}
        flipped = {c: dict(order=list(reversed(base[c]["order"]))) for c in nb.ORDER}
        cells = {"201912@128": base, "202412@128": flipped, "201912@123": base, "202412@123": base}
        res = nb.compare(cells)
        self.assertEqual(res["year_at_128"]["mean_top2_turnover"], 1.0)
        self.assertEqual(res["year_at_123"]["mean_top2_turnover"], 0.0)
        self.assertTrue(res["year_vs_chunk"]["reverses"])

    @unittest.skipIf(em is None, "pit_sec_embed needs numpy only for these helpers")
    def test_chunk_and_pool(self):
        self.assertEqual(em.chunk_ids(list(range(10)), 4), [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9]])
        self.assertEqual(em.chunk_ids(list(range(8)), 4)[-1], [4, 5, 6, 7])
        v = em.pool(np.array([[3, 0], [0, 4]], dtype=np.float32))
        self.assertAlmostEqual(float(np.linalg.norm(v)), 1.0, places=6)
        self.assertAlmostEqual(float(v[0] / v[1]), 0.75, places=6)
        with self.assertRaises(ValueError):
            em.pool(np.zeros((2, 3), dtype=np.float32))


if __name__ == "__main__":
    unittest.main()
