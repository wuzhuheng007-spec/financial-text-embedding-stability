"""Synthetic tests for the frozen MD&A rule."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pit_sec_sample_2020 as s  # noqa: E402

DOC = """<html><style>p{}</style><body>
<p>Table of contents</p>
<p>Item 2. Management&#8217;s Discussion and Analysis</p><p>12</p>
<p>Item 3. Quantitative and Qualitative Disclosures</p><p>20</p>
<p>PART I</p>
<p>Item 2.&nbsp;Management's Discussion and Analysis of Financial Condition</p>
<p>Revenue grew because of services.</p><table><tr><td>Net sales</td><td>$ 59,685</td></tr></table>
<p>Liquidity remained strong.</p>
<p>Item 3. Quantitative and Qualitative Disclosures About Market Risk</p><p>Rates.</p>
</body></html>"""


class Mdna(unittest.TestCase):
    def test_body_span_beats_table_of_contents(self):
        text, info = s.extract_mdna(DOC)
        self.assertEqual(text.split("\n"), ["Revenue grew because of services.", "Net sales", "$ 59,685", "Liquidity remained strong."])
        self.assertEqual(info["start_candidates"], 2)

    def test_split_heading_and_item4_end(self):
        doc = "<p>ITEM 2.</p><p>MANAGEMENT’S DISCUSSION</p><p>Body one.</p><p>Item 4.</p><p>Controls and Procedures</p>"
        text, _ = s.extract_mdna(doc)
        self.assertEqual(text, "Body one.")

    def test_missing_reason(self):
        text, info = s.extract_mdna("<p>Item 1. Financial Statements</p><p>x</p>")
        self.assertIsNone(text)
        self.assertEqual(info["reason"], "NO_ITEM2_TO_ITEM3_OR_4_SPAN")

    def test_script_dropped_and_spaces_collapsed(self):
        self.assertEqual(s.visible_lines("<p>a   b<script>x()</script></p>"), ["a b"])


if __name__ == "__main__":
    unittest.main()
