"""Versioned effective LINKTYPE for the CCM link-history export (ccm-linktype-effective-v1).

A vendor support answer can say that specific exported records carry a legacy LINKTYPE code and should be read as
another code. This module applies such an answer ONLY to the records it names, never as a global NP -> NR rewrite:

* linktype_raw keeps the exported code; linktype_effective is the code to use; reason and source_ref say why.
* A record is named by stable link fields (GVKEY, LIID, LINKPRIM, LINKDT, LINKENDDT) plus the raw code the answer was
  about. On the snapshot the answer was given for, the source row ordinal must also match.
* An override that does not match exactly one row of a snapshot is not applied there; it is reported as unresolved.
* A row of a later snapshot whose raw code already equals the override target is marked as fixed by the vendor and is
  not converted again. A raw code equal to the legacy code but not named by any override is left unchanged and reported.
* Running the derivation on its own output gives the same output (it always starts from linktype_raw).

Only the LINKTYPE code changes. LINKPRIM, LINKENDDT, header CIK and primary-security questions are separate evidence.
The override file, the vendor message and every row stay private; this module holds no data."""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
from pathlib import Path

VERSION = "ccm-linktype-effective-v1"
KEY_FIELDS = ("gvkey", "liid", "linkprim", "linkdt", "linkenddt")
OTHER_FIELDS = ("gvkey", "linkprim", "liid", "lpermno", "lpermco", "linkdt", "linkenddt")
SELECTED = ("LC", "LU", "LS", "LX", "LD", "LN", "NR", "NU")     # the eight codes chosen on the query page

NATIVE = "NATIVE"
CONFIRMED = "VENDOR_CONFIRMED_LEGACY_CODE"
FIXED = "VENDOR_FIXED_IN_SNAPSHOT"
OUT_OF_SCOPE = "LEGACY_CODE_NOT_NAMED_UNCHANGED"


def stable_key(cells: dict) -> tuple:
    return tuple((cells.get(f) or "").strip() for f in KEY_FIELDS)


def load_overrides(path: Path) -> dict:
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    if spec.get("schema") != "m5_ccm_linktype_override_private_v1":
        raise ValueError("OVERRIDE_SCHEMA")
    for o in spec["overrides"]:
        if o["from_code"] == o["to_code"] or not o.get("source_ref"):
            raise ValueError("OVERRIDE_INVALID")
    return spec


def derive(rows: list[dict], spec: dict, snapshot_sha256: str) -> tuple[list[dict], dict]:
    """rows: [{"row_ordinal": int, "link_cells": {...}}] -> (derived rows, report).
    A row may already be a derived row: its linktype_raw is then the starting code (idempotent)."""
    by_key = collections.defaultdict(list)
    for i, r in enumerate(rows):
        by_key[stable_key(r["link_cells"])].append(i)
    applied, unresolved, fixed = {}, [], []
    for o in spec["overrides"]:
        hits = by_key.get(tuple(o["key"][f] for f in KEY_FIELDS), [])
        if o.get("snapshot_sha256") == snapshot_sha256:          # the snapshot the answer was about: ordinal must match too
            hits = [i for i in hits if rows[i]["row_ordinal"] == o["row_ordinal"]]
        if len(hits) != 1:
            unresolved.append(dict(override_id=o["override_id"], matches=len(hits)))
            continue
        i = hits[0]
        raw = rows[i].get("linktype_raw", rows[i]["link_cells"]["linktype"])
        if raw == o["from_code"]:
            applied[i] = (o["to_code"], CONFIRMED, o)
        elif raw == o["to_code"]:
            applied[i] = (raw, FIXED, o); fixed.append(o["override_id"])
        else:
            unresolved.append(dict(override_id=o["override_id"], matches=1, raw_code_differs=True))
    legacy = {o["from_code"] for o in spec["overrides"]}
    out, out_of_scope = [], 0
    for i, r in enumerate(rows):
        raw = r.get("linktype_raw", r["link_cells"]["linktype"])
        if i in applied:
            eff, why, o = applied[i]; ref = o["source_ref"]; oid = o["override_id"]
        elif raw in legacy:
            eff, why, ref, oid = raw, OUT_OF_SCOPE, None, None; out_of_scope += 1
        else:
            eff, why, ref, oid = raw, NATIVE, None, None
        cells = dict(r["link_cells"]); cells["linktype"] = raw
        out.append(dict(row_ordinal=r["row_ordinal"], link_cells=cells, linktype_raw=raw, linktype_effective=eff,
                        linktype_reason=why, linktype_source_ref=ref, override_id=oid, derivation=VERSION))
    report = dict(version=VERSION, snapshot_sha256=snapshot_sha256, rows=len(rows), overrides=len(spec["overrides"]),
                  applied=sum(1 for v in applied.values() if v[1] == CONFIRMED), vendor_fixed=len(fixed),
                  unresolved=unresolved, legacy_code_not_named=out_of_scope)
    return out, report


