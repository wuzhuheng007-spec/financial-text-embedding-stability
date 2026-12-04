"""Step-by-step denominator reconciliation of one week (default 2026-11-16) from the raw S1 pages, the FINAL labels and the
frozen noise filter. Independent grouping code; the filter itself is the frozen rule (post_filter.flag over all posts of the
build, as-of each post's day). Steps (unit = distinct author unless said):
  0 posts on the week's completed S1 bare-query hours (unit = post, with an author id)
  1 raw authors: every author with at least one such post                                   -> 243 expected
  2 after the noise filter: authors with at least one kept post                              -> 213 expected
  3 eligible: authors whose kept posts give a direction vote (bull / bear / neutral)         -> 173 expected
  4 bearish: authors whose vote is bear (majority of classified kept posts, ties neutral)    -> 36 expected
Writes reconcile_<week>.json (counts only) and reconcile_<week>_private.csv (author hash, per-step state; no ids or text).
  python reconcile_week.py --code BEAR_CODE --research RESEARCH --plan P --snapshot S --labels L --table T --out DIR [--week W]"""
import argparse
import csv
import hashlib
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    for k in ("code", "research", "plan", "snapshot", "labels", "table", "out"):
        ap.add_argument("--" + k, type=Path, required=True)
    ap.add_argument("--week", default="2026-11-16")
    a = ap.parse_args()
    sys.path.insert(0, str(a.code)); sys.path.insert(0, str(a.research))
    from scripts.x_stance_v1.bear_history import months, week_of
    from scripts.x_stance_v1 import post_filter, provider
    from scripts.qqq_x_10y import probe_summary as ps
    table = json.loads(a.table.read_bytes()); as_of = table["asOf"]
    row = next(w for w in table["weeks"] if w["week"] == a.week)
    labels = {}
    with a.labels.open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line); labels[r["post_id"]] = r
    plan = json.loads(a.plan.read_bytes())
    with sqlite3.connect((a.snapshot / "probe_ledger.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
        states = dict(db.execute("SELECT unit_id,status FROM probe_units"))
    posts, info = {}, {}
    hours, unit_states = set(), Counter()
    for u in plan:
        if u["query_id"] != "Q_BARE" or u["month"] not in months(as_of) or u["day"] > as_of:
            continue
        if week_of(u["day"]) == a.week:
            unit_states[states.get(u["unit_id"])] += 1
        if states.get(u["unit_id"]) != "COMPLETE":
            continue
        if week_of(u["day"]) == a.week:
            hours.add(u["slice_id"])
        rows = ps.unit_sets(ps.read_pages(a.snapshot, u["unit_id"]), u["since_time"], u["until_time"])["MAIN"]
        for pid, post in rows.items():
            au = ps.author_id(post)
            if not au:
                continue
            norm = provider.normalize_twitterapi_io(post, now="", batch="", mode="RETROSPECTIVE_VISIBLE_NOW")
            posts[pid] = (norm["author_text"], str(au), u["day"])
            lab = labels.get(pid)
            if not norm["author_text"].strip():
                cls, why = "unknown", "EMPTY_AUTHOR_TEXT"
            elif not lab:
                cls, why = "unknown", "NO_LABEL"
            else:
                cls = {"bullish": "bull", "bearish": "bear", "neutral": "neutral"}.get(lab["label_class"], "unknown")
                why = lab["label_class"].upper() if cls == "unknown" else None
                if lab["label_class"] == "failure":
                    why = "FAILURE_" + lab["quality_status"]
            info[pid] = (cls, why, week_of(u["day"]))
    flags = post_filter.flag(posts)
    week_posts = [p for p in posts if info[p][2] == a.week]
    by_author = defaultdict(list)
    for p in week_posts:
        by_author[posts[p][1]].append(p)

    def vote(classes):
        c = Counter(x for x in classes if x in ("bull", "bear", "neutral"))
        if not c:
            return "unknown", None
        top = max(c.values()); lead = [k for k, v in c.items() if v == top]
        return (lead[0], None) if len(lead) == 1 else ("neutral", "TIE_TO_NEUTRAL")

    steps = Counter(); dropped_filter = Counter(); dropped_unknown = Counter(); votes = Counter(); ties = Counter()
    filter_reasons = Counter(); raw_vote = Counter(); bear_changed = Counter()
    priv = []
    for au, ps_ in by_author.items():
        kept = [p for p in ps_ if not flags[p]["reasons"]]
        for p in ps_:
            for rsn in flags[p]["reasons"]:
                filter_reasons[rsn] += 1
        rv, _ = vote([info[p][0] for p in ps_]); raw_vote[rv] += 1
        state = dict(author=hashlib.sha256(("reconcile|" + au).encode()).hexdigest()[:12], posts=len(ps_), kept=len(kept), raw_vote=rv)
        if not kept:
            reasons = Counter(r for p in ps_ for r in flags[p]["reasons"])
            key = "+".join(sorted(reasons)) or "?"
            dropped_filter[key] += 1
            state.update(step="DROPPED_BY_FILTER", why=key); priv.append(state)
            if rv == "bear":
                bear_changed["bear_author_dropped_by_filter"] += 1
            continue
        v, tie = vote([info[p][0] for p in kept])
        if v == "unknown":
            whys = Counter(info[p][1] for p in kept)
            key = "+".join(sorted(whys))
            dropped_unknown[key] += 1
            state.update(step="NO_DIRECTION", why=key); priv.append(state)
            continue
        votes[v] += 1
        if tie:
            ties[v] += 1
        if rv == "bear" and v != "bear":
            bear_changed["bear_to_" + v] += 1
        if rv != "bear" and v == "bear":
            bear_changed["to_bear_from_" + rv] += 1
        state.update(step="VOTE", vote=v, tie=bool(tie)); priv.append(state)
    elig = votes["bull"] + votes["bear"] + votes["neutral"]
    out = dict(
        week=a.week, table_sha256=hashlib.sha256(a.table.read_bytes()).hexdigest(), labels_sha256=hashlib.sha256(a.labels.read_bytes()).hexdigest(),
        plan_units_in_week=dict(unit_states), completed_search_hours=len(hours),
        step0_posts=dict(unit="post", n=len(week_posts), filtered_posts=sum(1 for p in week_posts if flags[p]["reasons"]),
                         post_filter_reasons=dict(filter_reasons), post_classes=dict(Counter(info[p][0] for p in week_posts)),
                         unknown_post_reasons=dict(Counter(info[p][1] for p in week_posts if info[p][0] == "unknown"))),
        step1_raw_authors=dict(unit="author", n=len(by_author), rule="any post with an author id on a completed hour of the week",
                               raw_votes=dict(raw_vote)),
        step2_after_filter=dict(unit="author", n=len(by_author) - sum(dropped_filter.values()), excluded=sum(dropped_filter.values()),
                                rule="author keeps at least one post the frozen noise filter (noise-filter-v1, as-of) does not flag",
                                excluded_by_reason=dict(dropped_filter)),
        step3_eligible=dict(unit="author", n=elig, excluded=sum(dropped_unknown.values()),
                            rule="kept posts include at least one bullish, bearish or neutral label; otherwise the author has no direction (unknown)",
                            excluded_by_reason=dict(dropped_unknown)),
        step4_bearish=dict(unit="author", n=votes["bear"], rule="majority of the author's classified kept posts; ties neutral",
                           votes=dict(votes), tie_to_neutral=sum(ties.values()), share=f'{votes["bear"]}/{elig}', share_pct=round(100 * votes["bear"] / elig, 4) if elig else None),
        bearish_vote_changes_through_the_filter=dict(bear_changed),
        table_row=dict(hours=row["hours"], posts=row["posts"], filtered_posts=row["filtered_posts"], raw_authors=row["raw_authors"],
                       authors_dropped=row["authors_dropped"], authors=row["authors"], bull=row["bull"], bear=row["bear"], neutral=row["neutral"],
                       unknown=row["unknown"], bear_dropped=row["bear_dropped"], bear_to_neutral=row["bear_to_neutral"], bear_to_bull=row["bear_to_bull"],
                       bear_to_excluded=row["bear_to_excluded"], to_bear=row["to_bear"]),
    )
    t = out["table_row"]
    out["matches_table"] = (out["step1_raw_authors"]["n"] == t["raw_authors"] and out["step2_after_filter"]["n"] == t["authors"]
                            and elig == t["bull"] + t["bear"] + t["neutral"] and votes["bear"] == t["bear"]
                            and out["step0_posts"]["n"] == t["posts"] and out["step0_posts"]["filtered_posts"] == t["filtered_posts"])
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / f"reconcile_{a.week}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
    with (a.out / f"reconcile_{a.week}_private.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["author", "posts", "kept", "raw_vote", "step", "why", "vote", "tie"]); w.writeheader(); w.writerows(priv)
    print(json.dumps(out, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
