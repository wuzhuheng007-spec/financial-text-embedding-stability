"""Chunked delivery of the one S1 classification pass (protocol qqq-x-10y-s1-chunks-v1).

  freeze   records the parent work file (s1_work.jsonl from s1_classify prepare): sha256, items, identity. Refuses to
           re-freeze a different parent.
  split    writes non-overlapping child work files chunks/chunk_NNNN.jsonl, each a contiguous run of parent lines copied
           byte for byte, with its own manifest (offload format, plus parent_sha256, chunk index and line range). The
           concatenation of the children must equal the parent, line for line.
  verify   one child against its results: the child's parent_sha256 equals the frozen parent; the child file matches its
           manifest; the results file matches its manifest; the results manifest names the child's work_sha256 and
           inference identity; every result line names a post of the child with the same text_hash and cache_key; no
           post is answered twice. All posts answered -> VERIFIED; fewer (the worker stopped) -> INCOMPLETE.
  import   a VERIFIED child -> imported/chunk_NNNN.labels.jsonl (validated by the production validator, never repaired).
           Importing the same results again is a no-op; different content for an already imported chunk stops with the
           list of differing posts.
  merge    all imported children plus the reused production labels -> s1_labels.jsonl in one atomic replace, only when
           every child is imported. Otherwise a PARTIAL progress file and receipt are written next to it and the final
           file is never touched. A final file that already exists with other content stops the merge with the diff.
Model calls are counted apart from unique posts: a line's `attempts` (the simple contract allows one retry) plus the
attempts in results set aside after an interruption (interrupted/).
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from pathlib import Path

PROTOCOL = "qqq-x-10y-s1-chunks-v1"
FORMAT = "x-stance-offload-v1"
KEYS = ("provider", "post_id", "topic_id", "target_id", "text_hash", "cache_key")


class ChunkError(RuntimeError):
    def __init__(self, code, detail=None):
        super().__init__(code if detail is None else f"{code}: {json.dumps(detail, default=str)[:2000]}")
        self.code, self.detail = code, detail


def sha_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def raw_lines(p: Path) -> list[bytes]:
    """Lines with their newline, split on b'\\n' only (posts may hold U+2028; the writer escapes them)."""
    data = p.read_bytes()
    parts = data.split(b"\n")
    out = [x + b"\n" for x in parts[:-1]]
    if parts[-1]:
        out.append(parts[-1])
    return [x for x in out if x.strip()]


def jl(p: Path) -> list[dict]:
    return [json.loads(x) for x in raw_lines(p)] if p.exists() else []


def man_path(p: Path) -> Path:
    return p.with_name(p.name + ".manifest.json")


def _atomic_write(p: Path, text: str):
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, p)


def _canon(rows: list[dict]) -> str:
    return "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in sorted(rows, key=lambda r: r["post_id"]))


def freeze(work_dir: Path, now: str) -> dict:
    wf = work_dir / "s1_work.jsonl"
    m = json.loads(man_path(wf).read_text(encoding="utf-8"))
    if m["sha256"] != sha_file(wf) or m["items"] != len(raw_lines(wf)):
        raise ChunkError("PARENT_FILE_DOES_NOT_MATCH_ITS_MANIFEST")
    rec = {"protocol": PROTOCOL, "parent_file": wf.name, "parent_sha256": m["sha256"], "items": m["items"],
           "inference_identity": m["inference_identity"], "frozen_at_utc": now}
    f = work_dir / "parent_frozen.json"
    if f.exists():
        old = json.loads(f.read_text(encoding="utf-8"))
        if old["parent_sha256"] != rec["parent_sha256"]:
            raise ChunkError("ANOTHER_PARENT_IS_ALREADY_FROZEN", {"frozen": old["parent_sha256"], "new": rec["parent_sha256"]})
        return old
    _atomic_write(f, json.dumps(rec, indent=1) + "\n")
    return rec


def split(work_dir: Path, size: int) -> list[dict]:
    fr = json.loads((work_dir / "parent_frozen.json").read_text(encoding="utf-8"))
    wf = work_dir / fr["parent_file"]
    if sha_file(wf) != fr["parent_sha256"]:
        raise ChunkError("PARENT_CHANGED_AFTER_FREEZE")
    pm = json.loads(man_path(wf).read_text(encoding="utf-8"))
    lines = raw_lines(wf)
    cd = work_dir / "chunks"
    cd.mkdir(exist_ok=True)
    out, joined = [], []
    for k, a in enumerate(range(0, len(lines), size), 1):
        part = lines[a:a + size]
        p = cd / f"chunk_{k:04d}.jsonl"
        body = b"".join(part)
        if p.exists():
            if p.read_bytes() != body:
                raise ChunkError("CHUNK_EXISTS_WITH_OTHER_CONTENT", p.name)
        else:
            p.write_bytes(body)
        m = {"format": FORMAT, "kind": "PENDING_WORK", "file": p.name, "sha256": sha_file(p), "items": len(part),
             "by_queue": {"s1_backfill": len(part)}, "inference_identity": pm["inference_identity"], "identity": pm["identity"],
             "created_at_utc": pm["created_at_utc"], "contains": "post text (private); do not commit or publish",
             "parent_sha256": fr["parent_sha256"], "chunk": k, "first_line": a, "last_line": a + len(part) - 1, "research_protocol": PROTOCOL}
        man_path(p).write_text(json.dumps(m, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        out.append({"chunk": k, "file": p.name, "sha256": m["sha256"], "items": len(part), "parent_sha256": fr["parent_sha256"]})
        joined += part
    if joined != lines:
        raise ChunkError("CHILDREN_DO_NOT_REBUILD_THE_PARENT")
    ids = [json.loads(x)["post_id"] for x in joined]
    if len(ids) != len(set(ids)):
        raise ChunkError("PARENT_HOLDS_A_POST_TWICE", [i for i, n in Counter(ids).items() if n > 1][:20])
    _atomic_write(cd / "chunks_index.json", json.dumps({"parent_sha256": fr["parent_sha256"], "chunks": out}, indent=1) + "\n")
    return out


def results_of(chunk: Path) -> Path:
    return chunk.with_name("results_" + chunk.name)


def verify(work_dir: Path, chunk: Path) -> dict:
    fr = json.loads((work_dir / "parent_frozen.json").read_text(encoding="utf-8"))
    cm = json.loads(man_path(chunk).read_text(encoding="utf-8"))
    if cm.get("parent_sha256") != fr["parent_sha256"]:
        raise ChunkError("CHUNK_PARENT_HASH_MISMATCH", {"chunk": chunk.name, "chunk_parent": cm.get("parent_sha256"), "frozen": fr["parent_sha256"]})
    if sha_file(chunk) != cm["sha256"]:
        raise ChunkError("CHUNK_FILE_DOES_NOT_MATCH_ITS_MANIFEST", chunk.name)
    res = results_of(chunk)
    if not man_path(res).exists():
        return {"chunk": chunk.name, "status": "INTERRUPTED" if res.exists() else "NOT_RUN"}
    rm = json.loads(man_path(res).read_text(encoding="utf-8"))
    bad = {k: (rm.get(k), v) for k, v in (("sha256", sha_file(res)), ("work_sha256", cm["sha256"]), ("inference_identity", cm["inference_identity"])) if rm.get(k) != v}
    if bad:
        raise ChunkError("RESULTS_DO_NOT_MATCH_THE_CHUNK", {"chunk": chunk.name, "fields": bad})
    work = {o["post_id"]: o for o in jl(chunk)}
    got, seen, mism, calls = {}, Counter(), [], 0
    for o in jl(res):
        pid = str(o.get("post_id"))
        seen[pid] += 1
        w = work.get(pid)
        if w is None:
            mism.append({"post_id": pid, "why": "NOT_IN_CHUNK"}); continue
        d = [k for k in KEYS if str(o.get(k)) != str(w.get(k))]
        if d:
            mism.append({"post_id": pid, "why": "FIELDS_DIFFER", "fields": d}); continue
        if pid in got and got[pid]["raw_output"] != o["raw_output"]:
            mism.append({"post_id": pid, "why": "CONFLICTING_RESULTS_FOR_ONE_POST"}); continue
        got[pid] = o
        calls += int(o.get("attempts") or 1)
    dup = [p for p, n in seen.items() if n > 1]
    if mism or dup:
        raise ChunkError("RESULT_LINES_REFUSED", {"chunk": chunk.name, "mismatch": mism[:50], "answered_twice": dup[:50]})
    missing = sorted(set(work) - set(got))
    return {"chunk": chunk.name, "status": "VERIFIED" if not missing else "INCOMPLETE", "items": len(work), "answered": len(got),
            "missing": len(missing), "model_calls": calls, "results_sha256": rm["sha256"], "work_sha256": cm["sha256"],
            "stopped": rm.get("stopped"), "_got": got, "_work": work}


def import_chunk(work_dir: Path, chunk: Path, validate) -> dict:
    """validate(raw_output, work_line) -> (label_class, quality_status)."""
    v = verify(work_dir, chunk)
    if v["status"] != "VERIFIED":
        return {k: x for k, x in v.items() if not k.startswith("_")}
    rows, ident = [], json.loads(man_path(chunk).read_text(encoding="utf-8"))["inference_identity"]
    for pid, o in v["_got"].items():
        lc, q = validate(o["raw_output"], v["_work"][pid])
        rows.append({"post_id": pid, "label_class": lc, "quality_status": q, "source": "S1_RUN", "chunk": chunk.name, "inference_identity": ident,
                     "text_hash": o["text_hash"], "cache_key": o["cache_key"], "attempts": int(o.get("attempts") or 1)})
    text = _canon(rows)
    d = work_dir / "imported"
    d.mkdir(exist_ok=True)
    out = d / (chunk.stem + ".labels.jsonl")
    state = "IMPORTED"
    if out.exists():
        old = {r["post_id"]: r for r in jl(out)}
        if out.read_text(encoding="utf-8") == text:
            state = "ALREADY_IMPORTED_IDENTICAL"
        else:
            diff = [{"post_id": r["post_id"], "old": {k: old.get(r["post_id"], {}).get(k) for k in ("label_class", "quality_status")},
                     "new": {k: r[k] for k in ("label_class", "quality_status")}} for r in rows if old.get(r["post_id"]) != r]
            raise ChunkError("IMPORT_CONFLICTS_WITH_EARLIER_IMPORT", {"chunk": chunk.name, "differences": diff[:50], "n": len(diff)})
    else:
        _atomic_write(out, text)
    return {**{k: x for k, x in v.items() if not k.startswith("_")}, "import": state, "labels_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def merge(work_dir: Path, now: str) -> dict:
    idx = json.loads((work_dir / "chunks" / "chunks_index.json").read_text(encoding="utf-8"))
    rows, done, missing, calls, interrupted_calls = {}, [], [], 0, 0
    for c in idx["chunks"]:
        p = work_dir / "imported" / (Path(c["file"]).stem + ".labels.jsonl")
        if not p.exists():
            missing.append(c["file"]); continue
        done.append(c["file"])
        for r in jl(p):
            if r["post_id"] in rows:
                raise ChunkError("POST_IN_TWO_CHUNKS", r["post_id"])
            rows[r["post_id"]] = r; calls += r["attempts"]
    interrupted_runs = sorted((work_dir / "chunks" / "interrupted").glob("*.jsonl")) if (work_dir / "chunks" / "interrupted").exists() else []
    for p in interrupted_runs:
        interrupted_calls += sum(int(o.get("attempts") or 1) for o in jl(p))
    reused = jl(work_dir / "s1_labels_reused.jsonl")
    clash = [r["post_id"] for r in reused if r["post_id"] in rows]
    if clash:
        raise ChunkError("REUSED_POST_ALSO_CLASSIFIED", clash[:20])
    allrows = list(rows.values()) + [{**r, "chunk": None, "attempts": 0} for r in reused]
    text = _canon(allrows)
    fr = json.loads((work_dir / "parent_frozen.json").read_text(encoding="utf-8"))
    rec = {"protocol": PROTOCOL, "at_utc": now, "parent_sha256": fr["parent_sha256"], "chunks_total": len(idx["chunks"]),
           "chunks_imported": len(done), "chunks_missing": missing, "unique_posts_labelled": len(allrows),
           "unique_posts_from_model": len(rows), "unique_posts_reused": len(reused),
           "model_calls_in_imported_results": calls, "model_calls_in_interrupted_results": interrupted_calls,
           "interrupted_runs": len(interrupted_runs),
           "interrupted_calls_note": "lower bound: answers still in the killed worker's write buffer never reached disk",
           "by_quality": dict(Counter(r["quality_status"] for r in allrows)), "by_class": dict(Counter(r["label_class"] for r in allrows)),
           "labels_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    if missing:
        rec["status"] = "PARTIAL_NOT_FINAL"
        _atomic_write(work_dir / "s1_labels_progress.jsonl", text)
        _atomic_write(work_dir / "progress_receipt.json", json.dumps(rec, indent=1) + "\n")
        return rec
    if fr["items"] != len(rows):
        raise ChunkError("PARENT_ITEMS_NOT_ALL_LABELLED", {"parent": fr["items"], "labelled": len(rows)})
    final = work_dir / "s1_labels.jsonl"
    if final.exists():
        if final.read_text(encoding="utf-8") != text:
            old = {r["post_id"]: r for r in jl(final)}
            diff = [p for p in set(old) | {r["post_id"] for r in allrows} if old.get(p) != next((r for r in allrows if r["post_id"] == p), None)]
            raise ChunkError("FINAL_LABELS_EXIST_WITH_OTHER_CONTENT", {"differing_posts": sorted(diff)[:50], "n": len(diff)})
        rec["status"] = "FINAL_ALREADY_IDENTICAL"
    else:
        _atomic_write(final, text)
        rec["status"] = "FINAL"
    _atomic_write(work_dir / "merge_receipt.json", json.dumps(rec, indent=1) + "\n")
    return rec


def set_aside_interrupted(chunk: Path, now: str) -> Path | None:
    """A results file without its manifest is an interrupted run: move it to chunks/interrupted/ (kept for the call count)."""
    res = results_of(chunk)
    if res.exists() and not man_path(res).exists():
        d = chunk.parent / "interrupted"
        d.mkdir(exist_ok=True)
        dst = d / f"{res.stem}.{now.replace(':', '')}.jsonl"
        import time
        for _ in range(40):                            # Windows: a killed worker can hold the file for a moment
            try:
                os.replace(res, dst)
                return dst
            except PermissionError:
                time.sleep(0.5)
        raise ChunkError("INTERRUPTED_RESULTS_STILL_LOCKED", res.name)
    return None


def production_validator():
    from scripts.x_stance_v1 import config as cfgmod, stance
    from . import coverage as C
    from .s1_classify import PROFILE, TOPIC, TARGET
    cfg = cfgmod.with_profile(cfgmod.load(), PROFILE)

    def v(raw, w):
        lab = stance.validate_output(raw, post={"provider": w["provider"], "post_id": w["post_id"], "author_text": w["item"]["text"]},
                                     topic_id=TOPIC, target_id=TARGET, cfg=cfg)
        return C.label_class(lab), lab["quality_status"]
    return v


def main(argv=None):
    import argparse
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ap = argparse.ArgumentParser(prog="s1_chunks")
    ap.add_argument("cmd", choices=("freeze", "split", "verify", "import", "merge", "aside"))
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--size", type=int, default=500)
    ap.add_argument("--chunk")
    a = ap.parse_args(argv)
    wd = Path(a.work_dir)
    if a.cmd == "freeze":
        r = freeze(wd, now)
    elif a.cmd == "split":
        r = split(wd, a.size)
    elif a.cmd == "verify":
        r = {k: v for k, v in verify(wd, wd / "chunks" / a.chunk).items() if not k.startswith("_")}
    elif a.cmd == "import":
        r = import_chunk(wd, wd / "chunks" / a.chunk, production_validator())
    elif a.cmd == "aside":
        r = str(set_aside_interrupted(wd / "chunks" / a.chunk, now))
    else:
        r = merge(wd, now)
    print(json.dumps(r, indent=1, default=str)[:3000])


if __name__ == "__main__":
    main()
