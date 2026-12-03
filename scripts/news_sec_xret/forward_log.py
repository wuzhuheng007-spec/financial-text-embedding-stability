"""Append-only forward prediction log.

Each line is a JSON record with `prev_sha256` (hash of the previous line's bytes) so any edit or deletion breaks the
chain. Two record kinds:
- PREDICTION: written once when predictions are generated: cutoff, generation time, input snapshot hashes, model and
  config versions, per-group predictions. A second PREDICTION for the same (run_id, cutoff) is refused.
- SCORE: appended after the label matures; refers to the prediction line by its hash and never repeats or alters the
  predicted values. A SCORE before the label's maturity time is refused.
Open-weight models record repo, revision and weight sha256; closed models record vendor version, call time, request
configuration and raw response hash, with the reproducibility boundary stated (see MODEL_RECORD_FIELDS).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

MODEL_RECORD_FIELDS = {
    "open_weights": ["repo", "revision", "weights_sha256", "tokenizer_sha256", "precision", "device"],
    "closed_api": ["vendor", "model_version_string", "called_at_utc", "request_config", "raw_response_sha256",
                   "reproducibility_boundary"],
    "this_pilot": ["method", "alpha", "feature_list", "train_rows_sha256", "code_commit"],
}


class LedgerError(RuntimeError):
    pass


def _h(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out, prev = [], None
    for i, line in enumerate(path.read_bytes().splitlines()):
        rec = json.loads(line)
        if rec.get("prev_sha256") != prev:
            raise LedgerError(f"hash chain broken at line {i + 1}")
        prev = _h(line)
        rec["_sha256"] = prev
        out.append(rec)
    return out


def _append(path: Path, rec: dict) -> str:
    recs = read(path)
    rec = {**rec, "prev_sha256": recs[-1]["_sha256"] if recs else None}
    line = json.dumps(rec, sort_keys=True, separators=(",", ":")).encode()
    with open(path, "ab") as f:
        f.write(line + b"\n")
    return _h(line)


def append_prediction(path: Path, run_id: str, cutoff_utc: str, inputs: dict, models: dict, config_sha256: str,
                      predictions: dict, generated_utc: str | None = None, simulated: bool = False) -> str:
    gen = generated_utc or datetime.now(timezone.utc).isoformat(timespec="seconds")
    if gen > cutoff_utc and not simulated:
        raise LedgerError("prediction generated after its cutoff")
    for r in read(path):
        if r["kind"] == "PREDICTION" and r["run_id"] == run_id and r["cutoff_utc"] == cutoff_utc:
            raise LedgerError("a prediction for this run and cutoff already exists; issued values are never replaced")
    return _append(path, {"kind": "PREDICTION", "run_id": run_id, "cutoff_utc": cutoff_utc, "generated_utc": gen,
                          "simulated": simulated, "inputs": inputs, "models": models,
                          "config_sha256": config_sha256, "predictions": predictions})


def append_score(path: Path, prediction_sha256: str, matured_utc: str, labels: dict, scored_utc: str | None = None) -> str:
    recs = read(path)
    pred = next((r for r in recs if r["_sha256"] == prediction_sha256 and r["kind"] == "PREDICTION"), None)
    if pred is None:
        raise LedgerError("unknown prediction record")
    sc = scored_utc or datetime.now(timezone.utc).isoformat(timespec="seconds")
    if sc < matured_utc:
        raise LedgerError("label not mature yet")
    if any(r["kind"] == "SCORE" and r["prediction_sha256"] == prediction_sha256 for r in recs):
        raise LedgerError("already scored")
    errors = {g: {t: (pred["predictions"][g][t] - labels[t]) ** 2 for t in labels if t in pred["predictions"][g]}
              for g in pred["predictions"]}
    return _append(path, {"kind": "SCORE", "prediction_sha256": prediction_sha256, "matured_utc": matured_utc,
                          "scored_utc": sc, "labels": labels, "squared_errors": errors})
