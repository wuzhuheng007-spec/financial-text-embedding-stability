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
python -m scripts.qqq_x_10y.s1_classify score --work-dir D --sheet-1 S1 --sheet-2 S2 [--adjudication A] --labels L --public PUB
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


def s1_posts(units, out: Path, ust, sources: dict | None = None) -> dict:
    """{post_id: tweet} over the MAIN set of every COMPLETE or TRUNCATED unit; the first unit in plan order wins.
    sources (optional, filled in place): {post_id: set of unit statuses the post was found under}."""
    sets = PS.load_sets(units, out, ust)
    posts = {}
    for u in units:
        st = ust.get(u["unit_id"], ("",))[0]
        if st in ("COMPLETE", "TRUNCATED") and sets.get(u["unit_id"]):
            for i, t in sets[u["unit_id"]]["MAIN"].items():
                posts.setdefault(i, t)
                if sources is not None:
                    sources.setdefault(i, set()).add(st)
    return posts


def cache_key(store, ident: str, p: dict) -> str:
    """The production cache key (stance.cache_key) for the QQQ pair: identity, content version and what the model is shown."""
    return store.sha("|".join([ident, p["text_hash"], str(p["post_id"]), TOPIC, TARGET, str(p.get("kind")), str(p.get("parent_available"))]))


def _jsonl(p: Path):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").split("\n") if x.strip()] if p.exists() else []


def work_line(p: dict, cfg: dict, ident: str, key: str) -> dict:
    """One line of the offload work file for a normalised post; the model sees the item only (target name and text)."""
    from scripts.x_stance_v1 import stance
    r = {**p, "topic_id": TOPIC, "target_id": TARGET}
    item = stance.item_of(cfg, r)
    prompt = stance.fill_prompt(cfg, r)
    assert set(item) == ITEM_FIELDS and item["text"] == p["author_text"] and prompt == stance.simple.fill(item), p["post_id"]
    return {"provider": p["provider"], "post_id": p["post_id"], "topic_id": TOPIC, "target_id": TARGET, "queue": "s1_backfill",
            "sample_day": None, "text_hash": p["text_hash"], "kind": p["kind"], "parent_available": p["parent_available"],
            "member_of": [], "cache_key": key, "prompt": prompt, "item": item}


