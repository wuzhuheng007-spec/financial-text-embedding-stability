"""Chunk drill on the real GPU worker with SYNTHETIC posts only (no S1 post is classified). Protocol qqq-x-10y-s1-chunks-v1.

python -m scripts.qqq_x_10y.s1_drill --dir D --template-manifest M --python <GPU venv python> --model <checkpoint> --prod-code <worktree>

Steps: 32 synthetic posts -> parent -> freeze -> two chunks of 16 -> run chunk 1 -> import -> merge (must be PARTIAL) -> start
chunk 2 and kill it 8 s after its results file opens (interruption) -> set the partial results aside -> run chunk 2 again -> import ->
import chunk 1 again (must be identical) -> a chunk manifest naming another parent (must be refused) -> a results file with
one changed answer for an imported chunk (must stop with the differing post) -> merge (must be FINAL) -> merge again (identical).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from . import s1_chunks as K
from . import s1_classify as SC

TEXTS = ["Synthetic drill post: loading up on $QQQ calls, Nasdaq breakout looks real.",
         "Synthetic drill post: QQQ is overextended, buying puts for a pullback.",
         "Synthetic drill post: QQQ closed flat today, waiting for CPI before doing anything.",
         "Synthetic drill post: sold all my QQQ this morning, expecting a correction.",
         "Synthetic drill post: QQQ holding the 50-day, still long and adding on dips.",
         "Synthetic drill post: what time does QQQ rebalance happen this quarter?",
         "Synthetic drill post: shorting QQQ into earnings, guidance will disappoint.",
         "Synthetic drill post: QQQ new all-time high, this rally has legs."]


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_worker(py, model, prod, chunk: Path, kill_after=None):
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(prod)}
    cmd = [py, "-m", "scripts.x_stance_v1.local_gpu", "work", "--model", model, "--work", str(chunk), "--results", str(K.results_of(chunk)),
           "--profile", SC.PROFILE]
    t0 = time.time()
    p = subprocess.Popen(cmd, cwd=str(prod), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if kill_after:                                   # kill once the first answer is on disk (or after kill_after seconds)
        res = K.results_of(chunk)
        opened = None
        while time.time() - t0 < kill_after and p.poll() is None:
            if res.exists() and opened is None:
                opened = time.time()
            if opened and time.time() - opened >= 8:          # eight seconds into the chunk's first answers
                break
            time.sleep(0.25)
        p.kill(); p.wait()
        lines = len(K.raw_lines(res)) if res.exists() else 0
        return {"killed_after_s": round(time.time() - t0, 1), "rc": p.returncode, "lines_on_disk_at_kill": lines}
    rc = p.wait()
    return {"rc": rc, "seconds": round(time.time() - t0, 1)}


def drill(d: Path, template: Path, py, model, prod) -> dict:
    from scripts.x_stance_v1 import config as cfgmod, provider, store
    if d.exists():
        shutil.rmtree(d)
    cfg = cfgmod.with_profile(cfgmod.load(), SC.PROFILE)
    tm = SC.template_identity(template, cfg)
    work = []
    texts = [f"{t} (variant {k})" for k in range(4) for t in TEXTS]          # 32 synthetic posts, two chunks of 16
    for i, txt in enumerate(texts):
        t = {"id": f"990000000000000{i:03d}", "createdAt": "Mon Jan 16 15:00:00 +0000 2017", "text": txt, "lang": "en",
             "author": {"id": f"drill{i}"}}
        p = provider.normalize_twitterapi_io(t, now=now(), batch="drill", mode="SYNTHETIC_DRILL")
        work.append(SC.work_line(p, cfg, tm["inference_identity"], SC.cache_key(store, tm["inference_identity"], p)))
    SC.write_parent(d, work, tm, now())
    (d / "s1_labels_reused.jsonl").write_text("", encoding="utf-8")
    log = {"parent": K.freeze(d, now()), "chunks": K.split(d, 16)}
    c1, c2 = d / "chunks" / "chunk_0001.jsonl", d / "chunks" / "chunk_0002.jsonl"
    v = K.production_validator()
    log["run_chunk_1"] = run_worker(py, model, prod, c1)
    log["import_chunk_1"] = K.import_chunk(d, c1, v)
    log["merge_after_chunk_1"] = K.merge(d, now())
    log["final_exists_after_partial_merge"] = (d / "s1_labels.jsonl").exists()
    log["interrupt_chunk_2"] = run_worker(py, model, prod, c2, kill_after=300)
    log["verify_chunk_2_after_kill"] = {k: x for k, x in K.verify(d, c2).items() if not k.startswith("_")}
    log["set_aside"] = str(K.set_aside_interrupted(c2, now()))
    log["resume_chunk_2"] = run_worker(py, model, prod, c2)
    log["import_chunk_2"] = K.import_chunk(d, c2, v)
    log["reimport_chunk_1"] = K.import_chunk(d, c1, v)["import"]
    # wrong parent: a copy of the chunk whose manifest names another parent
    bad = d / "chunks" / "chunk_9001.jsonl"; shutil.copy(c1, bad)
    m = json.loads(K.man_path(c1).read_text(encoding="utf-8")); m["parent_sha256"] = "0" * 64
    K.man_path(bad).write_text(json.dumps(m), encoding="utf-8")
    try:
        K.verify(d, bad); log["wrong_parent"] = "NOT REFUSED"
    except K.ChunkError as e:
        log["wrong_parent"] = e.code
    bad.unlink(); K.man_path(bad).unlink()
    # conflicting answer for an already imported post: change one raw output, keep the manifest consistent
    res = K.results_of(c1); keep = res.read_bytes(); keep_m = K.man_path(res).read_bytes()
    rows = K.jl(res)
    rows[0]["raw_output"] = json.dumps({"is_relevant": False, "stance": None, "evidence_text": "", "reason_short": "drill conflict"})
    res.write_text("".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
    rm = json.loads(keep_m); rm["sha256"] = K.sha_file(res); K.man_path(res).write_text(json.dumps(rm), encoding="utf-8")
    try:
        K.import_chunk(d, c1, v); log["conflict"] = "NOT REFUSED"
    except K.ChunkError as e:
        log["conflict"] = {"code": e.code, "differing_posts": e.detail["n"]}
    res.write_bytes(keep); K.man_path(res).write_bytes(keep_m)
    log["merge_final"] = K.merge(d, now())
    log["merge_again"] = K.merge(d, now())["status"]
    lab = K.jl(d / "s1_labels.jsonl")
    log["check"] = {"unique_posts": len({r["post_id"] for r in lab}), "rows": len(lab), "parent_items": len(texts),
                    "no_duplicates": len(lab) == len({r["post_id"] for r in lab}), "none_missing": {r["post_id"] for r in lab} == {w["post_id"] for w in work}}
    (d / "drill_receipt.json").write_text(json.dumps(log, indent=1, default=str) + "\n", encoding="utf-8")
    return log


def main(argv=None):
    ap = argparse.ArgumentParser()
    for k in ("--dir", "--template-manifest", "--python", "--model", "--prod-code"):
        ap.add_argument(k, required=True)
    a = ap.parse_args(argv)
    print(json.dumps(drill(Path(a.dir), Path(a.template_manifest), a.python, a.model, Path(a.prod_code)), indent=1, default=str)[:6000])


if __name__ == "__main__":
    main()