def reconcile(before: list[dict], after: list[dict], seed: set[str] | None = None) -> dict:
    """Before/after counts for the original statistics and the existing candidate screen.
    The existing screen is structural: a relation is a candidate only through a positive LPERMNO, and the seed
    coverage counts rows whose LPERMNO is in the bound seed list. LINKTYPE membership in the eight selected codes
    is the only place the code enters."""
    assert len(before) == len(after)
    raw = collections.Counter(r["link_cells"]["linktype"] for r in before)
    eff = collections.Counter(r["linktype_effective"] for r in after)
    sel = lambda c: c if c in SELECTED else "OTHER"
    changed = [(b, a) for b, a in zip(before, after) if a["linktype_effective"] != b["link_cells"]["linktype"]]
    other_same = all(all((b["link_cells"].get(f) or "") == (a["link_cells"].get(f) or "") for f in OTHER_FIELDS)
                     and b["row_ordinal"] == a["row_ordinal"] for b, a in zip(before, after))

    def positive(r):
        v = (r["link_cells"].get("lpermno") or "").strip()
        return v.isdigit() and int(v) > 0

    def seed_hit(r):
        return seed is not None and positive(r) and str(int(r["link_cells"]["lpermno"])) in seed

    return dict(rows_before=len(before), rows_after=len(after),
                linktype_before=dict(sorted(raw.items())), linktype_after=dict(sorted(eff.items())),
                selected_bucket_before=dict(sorted(collections.Counter(sel(c) for c in raw.elements()).items())),
                selected_bucket_after=dict(sorted(collections.Counter(sel(c) for c in eff.elements()).items())),
                rows_changed=len(changed), other_fields_unchanged=other_same,
                changed_rows_with_positive_lpermno=sum(positive(a) for _, a in changed),
                changed_rows_hitting_seed=sum(seed_hit(a) for _, a in changed),
                seed_hit_rows_before=sum(seed_hit(r) for r in before) if seed is not None else None,
                seed_hit_rows_after=sum(seed_hit(r) for r in after) if seed is not None else None)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--index", type=Path, required=True, help="private complete relation index (jsonl)")
    ap.add_argument("--index-sha256", required=True)
    ap.add_argument("--snapshot-sha256", required=True, help="sha256 of the exported CSV the index was built from")
    ap.add_argument("--overrides", type=Path, required=True)
    ap.add_argument("--seed-txt", type=Path)
    ap.add_argument("--output", type=Path, required=True, help="new private directory")
    a = ap.parse_args()
    if sha256_file(a.index) != a.index_sha256:
        raise SystemExit("INDEX_HASH_MISMATCH")
    a.output.mkdir(parents=True, exist_ok=False)
    rows = []
    with open(a.index, encoding="utf-8") as f:
        for line in f:
            x = json.loads(line)
            if x.get("source_csv_sha256", a.snapshot_sha256) != a.snapshot_sha256:
                raise SystemExit("SNAPSHOT_MISMATCH")
            rows.append(dict(row_ordinal=x["row_ordinal"], link_cells=x["link_cells"]))
    spec = load_overrides(a.overrides)
    seed = None
    if a.seed_txt:
        seed = {str(int(s)) for s in a.seed_txt.read_text(encoding="utf-8").split() if s.strip()}
    derived, report = derive(rows, spec, a.snapshot_sha256)
    again, report2 = derive(derived, spec, a.snapshot_sha256)           # second run on its own output
    idempotent = [(r["linktype_effective"], r["linktype_reason"]) for r in derived] == \
                 [(r["linktype_effective"], r["linktype_reason"]) for r in again]
    rec = reconcile(rows, derived, seed)
    with open(a.output / "ccm_linktype_effective_private.jsonl", "w", encoding="utf-8") as f:
        for r in derived:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    changed = [dict(row_ordinal=r["row_ordinal"], linktype_raw=r["linktype_raw"], linktype_effective=r["linktype_effective"],
                    reason=r["linktype_reason"], override_id=r["override_id"], source_ref=r["linktype_source_ref"])
               for r in derived if r["linktype_reason"] != NATIVE]
    (a.output / "ccm_linktype_changed_rows_private.json").write_text(json.dumps(changed, indent=1), encoding="utf-8")
    receipt = dict(version=VERSION, index_sha256=a.index_sha256, snapshot_sha256=a.snapshot_sha256,
                   overrides_sha256=sha256_file(a.overrides), seed_sha256=sha256_file(a.seed_txt) if a.seed_txt else None,
                   code_sha256=sha256_file(Path(__file__)), report=report, second_run_identical=idempotent,
                   second_run_report=report2, reconciliation=rec,
                   output_sha256=sha256_file(a.output / "ccm_linktype_effective_private.jsonl"))
    (a.output / "ccm_linktype_effective_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print(json.dumps(dict(report=report, second_run_identical=idempotent, reconciliation=rec), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
