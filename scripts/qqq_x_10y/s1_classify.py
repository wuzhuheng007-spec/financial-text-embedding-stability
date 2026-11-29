"""One classification pass for the S1 posts, shared by the main sample and the ENGAGED tier (protocol qqq-x-10y-s1-classify-v1).

The model, prompt and validator are the production ones (x_stance_v1, simple contract "x-stance-simple-v1-20261123",
profile simple-v1-qwen25-3b-local-gpu, Qwen2.5-3B-Instruct at a pinned revision); this module imports that code read-only
(its worktree root goes on PYTHONPATH next to this one; both `scripts` folders are namespace packages) and changes nothing
in production. The production identity is taken from a production work manifest and the GPU worker refuses to run unless
the loaded checkpoint, template, libraries and parameters give exactly that identity.

  prepare  every main-sample post on the fetched S1 pages (COMPLETE or TRUNCATED units), deduplicated by post id, normalised
           with the production normaliser (author_text, text_hash). A post reuses a production QQQ label when the post id,
           the content version (text_hash) and the inference identity all match; every other post goes into ONE work file
           in the production offload format, in a fixed hash order. The model sees only the target name and the post text:
           no likes, followers, tier membership, author, date or return (checked per item before writing).
  collect  the worker's results, validated by the production validator (never repaired), merged with the reused labels into
           one label file {post_id: label_class}. Both tiers read this one file; each recomputes its own author votes.
  blind    the human blind-review pack, drawn before any S1 label is read: strata era x market phase x engagement (ENGAGED /
           LOW = below both thresholds), a fixed number per stratum by hash order; the sheet shows only a blind id and the
           text, with empty columns for two reviewers and an adjudicated label. The key stays private.
  score    after the sheet comes back: per stratum, reviewer agreement and model-vs-adjudicated agreement; counts only.

python -m scripts.qqq_x_10y.s1_classify prepare --plan P --out O --store-export E --template-manifest M --work-dir D
python -m scripts.qqq_x_10y.s1_classify collect --work-dir D --results R --store-export E
python -m scripts.qqq_x_10y.s1_classify blind --plan P --out O --regimes G --work-dir D --public PUB
python -m scripts.qqq_x_10y.s1_classify score --work-dir D --sheet S --labels L --public PUB
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

from . import coverage as C
from . import probe_summary as PS
from . import s1_signal as G

PROTOCOL = "qqq-x-10y-s1-classify-v1"
PROFILE = "simple-v1-qwen25-3b-local-gpu"
TOPIC, TARGET = "qqq", "QQQ"
ORDER_SEED = "qqq-x-10y-s1-classify-order-v1|"
BLIND_SEED = "qqq-x-10y-s1-blind-v1|"
BLIND_PER_STRATUM = 8
ERAS = PS.ERAS
PHASES = ("NARROW", "DRAWDOWN", "REBOUND", "OTHER")
ITEM_FIELDS = {"item_id", "target", "title", "text"}
DIRECTIONS = ("bullish", "bearish", "neutral")
REVIEW_CLASSES = ("bullish", "bearish", "neutral", "irrelevant", "cannot_tell")


def _h(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _prod():
    from scripts.x_stance_v1 import config as cfgmod, offload, provider, stance, store   # production code, read-only
    return cfgmod, offload, provider, stance, store


def s1_posts(units, out: Path, ust) -> dict:
    """{post_id: tweet} over the MAIN set of every COMPLETE or TRUNCATED unit; the first unit in plan order wins."""
    sets = PS.load_sets(units, out, ust)
    posts = {}
    for u in units:
        if ust.get(u["unit_id"], ("",))[0] in ("COMPLETE", "TRUNCATED") and sets.get(u["unit_id"]):
            for i, t in sets[u["unit_id"]]["MAIN"].items():
                posts.setdefault(i, t)
    return posts


def _jsonl(p: Path):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").split("\n") if x.strip()] if p.exists() else []


def prepare(plan: Path, out: Path, export: Path, template: Path, work_dir: Path, now: str | None = None) -> dict:
    from .build_s1 import ledger
    cfgmod, offload, provider, stance, store = _prod()
    units = json.loads(plan.read_text(encoding="utf-8"))
    ust, _ = ledger(out)
    tw = s1_posts(units, out, ust)
    now = now or store.utcnow()
    cfg = cfgmod.with_profile(cfgmod.load(), PROFILE)
    tm = json.loads(template.read_text(encoding="utf-8"))
    ident = tm["inference_identity"]
    if tm["identity"].get("prompt_version") != cfg["classifier"]["prompt_version"] or tm["identity"].get("prompt_sha256") != stance.prompt_hash(cfg["classifier"]["prompt_version"]):
        raise SystemExit("template manifest is not the production profile's prompt")
    prod_posts = {r["post_id"]: r for r in _jsonl(export / "posts_qqq.jsonl")}
    prod_labels = defaultdict(list)
    for r in _jsonl(export / "labels_qqq.jsonl"):
        if r["topic_id"] == TOPIC and r["target_id"] == TARGET:
            prod_labels[r["post_id"]].append(r)
    reuse, work, why = [], [], Counter()
    for pid, t in tw.items():
        p = provider.normalize_twitterapi_io(t, now=now, batch="s1-backfill", mode="RETROSPECTIVE_VISIBLE_NOW")
        if not (p["author_text"] or "").strip():
            why["no_author_text"] += 1; continue
        same = [r for r in prod_labels.get(pid, []) if r["inference_identity"] == ident]
        pp = prod_posts.get(pid)
        if same and pp and pp["text_hash"] == p["text_hash"]:
            r = sorted(same, key=lambda r: r["label_written_at_utc"] or "")[-1]
            reuse.append({"post_id": pid, "label_class": C.label_class(r), "quality_status": r["quality_status"], "source": "PRODUCTION_REUSE",
                          "inference_identity": ident, "text_hash": p["text_hash"]})
            why["reused_same_id_text_identity"] += 1; continue
        if prod_labels.get(pid):
            why["production_label_other_identity" if not same else "production_label_text_version_differs"] += 1
        r = {**p, "topic_id": TOPIC, "target_id": TARGET}
        item = stance.item_of(cfg, r)
        prompt = stance.fill_prompt(cfg, r)
        assert set(item) == ITEM_FIELDS and item["text"] == p["author_text"] and prompt == stance.simple.fill(item), pid
        key = store.sha("|".join([ident, p["text_hash"], str(pid), TOPIC, TARGET, str(p["kind"]), str(p["parent_available"])]))
        work.append({"provider": p["provider"], "post_id": pid, "topic_id": TOPIC, "target_id": TARGET, "queue": "s1_backfill",
                     "sample_day": None, "text_hash": p["text_hash"], "kind": p["kind"], "parent_available": p["parent_available"],
                     "member_of": [], "cache_key": key, "prompt": prompt, "item": item})
    work.sort(key=lambda o: _h(ORDER_SEED + o["post_id"]))
    work_dir.mkdir(parents=True, exist_ok=True)
    wf = work_dir / "s1_work.jsonl"
    if wf.exists():
        raise SystemExit(f"{wf} exists: classification runs once; remove it deliberately to rebuild")
    with open(wf, "w", encoding="utf-8", newline="\n") as f:
        for o in work:
            f.write(offload._line(o))
    man = {"format": offload.FORMAT, "kind": "PENDING_WORK", "created_at_utc": now, "file": wf.name, "sha256": offload._sha_file(wf),
           "items": len(work), "by_queue": {"s1_backfill": len(work)}, "inference_identity": ident, "identity": tm["identity"],
           "contains": "post text (private); do not commit or publish", "research_protocol": PROTOCOL,
           "model_input": "target name and post text only (simple contract item: item_id, target, title='', text)"}
    offload._manifest_path(wf).write_text(json.dumps(man, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    with open(work_dir / "s1_labels_reused.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for r in reuse:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    rec = {"protocol": PROTOCOL, "prepared_at_utc": now, "s1_main_posts": len(tw), "work_items": len(work), "reused": len(reuse),
           "reasons": dict(why), "inference_identity": ident, "profile": PROFILE, "work_sha256": man["sha256"],
           "units_used": dict(Counter(ust.get(u["unit_id"], ("NOT_RUN",))[0] for u in units))}
    (work_dir / "prepare_receipt.json").write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")
    return rec


def collect(work_dir: Path, results: Path, export: Path) -> dict:
    cfgmod, offload, provider, stance, store = _prod()
    cfg = cfgmod.with_profile(cfgmod.load(), PROFILE)
    wf = work_dir / "s1_work.jsonl"
    man = json.loads(offload._manifest_path(wf).read_text(encoding="utf-8"))
    rman = json.loads(offload._manifest_path(results).read_text(encoding="utf-8"))
    if rman.get("sha256") != offload._sha_file(results) or rman.get("inference_identity") != man["inference_identity"]:
        raise SystemExit("results file does not match its manifest or the work identity")
    work = {o["post_id"]: o for o in map(json.loads, offload._lines(wf))}
    labs, q = {}, Counter()
    for o in map(json.loads, offload._lines(results)):
        w = work.get(str(o["post_id"]))
        if w is None or o["text_hash"] != w["text_hash"] or o["cache_key"] != w["cache_key"]:
            q["REJECTED_NOT_IN_WORK"] += 1; continue
        post = {"provider": w["provider"], "post_id": w["post_id"], "author_text": w["item"]["text"]}
        lab = stance.validate_output(o["raw_output"], post=post, topic_id=TOPIC, target_id=TARGET, cfg=cfg)
        lc = C.label_class(lab)
        labs[w["post_id"]] = {"post_id": w["post_id"], "label_class": lc, "quality_status": lab["quality_status"], "source": "S1_RUN",
                              "inference_identity": man["inference_identity"], "text_hash": w["text_hash"]}
        q[lab["quality_status"]] += 1
    for r in _jsonl(work_dir / "s1_labels_reused.jsonl"):
        labs.setdefault(r["post_id"], r)
    with open(work_dir / "s1_labels.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for r in labs.values():
            f.write(json.dumps(r, sort_keys=True) + "\n")
    rec = {"protocol": PROTOCOL, "work_items": len(work), "results_lines": sum(q.values()), "by_quality": dict(q),
           "labels_total": len(labs), "not_returned": len(set(work) - set(labs)),
           "by_class": dict(Counter(r["label_class"] for r in labs.values())), "by_source": dict(Counter(r["source"] for r in labs.values()))}
    (work_dir / "collect_receipt.json").write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")
    return rec


def load_labels(path: Path) -> dict:
    return {r["post_id"]: r["label_class"] for r in _jsonl(path)}


def era_of(y: str) -> str | None:
    return next((n for n, a, b in ERAS if a <= y <= b), None)


def blind(plan: Path, out: Path, regimes: Path, work_dir: Path, public: Path, per=BLIND_PER_STRATUM) -> dict:
    from .build_s1 import ledger
    from scripts.x_stance_v1 import provider
    units = json.loads(plan.read_text(encoding="utf-8"))
    ust, _ = ledger(out)
    tw = s1_posts(units, out, ust)
    att = G.Attributor(date(2016, 11, 1), date(2026, 12, 31))
    ph = {r["date"]: r["phase"] for r in csv.DictReader(open(regimes, encoding="utf-8"))}
    pool = defaultdict(list)
    for pid, t in tw.items():
        sd = att.assign(PS.created(t))["signal_day"]
        e, p = era_of(sd.isoformat()[:4]) if sd else None, ph.get(sd.isoformat()) if sd else None
        if e and p in PHASES:
            pool[(e, p, "ENGAGED" if G.engagement(t)["engaged"] else "LOW")].append((pid, sd.isoformat(), t))
    sheet, key, strata = [], [], []
    for e, _, _ in ERAS:
        for p in PHASES:
            for g in ("ENGAGED", "LOW"):
                c = sorted(pool.get((e, p, g), []), key=lambda x: _h(BLIND_SEED + x[0]))
                take = c[:per]
                strata.append({"era": e, "phase": p, "engagement": g, "pool_posts": len(c), "drawn": len(take), "shortfall": per - len(take)})
                for pid, sd, t in take:
                    txt = provider.normalize_twitterapi_io(t, now="", batch="", mode="")["author_text"]
                    key.append({"blind_id": None, "post_id": pid, "era": e, "phase": p, "engagement": g, "signal_day": sd, "_t": txt})
    key.sort(key=lambda r: _h(BLIND_SEED + "sheet|" + r["post_id"]))          # sheet order mixes strata
    for n, r in enumerate(key, 1):
        r["blind_id"] = f"B{n:04d}"
        sheet.append({"blind_id": r["blind_id"], "text": r.pop("_t"), "reviewer_1": "", "reviewer_2": "", "adjudicated": "", "note": ""})
    work_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in (("s1_blind_sheet_private.csv", sheet), ("s1_blind_key_private.csv", key)):
        if (work_dir / name).exists():
            raise SystemExit(f"{name} exists: the pack is drawn once")
        with open(work_dir / name, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    (work_dir / "s1_blind_instructions.txt").write_text(
        "Each reviewer labels every row alone, without seeing the other reviewer, the model, the author, the date or any count.\n"
        f"Allowed labels: {', '.join(REVIEW_CLASSES)}. Question: what direction does the text express about QQQ (the Nasdaq-100 ETF)?\n"
        "bullish = expects or positions for a rise; bearish = expects or positions for a fall; neutral = about QQQ but no direction;\n"
        "irrelevant = not about QQQ; cannot_tell = about QQQ but the direction cannot be decided from the text alone.\n"
        "After both have finished, disagreements are settled together into 'adjudicated'.\n", encoding="utf-8")
    public.mkdir(parents=True, exist_ok=True)
    with open(public / "s1_blind_review_strata.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(strata[0].keys())); w.writeheader(); w.writerows(strata)
    return {"drawn": len(key), "strata": len(strata), "strata_short": sum(s["shortfall"] > 0 for s in strata)}


def _kappa(a, b):
    n = len(a)
    if not n:
        return None
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / n / n
    return None if pe == 1 else (po - pe) / (1 - pe)


def score(work_dir: Path, sheet: Path, labels: Path | None, public: Path) -> list[dict]:
    """Public review table: counts and agreement only (no text, no ids)."""
    key = {r["blind_id"]: r for r in csv.DictReader(open(work_dir / "s1_blind_key_private.csv", encoding="utf-8-sig"))}
    sh = {r["blind_id"]: r for r in csv.DictReader(open(sheet, encoding="utf-8-sig"))}
    model = load_labels(labels) if labels else {}
    by = defaultdict(list)
    for b, k in key.items():
        r = sh.get(b, {})
        by[(k["era"], k["phase"], k["engagement"])].append((r.get("reviewer_1", "").strip(), r.get("reviewer_2", "").strip(),
                                                            r.get("adjudicated", "").strip(), model.get(k["post_id"])))
    rows = []
    for (e, p, g), xs in sorted(by.items()) + [(("ALL", "ALL", "ALL"), [x for v in by.values() for x in v])]:
        both = [(a, b) for a, b, _, _ in xs if a in REVIEW_CLASSES and b in REVIEW_CLASSES]
        adj = [(c, m) for _, _, c, m in xs if c in REVIEW_CLASSES and m]
        dirn = [(c, m) for c, m in adj if c in ("bullish", "bearish")]
        rows.append({"era": e, "phase": p, "engagement": g, "drawn": len(xs), "double_reviewed": len(both),
                     "reviewer_agreement": round(sum(a == b for a, b in both) / len(both), 3) if both else None,
                     "reviewer_kappa": round(_kappa(*zip(*both)), 3) if len(both) > 1 and _kappa(*zip(*both)) is not None else None,
                     "adjudicated_with_model_label": len(adj),
                     "model_agrees_with_adjudicated": round(sum(c == m for c, m in adj) / len(adj), 3) if adj else None,
                     "adjudicated_directional": len(dirn),
                     "model_direction_flipped": sum((c, m) in (("bullish", "bearish"), ("bearish", "bullish")) for c, m in dirn),
                     "status": "DONE" if both and adj else "NOT DONE - needs two human reviewers" if not both else "NOT DONE - model labels pending"})
    public.mkdir(parents=True, exist_ok=True)
    with open(public / "s1_classifier_review.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(prog="s1_classify")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("prepare")
    for k in ("--plan", "--out", "--store-export", "--template-manifest", "--work-dir"):
        s.add_argument(k, required=True)
    s = sub.add_parser("collect")
    for k in ("--work-dir", "--results", "--store-export"):
        s.add_argument(k, required=True)
    s = sub.add_parser("blind")
    for k in ("--plan", "--out", "--regimes", "--work-dir", "--public"):
        s.add_argument(k, required=True)
    s = sub.add_parser("score")
    for k in ("--work-dir", "--sheet", "--public"):
        s.add_argument(k, required=True)
    s.add_argument("--labels")
    a = ap.parse_args(argv)
    if a.cmd == "prepare":
        r = prepare(Path(a.plan), Path(a.out), Path(a.store_export), Path(a.template_manifest), Path(a.work_dir))
    elif a.cmd == "collect":
        r = collect(Path(a.work_dir), Path(a.results), Path(a.store_export))
    elif a.cmd == "blind":
        r = blind(Path(a.plan), Path(a.out), Path(a.regimes), Path(a.work_dir), Path(a.public))
    else:
        r = score(Path(a.work_dir), Path(a.sheet), Path(a.labels) if a.labels else None, Path(a.public))
    print(json.dumps(r, indent=1, default=str)[:4000])


if __name__ == "__main__":
    main()
