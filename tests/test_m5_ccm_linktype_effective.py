"""Synthetic tests for the record-scoped effective LINKTYPE (no vendor data)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import m5_ccm_linktype_effective as m  # noqa: E402

SNAP_A, SNAP_B = "a" * 64, "b" * 64


def row(n, gvkey, linktype, linkprim="C", linkdt="2020-01-01", linkenddt="2020-12-31", lpermno=""):
    return dict(row_ordinal=n, link_cells=dict(gvkey=gvkey, liid="01", linkprim=linkprim, linktype=linktype,
                                               lpermno=lpermno, lpermco="", linkdt=linkdt, linkenddt=linkenddt))


def spec(*items):
    return {"schema": "m5_ccm_linktype_override_private_v1",
            "overrides": [dict(override_id=f"O{i}", from_code="NP", to_code="NR", snapshot_sha256=SNAP_A, row_ordinal=n,
                               key=dict(gvkey=g, liid="01", linkprim=p, linkdt="2020-01-01", linkenddt="2020-12-31"),
                               source_ref="synthetic-ticket") for i, (n, g, p) in enumerate(items, 1)]}


class LinktypeEffective(unittest.TestCase):
    def setUp(self):
        self.rows = [row(1, "000001", "NP"), row(2, "000002", "NR"), row(3, "000003", "LC", lpermno="10"),
                     row(4, "000004", "NP")]                        # 4: an NP the answer did not name
        self.spec = spec((1, "000001", "C"))

    def test_bound_record_maps_and_others_pass(self):
        out, rep = m.derive(self.rows, self.spec, SNAP_A)
        self.assertEqual([r["linktype_effective"] for r in out], ["NR", "NR", "LC", "NP"])
        self.assertEqual([r["linktype_reason"] for r in out], [m.CONFIRMED, m.NATIVE, m.NATIVE, m.OUT_OF_SCOPE])
        self.assertEqual(out[0]["linktype_raw"], "NP")              # raw kept
        self.assertEqual(out[0]["linktype_source_ref"], "synthetic-ticket")
        self.assertEqual((rep["applied"], rep["legacy_code_not_named"], rep["unresolved"]), (1, 1, []))

    def test_second_run_is_identical(self):
        out, _ = m.derive(self.rows, self.spec, SNAP_A)
        again, rep = m.derive(out, self.spec, SNAP_A)
        self.assertEqual([(r["linktype_raw"], r["linktype_effective"], r["linktype_reason"]) for r in out],
                         [(r["linktype_raw"], r["linktype_effective"], r["linktype_reason"]) for r in again])
        self.assertEqual(rep["applied"], 1)

    def test_ordinal_must_match_on_bound_snapshot(self):
        moved = [row(9, "000001", "NP")] + self.rows[1:]
        out, rep = m.derive(moved, self.spec, SNAP_A)
        self.assertEqual(out[0]["linktype_effective"], "NP")
        self.assertEqual(rep["unresolved"], [dict(override_id="O1", matches=0)])

    def test_later_snapshot_matched_by_stable_fields(self):
        later = [row(77, "000001", "NP")] + self.rows[1:]
        out, rep = m.derive(later, self.spec, SNAP_B)
        self.assertEqual((out[0]["linktype_effective"], out[0]["linktype_reason"]), ("NR", m.CONFIRMED))

    def test_vendor_fixed_snapshot_not_converted_again(self):
        fixed = [row(77, "000001", "NR")] + self.rows[1:]
        out, rep = m.derive(fixed, self.spec, SNAP_B)
        self.assertEqual((out[0]["linktype_raw"], out[0]["linktype_effective"], out[0]["linktype_reason"]), ("NR", "NR", m.FIXED))
        self.assertEqual((rep["applied"], rep["vendor_fixed"]), (0, 1))

    def test_ambiguous_match_is_left_unresolved(self):
        dup = [row(77, "000001", "NP"), row(78, "000001", "NP")] + self.rows[1:]
        out, rep = m.derive(dup, self.spec, SNAP_B)
        self.assertEqual([r["linktype_effective"] for r in out[:2]], ["NP", "NP"])
        self.assertEqual(rep["unresolved"], [dict(override_id="O1", matches=2)])

    def test_new_out_of_scope_np_unchanged(self):
        out, rep = m.derive(self.rows + [row(5, "000005", "NP")], self.spec, SNAP_B)
        self.assertEqual(out[-1]["linktype_reason"], m.OUT_OF_SCOPE)
        self.assertEqual(rep["legacy_code_not_named"], 2)

    def test_unrelated_code_and_reconciliation(self):
        out, _ = m.derive(self.rows, self.spec, SNAP_A)
        rec = m.reconcile(self.rows, out, seed={"10"})
        self.assertEqual(rec["linktype_before"], {"LC": 1, "NP": 2, "NR": 1})
        self.assertEqual(rec["linktype_after"], {"LC": 1, "NP": 1, "NR": 2})
        self.assertEqual(rec["selected_bucket_before"]["OTHER"], 2)
        self.assertEqual(rec["selected_bucket_after"]["OTHER"], 1)
        self.assertTrue(rec["other_fields_unchanged"])
        self.assertEqual((rec["rows_changed"], rec["changed_rows_with_positive_lpermno"], rec["changed_rows_hitting_seed"]), (1, 0, 0))
        self.assertEqual((rec["seed_hit_rows_before"], rec["seed_hit_rows_after"]), (1, 1))

    def test_invalid_override_rejected(self):
        bad = spec((1, "000001", "C")); bad["overrides"][0]["to_code"] = "NP"
        p = Path(__file__).with_name("_tmp_override.json")
        try:
            import json
            p.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(ValueError):
                m.load_overrides(p)
        finally:
            p.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
