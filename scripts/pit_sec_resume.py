"""Resume checks for the PIT-SEC four-cell run (used by scripts/run_pit_sec_cells.ps1; no torch import).

  check-s1         S1 is final: merge_receipt.json says FINAL (or FINAL_ALREADY_IDENTICAL), no chunk missing, and the
                   bytes of s1_labels.jsonl hash to the receipt's labels_sha256. Anything else means S1 was interrupted
                   or is still resuming, and the SEC run keeps waiting.
  check-smoke      a smoke receipt may be reused only if it parses, pass is true, it was a real (not tiny) run of this
                   model directory, device and precision, the weights hash and the embedding code hash match, and the
                   tolerance and smoke configuration are the current ones.
  check-cell       a finished cell may be reused only if its receipt matches the model, L, device, precision, weights,
                   code and boundaries file, every company is present, and every vector file has the recorded hash,
                   the expected shape (chunk count from the boundaries x width), and finite values.
  check-neighbors  the neighbour output parses, holds all four cells with all five companies ranked against the other
                   four, and all four comparisons with all five companies.
  finalize         writes the completion receipt (only called after every check above has passed).
Exit 0 = valid / ready, 1 = invalid / not ready; one JSON line with the reason is printed."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pit_sec_embed as E  # noqa: E402  (numpy-only at import time)

CELLS = (("PIT-4B-201912", 128), ("PIT-4B-201912", 123), ("PIT-4B-202412", 128), ("PIT-4B-202412", 123))
CELL_KEYS = ("201912@128", "201912@123", "202412@128", "202412@123")
EMBED = Path(E.__file__).resolve()


def sha(p: Path) -> str:
    return E.sha(Path(p))


def _load(p: Path):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8-sig")), None
    except FileNotFoundError:
        return None, "MISSING"
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        return None, f"UNPARSEABLE: {type(e).__name__}"


def _same_path(a, b) -> bool:
    return Path(str(a)).resolve() == Path(str(b)).resolve()


def check_s1(work_dir: Path) -> tuple[bool, str]:
    rec, err = _load(work_dir / "merge_receipt.json")
    if err:
        prog, _ = _load(work_dir / "progress_receipt.json")
        return False, f"NO_FINAL_MERGE_RECEIPT ({err}); progress={prog.get('status') if prog else None}"
    if rec.get("status") not in ("FINAL", "FINAL_ALREADY_IDENTICAL"):
        return False, f"MERGE_STATUS_{rec.get('status')}"
    if rec.get("chunks_missing") or rec.get("chunks_imported") != rec.get("chunks_total"):
        return False, "CHUNKS_MISSING"
    lab = work_dir / "s1_labels.jsonl"
    if not lab.exists():
        return False, "FINAL_LABELS_MISSING"
    if sha(lab) != rec.get("labels_sha256"):
        return False, "FINAL_LABELS_HASH_MISMATCH"
    return True, f"S1_FINAL labels_sha256={rec['labels_sha256']}"


def check_smoke(receipt: Path, model_dir: Path, device: str, dtype: str, weights_sha256: str) -> tuple[bool, str]:
    r, err = _load(receipt)
    if err:
        return False, err
    if r.get("pass") is not True:
        return False, f"PASS_NOT_TRUE ({r.get('pass')!r})"
    checks = {"tiny": r.get("tiny") is False, "model_dir": _same_path(r.get("model_dir", ""), model_dir),
              "device": r.get("device") == device, "dtype": r.get("dtype") == dtype,
              "tolerance": r.get("tolerance") == E.TOL.get(dtype), "smoke_config": r.get("smoke_config") == E.SMOKE_CONFIG,
              "weights_sha256": r.get("weights_sha256") == weights_sha256, "embed_code_sha256": r.get("embed_code_sha256") == sha(EMBED)}
    bad = [k for k, ok in checks.items() if not ok]
    return (not bad), ("OK" if not bad else "MISMATCH " + ",".join(bad))


def check_cell(cell_dir: Path, boundaries: Path, model_dir: Path, L: int, device: str, dtype: str, weights_sha256: str) -> tuple[bool, str]:
    r, err = _load(cell_dir / "cell_receipt.json")
    if err:
        return False, err
    checks = {"model_dir": _same_path(r.get("model_dir", ""), model_dir), "L": r.get("L") == L, "device": r.get("device") == device,
              "dtype": r.get("dtype") == dtype, "weights_sha256": r.get("weights_sha256") == weights_sha256,
              "embed_code_sha256": r.get("embed_code_sha256") == sha(EMBED), "boundaries_sha256": r.get("boundaries_sha256") == sha(boundaries),
              "order": r.get("order") == list(E.COMPANIES)}
    bad = [k for k, ok in checks.items() if not ok]
    if bad:
        return False, "MISMATCH " + ",".join(bad)
    bnd = json.loads(Path(boundaries).read_text(encoding="utf-8"))
    width = None
    for tk in E.COMPANIES:
        c = r.get("companies", {}).get(tk) or {}
        if c.get("status") != "OK":
            return False, f"COMPANY_NOT_OK {tk}"
        p = cell_dir / f"{tk}_chunks.npy"
        if not p.exists() or sha(p) != c.get("chunks_npy_sha256"):
            return False, f"CHUNKS_FILE_MISSING_OR_CHANGED {tk}"
        try:
            v = np.load(p)
        except Exception as e:                                   # truncated or corrupt file
            return False, f"CHUNKS_FILE_UNREADABLE {tk}: {type(e).__name__}"
        n = len(E.chunk_ids(bnd["companies"][tk]["ids"], L))
        if v.ndim != 2 or v.shape[0] != n or v.shape[0] != c.get("chunks") or v.shape[1] != c.get("width") or not np.isfinite(v).all():
            return False, f"CHUNKS_SHAPE_OR_VALUES {tk}"
        width = width or v.shape[1]
        if v.shape[1] != width:
            return False, "WIDTH_DIFFERS"
    p = cell_dir / "company_vectors.npy"
    if not p.exists() or sha(p) != r.get("company_vectors_sha256"):
        return False, "COMPANY_VECTORS_MISSING_OR_CHANGED"
    try:
        cv = np.load(p)
    except Exception as e:
        return False, f"COMPANY_VECTORS_UNREADABLE: {type(e).__name__}"
    if cv.shape != (len(E.COMPANIES), width) or not np.isfinite(cv).all() or not np.allclose(np.linalg.norm(cv, axis=1), 1, atol=1e-4):
        return False, "COMPANY_VECTORS_SHAPE_OR_NORM"
    return True, "OK"


def check_neighbors(path: Path) -> tuple[bool, str]:
    d, err = _load(path)
    if err:
        return False, err
    cells = d.get("cells") or {}
    if sorted(cells) != sorted(CELL_KEYS):
        return False, "CELLS_INCOMPLETE"
    for k, c in cells.items():
        if sorted(c) != sorted(E.COMPANIES):
            return False, f"COMPANIES_INCOMPLETE {k}"
        for tk, e in c.items():
            if sorted(e.get("order", [])) != sorted(x for x in E.COMPANIES if x != tk) or len(e.get("sims", [])) != 4:
                return False, f"NEIGHBOURS_INCOMPLETE {k} {tk}"
    comp = d.get("comparisons") or {}
    for k in ("year_at_128", "year_at_123", "chunk_in_201912", "chunk_in_202412"):
        if sorted((comp.get(k) or {}).get("per_company", {})) != sorted(E.COMPANIES):
            return False, f"COMPARISON_INCOMPLETE {k}"
    if "year_vs_chunk" not in comp:
        return False, "YEAR_VS_CHUNK_MISSING"
    return True, "OK"


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s1 = sub.add_parser("check-s1"); s1.add_argument("--work-dir", type=Path, required=True)
    sm = sub.add_parser("check-smoke"); ce = sub.add_parser("check-cell")
    for p in (sm, ce):
        p.add_argument("--model-dir", type=Path, required=True); p.add_argument("--device", required=True)
        p.add_argument("--dtype", required=True); p.add_argument("--weights-sha256", required=True)
    sm.add_argument("--receipt", type=Path, required=True)
    ce.add_argument("--cell-dir", type=Path, required=True); ce.add_argument("--boundaries", type=Path, required=True)
    ce.add_argument("--L", type=int, required=True)
    nb = sub.add_parser("check-neighbors"); nb.add_argument("--output", type=Path, required=True)
    fi = sub.add_parser("finalize"); fi.add_argument("--private", type=Path, required=True); fi.add_argument("--dtype", required=True)
    fi.add_argument("--s1-work-dir", type=Path, required=True); fi.add_argument("--models", type=Path, required=True)
    a = ap.parse_args()
    if a.cmd == "check-s1":
        ok, why = check_s1(a.work_dir)
    elif a.cmd == "check-smoke":
        ok, why = check_smoke(a.receipt, a.model_dir, a.device, a.dtype, a.weights_sha256)
    elif a.cmd == "check-cell":
        ok, why = check_cell(a.cell_dir, a.boundaries, a.model_dir, a.L, a.device, a.dtype, a.weights_sha256)
    elif a.cmd == "check-neighbors":
        ok, why = check_neighbors(a.output)
    else:
        P = a.private
        nb_path = P / f"neighbors_{a.dtype}.json"
        ok, why = check_neighbors(nb_path)
        if ok:
            s1rec, _ = _load(a.s1_work_dir / "merge_receipt.json")
            rec = dict(schema="pit_sec_run_complete_v1", at_utc=datetime.now(timezone.utc).isoformat(), dtype=a.dtype,
                       boundaries_sha256=sha(P / "boundaries_v1.json"), embed_code_sha256=sha(EMBED),
                       resume_code_sha256=sha(Path(__file__)), neighbors_sha256=sha(nb_path),
                       s1_labels_sha256_at_start=(s1rec or {}).get("labels_sha256"),
                       weights=json.loads((a.models / "pit_file_hashes.json").read_text(encoding="utf-8")),
                       smoke={m: sha(P / f"smoke_real_{m}_{a.dtype}.json") for m in ("PIT-4B-201912", "PIT-4B-202412")},
                       cells={f"{m}@{L}": sha(P / f"cell_{m}_L{L}_{a.dtype}" / "cell_receipt.json") for m, L in CELLS})
            (P / "pit_sec_run_complete.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
            why = "WRITTEN"
    print(json.dumps(dict(cmd=a.cmd, ok=ok, reason=why)))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
