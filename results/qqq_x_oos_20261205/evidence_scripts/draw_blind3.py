"""Draw the third, independent blind review set (scripts/qqq_x_10y/blind3.py, qqq-x-10y-s1-blind3-v1) from the S1 FINAL
labelled posts, stratified by the model's class; write the frozen key, the design, two blank independent reviewer
workbooks (blind id + text only) and a receipt. Model classes are read only to form strata; no return is read.
PYTHONPATH=<research worktree>;<production code worktree>.
  python draw_blind3.py"""
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from scripts.qqq_x_10y import blind3 as B
from scripts.qqq_x_10y import s1_classify as C
from scripts.qqq_x_10y import probe_summary as ps
from scripts.qqq_x_10y.build_s1 import ledger
from scripts.x_stance_v1 import provider

H = Path(__file__).resolve().parent
LO = H.parent
S1 = LO / "qqq_x_10y_20261128" / "s1"
F = S1 / "formal_20261129"
sys.path.insert(0, str(LO / "qqq_x_ml_full_20261130"))
import make_ml_review_xlsx as X  # noqa: E402

sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
ID_FILES = [F / "s1_blind_key_private.csv",                                           # first blind pack (192)
            LO / "qqq_validation_20261130" / "holdout2" / "holdout2_key_private.csv",  # second pack (192, drawn, unfilled)
            LO / "qqq_validation_20261130" / "dev125_pairs_private.csv",               # dev pairs used to tune
            LO / "qqq_x_10y_20261128" / "probe" / "blind" / "bare_blind_key.csv",       # probe blind key
            LO / "qqq_x_10y_20261128" / "private" / "case_examples_private.csv",        # cases shown in reports
            LO / "qqq_x_ml_full_20261130" / "ml2_target_sample_private.csv",            # ML target review sample
            LO / "qqq_x_ml_full_20261130" / "ml2_target_sample_reviewed_private.csv",
            LO / "qqq_x_ml_full_20261130" / "ml2_target_v2_check_private.csv",
            LO / "qqq_x_ml_full_20261130" / "review_zh_ja" / "review_key_private.csv"]
JSON_FILES = [S1 / "private" / "s1_case_private.json"]
TEXT_FILES = [(LO / "qqq_bear_stage_20261204" / "hand_check_2026-11-16.csv", "post")]   # hand check: texts only
HAND_WEEK = ("2026-11-16", "2026-11-22")                                                # the whole hand-checked week
GRID = dict(bullish=(120, 160, 200, 240), bearish=(60, 80, 100, 120), neutral=(40, 50, 60), irrelevant=(40, 50, 60), failure=(40, 50, 60))
TARGET = dict(recall_halfwidth=0.07, precision_halfwidth=0.10, usable=0.9)
# design priors only (never used in estimation): share human-bearish per model class in the first pack, reviewer 1
PRIOR_BASE = dict(bullish=13 / 86, bearish=0.75, neutral=1 / 7, irrelevant=3 / 19, failure=0.05)
PRIOR_PESSIMISTIC = dict(bullish=0.20, bearish=0.60, neutral=0.20, irrelevant=0.20, failure=0.10)


