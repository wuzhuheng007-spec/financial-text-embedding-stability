"""Run the surprise experiment (protocol qqq-x-10y-surprise-v1) on the S1 snapshot and one S1 label file. Every output is
private (real statistics): per-day rows, the frozen model record, Brier tables and a receipt of input hashes.

Labels: a FINAL file (merge_receipt.json FINAL, hash match) gives the FORMAL and COVER80 tables; a progress file
(progress_receipt.json PARTIAL_NOT_FINAL, hash match) gives an INTERIM run of both, marked as such.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

from . import probe_summary as PS
from . import s1_returns as RT
from . import s1_signal as G
from . import surprise_exp as X
from .build_s1 import ledger


def sha(p: Path) -> str:
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def labels_of(path: Path, identity: str) -> tuple[dict, str]:
    rec_final, rec_prog = path.with_name("merge_receipt.json"), path.with_name("progress_receipt.json")
    h = sha(path)
    if rec_final.exists() and json.loads(rec_final.read_text(encoding="utf-8")).get("labels_sha256") == h:
        state = json.loads(rec_final.read_text(encoding="utf-8"))["status"]
        if state not in ("FINAL", "FINAL_ALREADY_IDENTICAL"):
            raise SystemExit("merge receipt is not FINAL")
        state = "FINAL"
    elif rec_prog.exists() and json.loads(rec_prog.read_text(encoding="utf-8")).get("labels_sha256") == h:
        state = "INTERIM"
    else:
        raise SystemExit("labels do not match a merge or progress receipt")
    out = {}
    for line in path.open(encoding="utf-8"):
        r = json.loads(line)
        if r.get("inference_identity") not in (None, identity):
            raise SystemExit("unexpected inference identity")
        out[r["post_id"]] = r["label_class"]
    return out, state


def blind_counts(work: Path, labels: dict) -> dict:
    """Human bearish -> model class from the S1 blind sheets; a row counts only when its human label is final (both
    reviewers agree, or adjudicated). With one reviewer filled the counts are that reviewer's, marked as such."""
    rd = lambda n: {r["blind_id"]: (r.get("label") or r.get("adjudicated") or "").strip().lower()
                    for r in csv.DictReader(open(work / n, encoding="utf-8-sig"))} if (work / n).exists() else {}
    key = {r["blind_id"]: r["post_id"] for r in csv.DictReader(open(work / "s1_blind_key_private.csv", encoding="utf-8-sig"))}
    r1, r2, adj = rd("s1_blind_sheet_reviewer_1_private.csv"), rd("s1_blind_sheet_reviewer_2_private.csv"), rd("s1_blind_adjudication_private.csv")
    filled = [n for n, r in (("reviewer_1", r1), ("reviewer_2", r2)) if any(r.values())]
    human = {}
    for b in key:
        a1, a2 = r1.get(b) or None, r2.get(b) or None
        if len(filled) == 2:
            human[b] = a1 if a1 and a1 == a2 else (adj.get(b) or None) if a1 and a2 else None
        elif len(filled) == 1:
            human[b] = a1 or a2
    bear = [b for b, v in human.items() if v == "bearish"]
    c = Counter({"bullish": "bull", "neutral": "neutral", "failure": "failure"}.get(labels.get(key[b]), "other" if key[b] in labels else "unlabelled")
                for b in bear)
    return {"sheets_filled": filled, "mode": "TWO_REVIEWERS" if len(filled) == 2 else "SINGLE_REVIEWER" if filled else "NOT_REVIEWED",
            "rows": len(key), "human_final": sum(v is not None for v in human.values()), "human_bearish": len(bear),
            "model_on_human_bearish": dict(c), "model_bearish_on_human_bearish": sum(labels.get(key[b]) == "bearish" for b in bear)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    for k in ("--plan", "--out", "--labels", "--identity", "--regimes", "--work", "--private"):
        ap.add_argument(k, required=True)
    a = ap.parse_args(argv)
    prv = Path(a.private); prv.mkdir(parents=True, exist_ok=True)
    units = json.loads(Path(a.plan).read_text(encoding="utf-8"))
    ust, _ = ledger(Path(a.out))
    sets = PS.load_sets(units, Path(a.out), ust)
    labels, state = labels_of(Path(a.labels), a.identity)
    att = G.Attributor(date(2016, 11, 1), date(2026, 12, 31))
    _, _, sig = G.funnel(units, sets, ust, att, labels, first="2016-12", last="2026-11")
    dates, opn, cls, phase, ep = RT.load_regimes(a.regimes)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=Path(__file__).parent).stdout.strip()
    receipt = {"protocol": X.PROTOCOL, "run_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "code_commit": commit,
               "labels_state": state, "inputs_sha256": {"plan": sha(Path(a.plan)), "labels": sha(Path(a.labels)), "regimes": sha(Path(a.regimes)),
                                                       "ledger": sha(Path(a.out) / "probe_ledger.sqlite3")},
               "signal_days": len(sig), "status": dict(Counter(r["status"] for r in sig)), "tiers": {}}
    for tier in ("FORMAL", "COVER80"):
        days = X.tier_rows(sig, tier)
        rows, drop = X.dataset(dates, opn, cls, phase, ep, days)
        t = {"eligible_days": len(days), "dropped": drop, "rows": len(rows), "by_split": dict(Counter(r["split"] for r in rows))}
        if sum(r["split"] == "DEV" for r in rows) >= 30:
            rec = X.models(rows)
            res = X.evaluate(rows, rec, dates)
            (prv / f"model_{tier.lower()}.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
            (prv / f"results_{tier.lower()}.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
            with open(prv / f"days_{tier.lower()}_private.csv", "w", newline="", encoding="utf-8") as f:
                keys = ["day", "split", "phase", "episode", "B", "S", "s", "surprise", "n_prior", "mom", "r", "y", "bucket"]
                w = csv.writer(f); w.writerow(keys + ["p_CONST", "p_A", "p_B", "p_C"])
                for r in rows:
                    w.writerow([r[k] for k in keys] + [r["p"][m] for m in ("CONST", "A", "B", "C")])
            t["model_sha256"] = rec["sha256"]
        else:
            t["model"] = "NOT_FITTED: fewer than 30 DEV rows"
        receipt["tiers"][tier] = t
    receipt["blind_review"] = blind_counts(Path(a.work), labels)
    (prv / "receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print(json.dumps({k: receipt[k] for k in ("labels_state", "signal_days", "status", "tiers")}, indent=1))


if __name__ == "__main__":
    main()
