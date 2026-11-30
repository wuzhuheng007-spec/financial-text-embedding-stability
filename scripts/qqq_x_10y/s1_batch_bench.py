"""Batch-size throughput test of the S1 local Qwen classifier (protocol qqq-x-10y-s1-batch-bench-v1).

Same checkpoint, same production prompt and simple contract, same greedy generation parameters and the same retry
rule (one retry on a format failure) as the S1 worker; only the number of prompts per generate() call changes
(1, 2, 4). Before anything runs, the configuration built here must hash to the inference identity of the S1 work
files, so model, prompt and generation parameters are the ones S1 uses.

Posts: a fixed-seed set of already-labelled S1 posts, half from the shortest quarter and half from the longest tenth
by text length, in one fixed order used for every batch size. Each post's answer is validated with the production
import validator (label class, quality status, evidence check) and compared post by post with batch size 1 and with
the label the S1 run actually imported.

Decision rule, fixed before the run: a batch size qualifies only if
  * posts per minute >= 1.15 x batch size 1,
  * no out-of-memory and peak allocated GPU memory <= 10,000 MiB (the card has 12,227 MiB),
  * every post has the same label class, quality status and evidence-check outcome as batch size 1, and
  * no more retries or failures than batch size 1.
Output goes to its own directory; nothing is written into the S1 work directory.
PYTHONPATH=<research>;<production>; run with the GPU interpreter."""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

PROFILE_DEFAULT = "simple-v1-qwen25-3b-local-gpu"
SEED = 20261130
SPEEDUP_MIN, VRAM_MAX_MIB = 1.15, 10_000


def pick_posts(work_dir: Path, n_short: int, n_long: int) -> list[dict]:
    """Already-labelled posts from imported chunks: n_short from the shortest quarter, n_long from the longest tenth."""
    imported = {}
    for f in sorted((work_dir / "imported").glob("chunk_*.labels.jsonl")):
        for line in open(f, encoding="utf-8"):
            x = json.loads(line); imported[x["post_id"]] = x
    pool = []
    for f in sorted((work_dir / "chunks").glob("chunk_*.jsonl")):
        if not (work_dir / "imported" / (f.stem + ".labels.jsonl")).exists():
            continue
        for line in open(f, encoding="utf-8"):
            w = json.loads(line)
            if w["post_id"] in imported:
                pool.append(w)
    pool.sort(key=lambda w: (len(w["item"]["text"]), w["post_id"]))
    q, d = len(pool) // 4, len(pool) // 10
    rng = random.Random(SEED)
    short = rng.sample(pool[:q], n_short)
    long_ = rng.sample(pool[-d:], n_long)
    out = [dict(w, _len_group="SHORT", _imported=imported[w["post_id"]]) for w in short] + \
          [dict(w, _len_group="LONG", _imported=imported[w["post_id"]]) for w in long_]
    rng.shuffle(out)
    return out


class VramSampler:
    """nvidia-smi whole-card memory, sampled every 0.25 s while a configuration runs."""
    def __init__(self):
        self.peak, self._stop = 0, threading.Event()

    def _run(self):
        while not self._stop.is_set():
            try:
                v = int(subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                       capture_output=True, text=True, timeout=5).stdout.strip().splitlines()[0])
                self.peak = max(self.peak, v)
            except Exception:                                    # noqa: BLE001  a missed sample is not a result
                pass
            self._stop.wait(0.25)

    def __enter__(self):
        self.t = threading.Thread(target=self._run, daemon=True); self.t.start(); return self

    def __exit__(self, *a):
        self._stop.set(); self.t.join()