def main():
    out = H / "pack"
    if out.exists():
        raise SystemExit("pack exists: the set is drawn once")
    units = json.loads((S1 / "s1_plan.json").read_text(encoding="utf-8"))
    snap = S1 / "snap_final" / "out"
    ust, _ = ledger(snap)
    tw = C.s1_posts(units, snap, ust)
    days = {}
    sets = ps.load_sets(units, snap, ust)
    for u in units:
        if ust.get(u["unit_id"], ("",))[0] in ("COMPLETE", "TRUNCATED") and sets.get(u["unit_id"]):
            for pid in sets[u["unit_id"]]["MAIN"]:
                days.setdefault(pid, set()).add(u["day"])
    labels = {json.loads(x)["post_id"]: json.loads(x) for x in (F / "s1_labels.jsonl").read_text(encoding="utf-8").split("\n") if x.strip()}
    posts, author = {}, {}
    for pid, t in tw.items():
        lab = labels.get(pid)
        if not lab:
            continue
        posts[pid] = dict(text=provider.normalize_twitterapi_io(t, now="", batch="", mode="")["author_text"], model_class=lab["label_class"])
        author[pid] = str(ps.author_id(t) or "")
    excl, src = set(), Counter()
    for f in ID_FILES:
        ids = {r["post_id"] for r in csv.DictReader(open(f, encoding="utf-8-sig")) if r.get("post_id")}
        excl |= ids; src[f.name] = len(ids)
    for f in JSON_FILES:
        ids = set(re.findall(r'"post_id"\s*:\s*"?(\d{6,25})', f.read_text(encoding="utf-8")))
        excl |= ids; src[f.name] = len(ids)
    week = {pid for pid, ds in days.items() if any(HAND_WEEK[0] <= d <= HAND_WEEK[1] for d in ds)}
    excl |= week; src["week_2026-11-16_all_posts"] = len(week)
    texts = [posts[p]["text"] for p in excl if p in posts]
    for f, col in TEXT_FILES:
        t = [r[col] for r in csv.DictReader(open(f, encoding="utf-8-sig"))]
        texts += t; src[f.name + "(texts)"] = len(t)
    pool, why = B.population(posts, excl, texts)
    N = {h: len(pool[h]) for h in B.STRATA}
    # allocation: the smallest total on the fixed grid meeting both targets under both priors (ties: more bullish rows)
    cands = []
    for b in GRID["bullish"]:
        for br in GRID["bearish"]:
            for ne in GRID["neutral"]:
                for ir in GRID["irrelevant"]:
                    for fa in GRID["failure"]:
                        n = dict(bullish=b, bearish=br, neutral=ne, irrelevant=ir, failure=fa)
                        pw = [B.planned_halfwidths(N, n, pr, TARGET["usable"]) for pr in (PRIOR_BASE, PRIOR_PESSIMISTIC)]
                        if all(x["recall_halfwidth"] <= TARGET["recall_halfwidth"] and x["precision_halfwidth"] <= TARGET["precision_halfwidth"] for x in pw):
                            cands.append((sum(n.values()), -b, n, pw))
    cands.sort(key=lambda c: (c[0], c[1]))
    total, _, n, pw = cands[0]
    drawn, design = B.draw(pool, n)
    for r in drawn:
        r["text"] = posts[r["post_id"]]["text"]
    out.mkdir()
    with open(out / "blind3_key_private.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, ["blind_id", "post_id", "stratum", "inclusion_probability"], extrasaction="ignore"); w.writeheader(); w.writerows(drawn)
    with open(out / "blind3_design.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(design[0])); w.writeheader(); w.writerows(design)
    X.LANG["en"] = ("英文", "English")
    items = [(r["blind_id"], dict(text=r["text"])) for r in sorted(drawn, key=lambda r: r["blind_id"])]
    for rv in ("reviewer_A", "reviewer_B"):
        X.OUT = out / rv; X.OUT.mkdir()
        dst = X.make("en", items).rename(X.OUT / f"QQQ_第三盲审_{rv}_blind3.xlsx")
        from openpyxl import load_workbook
        wb = load_workbook(dst)                     # the shared maker prints its own draw date; restate this pack's
        wb["说明 Instructions"]["A2"] = (f"第三盲审 blind3 · {datetime.now(timezone.utc):%Y-%m-%d} 抽取 · {len(items)} 条 · 固定随机种子 · 评审人 {rv[-1]} 独立填写 / "
                                       f"blind3 · drawn {datetime.now(timezone.utc):%Y-%m-%d} · {len(items)} posts · fixed seed · reviewer {rv[-1]} fills alone")
        wb.save(dst)
    sampled_authors = Counter(author[r["post_id"]] for r in drawn)
    excl_authors = {author[p] for p in excl if p in author}
    receipt = dict(schema="qqq_x_s1_blind3_receipt_v1", protocol="qqq-x-10y-s1-blind3-v1", drawn_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   status="AWAITING_REVIEW", code_sha256=sha(B.__file__), runner_sha256=sha(__file__),
                   labels_sha256=sha(F / "s1_labels.jsonl"), plan_sha256=sha(S1 / "s1_plan.json"),
                   exclusion_sources=dict(src), excluded_ids_total=len(excl), population_exclusions=why,
                   labelled_posts_on_pages=len(posts), population_N=N, population_total=sum(N.values()),
                   allocation=n, total=total, targets=TARGET, prior_base=PRIOR_BASE, prior_pessimistic=PRIOR_PESSIMISTIC,
                   planned_halfwidths=dict(base=pw[0], pessimistic=pw[1]), design=design, drawn=len(drawn),
                   sampled_distinct_authors=len(sampled_authors), sampled_max_posts_one_author=max(sampled_authors.values()),
                   sampled_posts_by_authors_of_excluded_posts=sum(1 for r in drawn if author[r["post_id"]] in excl_authors),
                   key_sha256=sha(out / "blind3_key_private.csv"), design_sha256=sha(out / "blind3_design.csv"),
                   workbooks={rv: sha(out / rv / f"QQQ_第三盲审_{rv}_blind3.xlsx") for rv in ("reviewer_A", "reviewer_B")},
                   model_class_on_sheet=False, returns_read=False)
    (out / "blind3_receipt.json").write_text(json.dumps(receipt, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in receipt.items() if k != "design"}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