def write_parent(work_dir: Path, work: list[dict], tm: dict, now: str) -> dict:
    """The parent work file in the production offload format, in a fixed hash order, with its manifest."""
    from scripts.x_stance_v1 import offload
    work.sort(key=lambda o: _h(ORDER_SEED + o["post_id"]))
    work_dir.mkdir(parents=True, exist_ok=True)
    wf = work_dir / "s1_work.jsonl"
    if wf.exists():
        raise SystemExit(f"{wf} exists: classification runs once; remove it deliberately to rebuild")
    with open(wf, "w", encoding="utf-8", newline="\n") as f:
        for o in work:
            f.write(offload._line(o))
    man = {"format": offload.FORMAT, "kind": "PENDING_WORK", "created_at_utc": now, "file": wf.name, "sha256": offload._sha_file(wf),
           "items": len(work), "by_queue": {"s1_backfill": len(work)}, "inference_identity": tm["inference_identity"], "identity": tm["identity"],
           "contains": "post text (private); do not commit or publish", "research_protocol": PROTOCOL,
           "model_input": "target name and post text only (simple contract item: item_id, target, title='', text)"}
    offload._manifest_path(wf).write_text(json.dumps(man, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return man


def template_identity(template: Path, cfg: dict) -> dict:
    from scripts.x_stance_v1 import stance
    tm = json.loads(template.read_text(encoding="utf-8"))
    if tm["identity"].get("prompt_version") != cfg["classifier"]["prompt_version"] or tm["identity"].get("prompt_sha256") != stance.prompt_hash(cfg["classifier"]["prompt_version"]):
        raise SystemExit("template manifest is not the production profile's prompt")
    return tm


def prepare(plan: Path, out: Path, export: Path, template: Path, work_dir: Path, now: str | None = None) -> dict:
    from .build_s1 import ledger
    cfgmod, offload, provider, stance, store = _prod()
    units = json.loads(plan.read_text(encoding="utf-8"))
    ust, _ = ledger(out)
    src = {}
    tw = s1_posts(units, out, ust, src)
    now = now or store.utcnow()
    cfg = cfgmod.with_profile(cfgmod.load(), PROFILE)
    tm = template_identity(template, cfg)
    ident = tm["inference_identity"]
    prod_posts = {r["post_id"]: r for r in _jsonl(export / "posts_qqq.jsonl")}
    prod_labels = defaultdict(list)
    for r in _jsonl(export / "labels_qqq.jsonl"):
        if r["topic_id"] == TOPIC and r["target_id"] == TARGET:
            prod_labels[r["post_id"]].append(r)
    reuse, work, why, no_text, srcrows = [], [], Counter(), [], []
    for pid, t in tw.items():
        p = provider.normalize_twitterapi_io(t, now=now, batch="s1-backfill", mode="RETROSPECTIVE_VISIBLE_NOW")
        sts = src.get(pid, set())
        srcrows.append({"post_id": pid, "found_under": sorted(sts), "only_on_truncated_pages": sts == {"TRUNCATED"}})
        if not (p["author_text"] or "").strip():
            why["no_author_text"] += 1; no_text.append(pid); continue
        key = cache_key(store, ident, p)
        same = [r for r in prod_labels.get(pid, []) if r["inference_identity"] == ident]
        pp = prod_posts.get(pid)
        cand = [r for r in same if pp and pp["text_hash"] == p["text_hash"]]
        hit = [r for r in cand if r["cache_key"] == key]
        why["same_id_text_identity"] += bool(cand); why["cache_key_match"] += bool(hit)
        if hit:
            r = sorted(hit, key=lambda r: r["label_written_at_utc"] or "")[-1]
            reuse.append({"post_id": pid, "label_class": C.label_class(r), "quality_status": r["quality_status"], "source": "PRODUCTION_REUSE",
                          "inference_identity": ident, "text_hash": p["text_hash"], "cache_key": key})
            why["reused_id_text_identity_cache_key_match"] += 1; continue
        if prod_labels.get(pid):
            why["production_label_other_identity" if not same else "production_label_text_version_differs" if not cand
                else "production_label_cache_key_differs"] += 1
        work.append(work_line(p, cfg, ident, key))
    man = write_parent(work_dir, work, tm, now)
    with open(work_dir / "s1_labels_reused.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for r in reuse:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    with open(work_dir / "s1_post_sources.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for r in srcrows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    rc = Counter(r["label_class"] for r in reuse)
    rec = {"protocol": PROTOCOL, "prepared_at_utc": now, "s1_main_posts": len(tw), "candidates": len(tw), "missing_text": len(no_text),
           "work_items": len(work), "pending_inference": len(work), "reused": len(reuse),
           "same_id_text_identity": why["same_id_text_identity"], "cache_key_match": why["cache_key_match"],
           "reused_classification_failed": sum(rc[k] for k in ("failure",)), "reused_by_class": dict(rc),
           "posts_only_on_truncated_pages": sum(r["only_on_truncated_pages"] for r in srcrows),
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
                strata.append({"era": e, "phase": p, "engagement": g, "pool_posts": len(c), "planned": per, "drawn": len(take), "shortfall": per - len(take)})
                for pid, sd, t in take:
                    txt = provider.normalize_twitterapi_io(t, now="", batch="", mode="")["author_text"]
                    key.append({"blind_id": None, "post_id": pid, "era": e, "phase": p, "engagement": g, "signal_day": sd, "_t": txt})
    key.sort(key=lambda r: _h(BLIND_SEED + "sheet|" + r["post_id"]))          # sheet order mixes strata
    for n, r in enumerate(key, 1):
        r["blind_id"] = f"B{n:04d}"
        sheet.append({"blind_id": r["blind_id"], "text": r.pop("_t"), "label": "", "note": ""})
    adj = [{"blind_id": s["blind_id"], "text": s["text"], "adjudicated": "", "note": ""} for s in sheet]
    work_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in (("s1_blind_sheet_reviewer_1_private.csv", sheet), ("s1_blind_sheet_reviewer_2_private.csv", sheet),
                       ("s1_blind_adjudication_private.csv", adj), ("s1_blind_key_private.csv", key), ("s1_blind_strata_private.csv", strata)):
        if (work_dir / name).exists():
            raise SystemExit(f"{name} exists: the pack is drawn once")
        with open(work_dir / name, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    (work_dir / "s1_blind_instructions.txt").write_text(
        "Each reviewer labels every row alone, without seeing the other reviewer, the model, the author, the date or any count.\n"
        f"Allowed labels: {', '.join(REVIEW_CLASSES)}. Question: what direction does the text express about QQQ (the Nasdaq-100 ETF)?\n"
        "bullish = expects or positions for a rise; bearish = expects or positions for a fall; neutral = about QQQ but no direction;\n"
        "irrelevant = not about QQQ; cannot_tell = about QQQ but the direction cannot be decided from the text alone.\n"
        "Reviewer 1 fills s1_blind_sheet_reviewer_1_private.csv and reviewer 2 fills s1_blind_sheet_reviewer_2_private.csv, each in\n"
        "their own copy (column 'label'). Only after both have finished are disagreements settled together in\n"
        "s1_blind_adjudication_private.csv (column 'adjudicated'); rows where both agree need no adjudication.\n", encoding="utf-8")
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


MODEL_CLASSES = REVIEW_CLASSES + ("failure", "unlabelled")


def _csv(p):
    return list(csv.DictReader(open(p, encoding="utf-8-sig"))) if p and Path(p).exists() else []


def score_rows(key: list[dict], strata: list[dict], r1: dict, r2: dict, adj: dict, model: dict):
    """key: blind key rows; strata: pool sizes; r1/r2: {blind_id: label} from the two independent copies; adj:
    {blind_id: adjudicated}; model: {post_id: label_class}. A row's final human label is the shared label when both agree,
    else the adjudicated one. Returns (per-stratum rows, confusion rows, summary)."""
    ok = lambda v: (v or "").strip().lower() if (v or "").strip().lower() in REVIEW_CLASSES else None
    plan = {(s["era"], s["phase"], s["engagement"]): s for s in strata}
    by = defaultdict(list)
    for k in key:
        b = k["blind_id"]; a1, a2, ad = ok(r1.get(b)), ok(r2.get(b)), ok(adj.get(b))
        final = a1 if a1 and a1 == a2 else ad if a1 and a2 else None
        by[(k["era"], k["phase"], k["engagement"])].append({"a1": a1, "a2": a2, "adj": ad if a1 and a2 and a1 != a2 else None,
                                                             "final": final, "model": model.get(k["post_id"])})
    rows, conf = [], Counter()
    cells = sorted(set(plan) | set(by))
    for c in cells + [("ALL", "ALL", "ALL")]:
        xs = [x for v in by.values() for x in v] if c[0] == "ALL" else by.get(c, [])
        pl = sum(int(s["planned"]) for s in strata) if c[0] == "ALL" else int(plan.get(c, {}).get("planned", 0))
        dbl = [x for x in xs if x["a1"] and x["a2"]]
        dis = [x for x in dbl if x["a1"] != x["a2"]]
        fin = [x for x in xs if x["final"]]
        cmp_ = [x for x in fin if x["model"]]
        if c[0] != "ALL":
            for x in cmp_:
                conf[(x["final"], x["model"])] += 1
        started = any(x["a1"] or x["a2"] for x in xs)
        status = "NOT_STARTED" if not started else "COMPLETE" if xs and len(cmp_) == len(xs) else "PARTIAL"
        rows.append({"era": c[0], "phase": c[1], "engagement": c[2], "planned": pl, "drawn": len(xs), "double_reviewed": len(dbl),
                     "reviewers_disagree": len(dis), "adjudicated": sum(1 for x in dis if x["adj"]), "final_human_label": len(fin),
                     "comparable_with_model": len(cmp_),
                     "reviewer_agreement": round((len(dbl) - len(dis)) / len(dbl), 3) if dbl else None,
                     "reviewer_kappa": (round(_kappa([x["a1"] for x in dbl], [x["a2"] for x in dbl]), 3)
                                        if len(dbl) > 1 and _kappa([x["a1"] for x in dbl], [x["a2"] for x in dbl]) is not None else None),
                     "model_agrees_with_human": round(sum(x["final"] == x["model"] for x in cmp_) / len(cmp_), 3) if cmp_ else None,
                     "model_failures": sum(x["model"] == "failure" for x in cmp_),
                     "model_direction_flipped": sum((x["final"], x["model"]) in (("bullish", "bearish"), ("bearish", "bullish")) for x in cmp_),
                     "status": status})
    confusion = [{"human": h, **{f"model_{m}": conf[(h, m)] for m in MODEL_CLASSES}, "total": sum(conf[(h, m)] for m in MODEL_CLASSES)}
                 for h in REVIEW_CLASSES]
    # whole-S1 estimate: weight each stratum's agreement by its pool size (posts in that stratum), not by the equal sample
    acc = {(r["era"], r["phase"], r["engagement"]): r for r in rows if r["era"] != "ALL"}
    pool = {c: int(plan[c]["pool_posts"]) for c in plan}
    covered = [c for c in pool if acc.get(c, {}).get("comparable_with_model")]
    tot = sum(pool.values())
    w_cov = sum(pool[c] for c in covered)
    summ = {"raw_agreement_blind_sample_only": next(r["model_agrees_with_human"] for r in rows if r["era"] == "ALL"),
            "weighted_agreement_s1_estimate": round(sum(pool[c] * acc[c]["model_agrees_with_human"] for c in covered) / w_cov, 3) if w_cov else None,
            "weight_basis": "stratum pool posts / all pool posts; strata without a comparable row are left out and their share is reported",
            "pool_share_covered_by_comparable_strata": round(w_cov / tot, 4) if tot else None,
            "strata": len(pool), "strata_complete": sum(acc.get(c, {}).get("status") == "COMPLETE" for c in pool),
            "strata_partial": sum(acc.get(c, {}).get("status") == "PARTIAL" for c in pool)}
    # bearish on its own (the drill suggested the model reads bearish posts as bullish): counts from the human side
    # (recall) and the model side (precision), blind sample only, human labels only (both reviewers, or adjudicated)
    hb = {m: conf[("bearish", m)] for m in MODEL_CLASSES}
    mb = sum(conf[(h, "bearish")] for h in REVIEW_CLASSES)
    summ["bearish"] = {"human_bearish": sum(hb.values()), "model_correct": hb["bearish"],
                       "model_said_bullish": hb["bullish"], "model_said_neutral": hb["neutral"], "model_said_irrelevant": hb["irrelevant"],
                       "model_said_cannot_tell": hb["cannot_tell"], "model_failed": hb["failure"], "model_unlabelled": hb["unlabelled"],
                       "model_bearish": mb, "model_bearish_human_not_bearish": mb - hb["bearish"],
                       "recall": round(hb["bearish"] / sum(hb.values()), 3) if sum(hb.values()) else None,
                       "precision": round(hb["bearish"] / mb, 3) if mb else None,
                       "basis": "blind sample only, unweighted; denominator of recall = posts the humans call bearish; of precision = posts the model calls bearish"}
    return rows, confusion, summ


def score(work_dir: Path, sheet1: Path, sheet2: Path, adjud: Path | None, labels: Path | None, public: Path):
    """Public review tables: counts, agreement and the confusion matrix only (no text, no ids)."""
    key = _csv(work_dir / "s1_blind_key_private.csv")
    strata = _csv(work_dir / "s1_blind_strata_private.csv")
    lab = lambda p, col: {r["blind_id"]: r.get(col, "") for r in _csv(p)}
    rows, conf, summ = score_rows(key, strata, lab(sheet1, "label"), lab(sheet2, "label"), lab(adjud, "adjudicated") if adjud else {},
                                  load_labels(labels) if labels else {})
    public.mkdir(parents=True, exist_ok=True)
    for name, rr in (("s1_classifier_review.csv", rows), ("s1_classifier_confusion.csv", conf)):
        with open(public / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, list(rr[0].keys())); w.writeheader(); w.writerows(rr)
    (public / "s1_classifier_review_summary.json").write_text(json.dumps(summ, indent=1) + "\n", encoding="utf-8")
    return summ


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
    for k in ("--work-dir", "--sheet-1", "--sheet-2", "--public"):
        s.add_argument(k, required=True)
    s.add_argument("--adjudication"); s.add_argument("--labels")
    a = ap.parse_args(argv)
    if a.cmd == "prepare":
        r = prepare(Path(a.plan), Path(a.out), Path(a.store_export), Path(a.template_manifest), Path(a.work_dir))
    elif a.cmd == "collect":
        r = collect(Path(a.work_dir), Path(a.results), Path(a.store_export))
    elif a.cmd == "blind":
        r = blind(Path(a.plan), Path(a.out), Path(a.regimes), Path(a.work_dir), Path(a.public))
    else:
        r = score(Path(a.work_dir), Path(a.sheet_1), Path(a.sheet_2), Path(a.adjudication) if a.adjudication else None,
                  Path(a.labels) if a.labels else None, Path(a.public))
    print(json.dumps(r, indent=1, default=str)[:4000])


if __name__ == "__main__":
    main()