def run_config(clf, posts, b, validate, simple, max_attempts):
    """Every post through generate() in groups of b; posts whose answer needs a retry go round again (also in groups of
    b) up to the production attempt limit. Returns per-post rows and totals."""
    import torch
    rows = {p["post_id"]: dict(post_id=p["post_id"], attempts=0, errors=[], raw=None) for p in posts}
    pending, oom, peak_alloc = list(posts), False, 0
    t0 = time.monotonic()
    for attempt in range(1, max_attempts + 1):
        nxt = []
        for i in range(0, len(pending), b):
            grp = pending[i:i + b]
            try:
                res = clf.generate([p["prompt"] for p in grp])
            except torch.cuda.OutOfMemoryError:
                oom = True; torch.cuda.empty_cache()
                for p in grp:
                    rows[p["post_id"]]["errors"].append("OOM"); rows[p["post_id"]]["attempts"] = attempt
                continue
            peak_alloc = max(peak_alloc, res[0]["vram_peak_mib"])
            for p, r in zip(grp, res):
                raw = "" if r["hit_output_limit"] else r["text"]
                row = rows[p["post_id"]]; row["attempts"] = attempt; row["raw"] = raw
                if simple.needs_retry(simple.validate(raw, item=p["item"])):
                    row["errors"].append("FORMAT")
                    if attempt < max_attempts:
                        nxt.append(p)
        pending = nxt
        if not pending:
            break
    secs = max(time.monotonic() - t0, 1e-9)
    for p in posts:
        row = rows[p["post_id"]]
        raw = row["raw"] if row["raw"] is not None else ""
        lc, q = validate(raw, p)
        sv = simple.validate(raw, item=p["item"])
        row.update(label_class=lc, quality_status=q, evidence_check=("NOT_IN_TEXT" if sv["quality_status"] == "EVIDENCE_NOT_IN_TEXT" else
                                                                     "EMPTY" if sv["quality_status"] == "OK" and not sv["evidence_text"] else
                                                                     "VERBATIM" if sv["quality_status"] == "OK" else "N/A"),
                   retries=row["attempts"] - 1, failed=lc == "failure")
    return rows, dict(batch_size=b, posts=len(posts), seconds=round(secs, 2), posts_per_minute=round(60 * len(posts) / secs, 2),
                      peak_allocated_mib=peak_alloc, oom=oom, retries=sum(r["retries"] for r in rows.values()),
                      failures=sum(r["failed"] for r in rows.values()))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work-dir", type=Path, required=True)
    ap.add_argument("--model", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--profile", default=PROFILE_DEFAULT)
    ap.add_argument("--batches", default="1,2,4")
    ap.add_argument("--n-short", type=int, default=24)
    ap.add_argument("--n-long", type=int, default=24)
    a = ap.parse_args()
    from scripts.x_stance_v1 import config as cfgmod, local_gpu as LG, simple, stance
    from scripts.qqq_x_10y.s1_chunks import production_validator
    a.out.mkdir(parents=True, exist_ok=False)
    posts = pick_posts(a.work_dir, a.n_short, a.n_long)
    man = json.loads(open(next((a.work_dir / "chunks").glob("chunk_0001.jsonl.manifest.json")), encoding="utf-8").read())
    base = cfgmod.with_profile(cfgmod.load(), a.profile)
    facts = LG.checkpoint_facts(a.model)
    gpu_before = LG.gpu_facts()
    clf = LG.HFClassifier(a.model, max_new_tokens=base["classifier"]["generation"]["max_output_tokens"],
                          seed=base["classifier"]["generation"]["seed"], simple_contract=stance.is_simple(base))
    cfg = LG.candidate_config(base, facts, clf.versions, dtype="float16")
    ident = stance.identity_hash(cfg)
    if ident != man["inference_identity"]:
        raise SystemExit(f"IDENTITY_MISMATCH: bench {ident} vs S1 work {man['inference_identity']}")
    v = production_validator()
    validate = lambda raw, p: v(raw, p)
    clf.generate([posts[0]["prompt"]])                                   # warm-up, not counted
    results, per_post = [], {}
    for b in [int(x) for x in a.batches.split(",")]:
        with VramSampler() as vs:
            rows, tot = run_config(clf, posts, b, validate, simple, simple.MAX_ATTEMPTS)
        tot["peak_card_used_mib_nvidia_smi"] = vs.peak
        results.append(tot); per_post[b] = rows
        print(json.dumps(tot), flush=True)
    b1 = per_post[1]
    table, comp = [], {}
    for p in posts:
        pid = p["post_id"]; imp = p["_imported"]
        row = dict(post_id=pid, length_group=p["_len_group"], text_chars=len(p["item"]["text"]),
                   imported_label=imp["label_class"], imported_quality=imp["quality_status"])
        for b, rows in per_post.items():
            r = rows[pid]
            row.update({f"b{b}_label": r["label_class"], f"b{b}_quality": r["quality_status"], f"b{b}_evidence": r["evidence_check"],
                        f"b{b}_retries": r["retries"], f"b{b}_raw_same_as_b1": r["raw"] == b1[pid]["raw"]})
        table.append(row)
    for b, rows in per_post.items():
        same = lambda k: sum(rows[p["post_id"]][k] == b1[p["post_id"]][k] for p in posts)
        comp[b] = dict(label_same_as_b1=same("label_class"), quality_same_as_b1=same("quality_status"), evidence_same_as_b1=same("evidence_check"),
                       raw_text_same_as_b1=same("raw"),
                       label_same_as_imported=sum(rows[p["post_id"]]["label_class"] == p["_imported"]["label_class"] for p in posts),
                       quality_same_as_imported=sum(rows[p["post_id"]]["quality_status"] == p["_imported"]["quality_status"] for p in posts),
                       of=len(posts))
    base_t = next(r for r in results if r["batch_size"] == 1)
    verdict = {}
    for r in results:
        b = r["batch_size"]; c = comp[b]
        checks = dict(speedup=round(r["posts_per_minute"] / base_t["posts_per_minute"], 3),
                      speedup_ok=r["posts_per_minute"] >= SPEEDUP_MIN * base_t["posts_per_minute"],
                      vram_ok=(not r["oom"]) and r["peak_allocated_mib"] <= VRAM_MAX_MIB,
                      consistent=c["label_same_as_b1"] == c["quality_same_as_b1"] == c["evidence_same_as_b1"] == c["of"],
                      no_more_retries_or_failures=r["retries"] <= base_t["retries"] and r["failures"] <= base_t["failures"])
        checks["qualifies"] = b != 1 and checks["speedup_ok"] and checks["vram_ok"] and checks["consistent"] and checks["no_more_retries_or_failures"]
        verdict[b] = checks
    q = [b for b, c in verdict.items() if c["qualifies"]]
    best = max(q, key=lambda b: next(r["posts_per_minute"] for r in results if r["batch_size"] == b)) if q else 1
    summary = dict(protocol="qqq-x-10y-s1-batch-bench-v1", inference_identity=ident, profile=a.profile, seed=SEED,
                   posts=dict(n=len(posts), short=a.n_short, long=a.n_long,
                              chars_short_max=max(len(p["item"]["text"]) for p in posts if p["_len_group"] == "SHORT"),
                              chars_long_min=min(len(p["item"]["text"]) for p in posts if p["_len_group"] == "LONG")),
                   gpu_before=gpu_before, gpu_after=LG.gpu_facts(), libraries=clf.versions, load_seconds=clf.load_seconds,
                   rule=dict(speedup_min=SPEEDUP_MIN, vram_max_mib=VRAM_MAX_MIB, consistency="label, quality and evidence check identical to batch 1 for every post"),
                   configs=results, comparison=comp, verdict=verdict, chosen_batch_size=best)
    (a.out / "bench_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    with open(a.out / "bench_per_post_private.jsonl", "w", encoding="utf-8") as f:
        for r in table:
            f.write(json.dumps(r) + "\n")
    print(json.dumps(dict(configs=results, comparison=comp, verdict=verdict, chosen_batch_size=best), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
