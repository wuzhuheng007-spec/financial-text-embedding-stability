"""Build the QQQ monthly panel from a read-only S1 snapshot. Private review inputs never go to the portal.

The final build also writes Monday-to-Sunday weeks. S1 searches a few sampled days per month, so a week can have
no search hour at all; such a week is written with hours=0 and no votes, never filled from its neighbours."""
import argparse
import csv
import hashlib
import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def monthly_sample(args):
    sys.path.insert(0, str(args.research))
    from scripts.qqq_x_10y import probe_summary as ps

    data = json.loads(args.plan.read_bytes())
    with sqlite3.connect((args.snapshot / "probe_ledger.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
        states = dict(db.execute("SELECT unit_id,status FROM probe_units"))
    final = args.command == "final"
    if final:
        from scripts.x_stance_v1 import provider
        receipt = json.loads(args.labels.with_name("merge_receipt.json").read_bytes())
        with args.labels.open("rb") as verified:
            file_hash = hashlib.file_digest(verified, "sha256").hexdigest()
        if receipt.get("status") not in {"FINAL", "FINAL_ALREADY_IDENTICAL"} or receipt.get("labels_sha256") != file_hash:
            raise ValueError("final labels do not match the completed merge receipt")
        labels = {}
        with args.labels.open(encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r["post_id"] in labels or r["inference_identity"] != args.identity:
                    raise ValueError("duplicate label or unexpected inference identity")
                labels[r["post_id"]] = r
    groups = defaultdict(lambda: defaultdict(dict))
    hours = defaultdict(set)
    wgroups = defaultdict(lambda: defaultdict(dict))
    whours = defaultdict(set)
    week_keys = set(weeks(args.as_of))
    wplan = {w: dict(days=set(), hours=set(), other=0, posts=0) for w in week_keys}     # what S1 scheduled and returned per week
    entries = []                                     # final: (month, week, author, post, vote, text, likes, day) for every post
    for unit in data:
        month = unit["month"]
        if month not in months(args.as_of) or unit["day"] > args.as_of or unit["query_id"] != "Q_BARE":
            continue
        state = states.get(unit["unit_id"])
        if final and state in (None, "NOT_RUN", "OPEN"):
            raise ValueError("bare-query collection is unfinished")
        week = week_of(unit["day"])
        if week in week_keys:
            wplan[week]["days"].add(unit["day"]); wplan[week]["hours"].add(unit["slice_id"])
            wplan[week]["other"] += state != "COMPLETE"
        if state != "COMPLETE":
            continue
        hours[month].add(unit["slice_id"])
        if week in week_keys:
            whours[week].add(unit["slice_id"])
        rows = ps.unit_sets(ps.read_pages(args.snapshot, unit["unit_id"]), unit["since_time"], unit["until_time"])["MAIN"]
        for pid, post in rows.items():
            author = ps.author_id(post)
            if author:
                if week in week_keys:
                    wplan[week]["posts"] += 1
                if final:
                    norm = provider.normalize_twitterapi_io(post, now="", batch="", mode="RETROSPECTIVE_VISIBLE_NOW")
                    label = labels.get(pid)
                    if not norm["author_text"].strip():
                        vote = "unknown"
                    elif not label or label["text_hash"] != norm["text_hash"]:
                        raise ValueError("missing label or content revision mismatch")
                    else:
                        vote = {"bullish":"bull","bearish":"bear","neutral":"neutral"}.get(label["label_class"], "unknown")
                    entries.append((month, week if week in week_keys else None, str(author), pid, vote, norm["author_text"],
                                    int(post.get("likeCount") or 0), unit["day"]))
                else:
                    groups[month][str(author)][pid] = post["text"]
    if final:
        return final_counts(args, entries, hours, whours, wplan)
    coverage = {m: dict(hours=len(hours[m]), authors=len(groups[m])) for m in months(args.as_of)}
    picked = []
    for m, authors in groups.items():
        rank = lambda a: digest("qqq-author-month-v1|" + m + "|" + a)
        for author in sorted(authors, key=rank)[:16]:
            posts = authors[author]
            pid = min(posts, key=lambda x: digest("qqq-post-v1|" + x))
            blind = digest("qqq-blind-v1|" + pid)
            picked.append(dict(key=blind, month=m, text=posts[pid], text_sha256=digest(posts[pid])))
    picked.sort(key=lambda r: r["key"])
    return picked, coverage, None


def final_counts(args, entries, hours, whours, wplan):
    """Author votes on the posts the noise filter keeps; the same votes on long posts only; and the likes of bullish and
    bearish posts (each post's likes capped at the 99th percentile of the kept posts, so one viral post cannot carry a
    period). Likes are those visible when the snapshot was taken, so older posts had longer to collect them."""
    from . import post_filter
    posts = {pid: (text, author, day) for _, _, author, pid, _, text, _, day in entries}
    flags = post_filter.flag(posts)                                    # as of each post's day: no later copies seen
    hindsight = post_filter.flag(posts, as_of=False)
    hindsight_only = sum(1 for pid in posts if "REPEATED_TEMPLATE" in hindsight[pid]["reasons"] and "REPEATED_TEMPLATE" not in flags[pid]["reasons"])
    kept = [e for e in entries if not flags[e[3]]["reasons"]]
    likes = sorted(e[6] for e in kept)
    cap = likes[min(len(likes) - 1, int(0.99 * len(likes)))] if likes else 0
    out = {}
    for kind, keys, idx in (("month", months(args.as_of), 0), ("week", weeks(args.as_of), 1)):
        votes, long_votes = defaultdict(lambda: defaultdict(dict)), defaultdict(lambda: defaultdict(dict))
        raw = defaultdict(lambda: defaultdict(dict))                       # the same posts before the filter
        extra = {k: Counter() for k in keys}
        for e in entries:
            period = e[idx]
            if period not in extra:
                continue
            raw[period][e[2]][e[3]] = e[4]
            if flags[e[3]]["reasons"]:
                extra[period]["filtered_posts"] += 1
                continue
            votes[period][e[2]][e[3]] = e[4]
            if flags[e[3]]["long"]:
                long_votes[period][e[2]][e[3]] = e[4]
            if e[4] in ("bull", "bear"):
                extra[period][e[4] + "_posts"] += 1; extra[period][e[4] + "_likes"] += min(e[6], cap)
        counts, lc, rc = author_votes(votes), author_votes(long_votes), author_votes(raw)
        for k in keys:
            extra[k].update({"long_" + s: lc[k][s] for s in ("bull", "bear", "neutral")})
            extra[k].update({"raw_" + s: rc[k][s] for s in ("bull", "bear", "neutral", "unknown")}, raw_authors=len(raw[k]))
            for author, items in raw[k].items():                           # what the filter did to each author's vote
                before = vote_of(items)
                if author not in votes[k]:
                    extra[k]["authors_dropped"] += 1; extra[k]["bear_dropped"] += before == "bear"
                    continue
                after = vote_of(votes[k][author])
                if before == "bear" and after != "bear":
                    extra[k]["bear_to_" + {"neutral": "neutral", "bull": "bull"}.get(after, "excluded")] += 1
                elif after == "bear" and before != "bear":
                    extra[k]["to_bear"] += 1
        out[kind] = (counts, {k: dict(authors=len(votes[k]), **{f: extra[k][f] for f in FINAL_EXTRA}) for k in keys})
    mcounts, mextra = out["month"]
    coverage = {m: dict(hours=len(hours[m]), **mextra[m]) for m in months(args.as_of)}
    wcounts, wextra = out["week"]
    wcoverage = {w: dict(hours=len(whours[w]), planned_days=len(wplan[w]["days"]), planned_hours=len(wplan[w]["hours"]),
                         posts=wplan[w]["posts"], **wextra[w]) for w in weeks(args.as_of)}
    args.filter_meta = dict(filter=post_filter.VERSION, likeCap=cap, longWords=post_filter.LONG_WORDS,
                            filtered_posts=sum(1 for e in entries if flags[e[3]]["reasons"]), posts=len(entries),
                            repeatRule="as-of: the post and earlier days only, within this build's posts",
                            repeatedHindsightOnly=hindsight_only)
    return mcounts, coverage, (wcounts, wcoverage)


FINAL_EXTRA = ("filtered_posts", "bull_posts", "bear_posts", "bull_likes", "bear_likes", "long_bull", "long_bear", "long_neutral",
               "raw_bull", "raw_bear", "raw_neutral", "raw_unknown", "raw_authors", "authors_dropped", "bear_dropped",
               "bear_to_neutral", "bear_to_bull", "bear_to_excluded", "to_bear")


def vote_of(items):
    """One author's vote from their posts' classes: the majority of the valid ones, ties neutral, none valid unknown."""
    votes = Counter(s for s in items.values() if s != "unknown")
    leaders = [k for k in votes if votes[k] == max(votes.values())]
    return leaders[0] if len(leaders) == 1 else "neutral" if leaders else "unknown"


def author_votes(groups):
    """One vote per author per period: the majority of that author's valid posts, ties neutral."""
    counts = defaultdict(Counter)
    for period, authors in groups.items():
        for items in authors.values():
            counts[period][vote_of(items)] += 1
    return counts


WEEK_REASONS = ("NOT_SAMPLED", "NOT_COLLECTED", "NO_ELIGIBLE_AUTHOR", "CLASSIFICATION_PENDING")

MAX_SIDECAR_BYTES = 100_000          # the portal reader and the page refuse a larger file; the writer checks the same bound


class SidecarTooLarge(ValueError):
    pass


def publish_json(obj, output):
    """Write a sidecar the reader will accept: compact UTF-8 with no newline translation (text mode on Windows turned an
    indented table into CRLF lines and pushed the 104-week final table past the bound), refused before anything is
    replaced when it is still over MAX_SIDECAR_BYTES, then swapped in atomically. Returns the byte count."""
    import tempfile
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_SIDECAR_BYTES:
        raise SidecarTooLarge(f"SIDECAR_TOO_LARGE bytes={len(data)} max={MAX_SIDECAR_BYTES}")
    output = Path(output)
    with tempfile.NamedTemporaryFile("wb", dir=output.parent, delete=False) as f:
        f.write(data)
        tmp = f.name
    os.replace(tmp, output)
    return len(data)


def week_reason(cov, counts=None, pending=False):
    """Why a week has no share, or None when it has one. S1 searches a few sampled days a month, so most gaps are weeks
    the plan never sampled; a sampled week can still return nothing, or only posts with no direction."""
    if not cov["planned_hours"]:
        return "NOT_SAMPLED"
    if not cov["hours"]:
        return "NOT_COLLECTED"
    if pending:
        return "CLASSIFICATION_PENDING"
    if counts is None or not sum(counts[s] for s in ("bull", "bear", "neutral")):
        return "NO_ELIGIBLE_AUTHOR"
    return None


def week_of(day):
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


def weeks(as_of):
    """Monday starts of the weeks that lie inside the 24-month window: from the first Monday on or after its first day
    to the week holding the as-of day."""
    first = date.fromisoformat(months(as_of)[0] + "-01")
    d, end = first + timedelta(days=(7 - first.weekday()) % 7), date.fromisoformat(week_of(as_of))
    out = []
    while d <= end:
        out.append(d.isoformat())
        d += timedelta(days=7)
    return out


def months(as_of):
    d = date.fromisoformat(as_of)
    last = d.year * 12 + d.month - 1
    return [f"{i//12:04d}-{i%12+1:02d}" for i in range(last-23, last+1)]


def coverage(args):
    """Per-week coverage from the snapshot, with or without labels (a progress file counts what is classified so far).
    One row per calendar week: what S1 scheduled, what returned, posts with an author, how many are classified, and,
    once every post of the week is classified, one vote per author. Private CSV: counts only, no text, no ids."""
    sys.path.insert(0, str(args.research))
    from scripts.qqq_x_10y import probe_summary as ps
    from scripts.x_stance_v1 import provider
    data = json.loads(args.plan.read_bytes())
    with sqlite3.connect((args.snapshot / "probe_ledger.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
        states = dict(db.execute("SELECT unit_id,status FROM probe_units"))
    labels = {}
    if args.labels:
        with args.labels.open(encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if args.identity and r.get("inference_identity") not in (None, args.identity):
                    raise ValueError("unexpected inference identity")
                labels[r["post_id"]] = r
    keys = weeks(args.as_of)
    plan = {w: dict(days=set(), hours=set(), done=set(), other=0) for w in keys}
    posts = {w: {} for w in keys}
    for unit in data:
        if unit["month"] not in months(args.as_of) or unit["day"] > args.as_of or unit["query_id"] != "Q_BARE":
            continue
        w = week_of(unit["day"])
        if w not in plan:
            continue
        state = states.get(unit["unit_id"])
        plan[w]["days"].add(unit["day"]); plan[w]["hours"].add(unit["slice_id"])
        if state != "COMPLETE":
            plan[w]["other"] += 1
            continue
        plan[w]["done"].add(unit["slice_id"])
        for pid, post in ps.unit_sets(ps.read_pages(args.snapshot, unit["unit_id"]), unit["since_time"], unit["until_time"])["MAIN"].items():
            author = ps.author_id(post)
            if author:
                norm = provider.normalize_twitterapi_io(post, now="", batch="", mode="RETROSPECTIVE_VISIBLE_NOW")
                posts[w][pid] = (str(author), norm["text_hash"] if norm["author_text"].strip() else None)
    out = []
    for w in keys:
        items, pl = posts[w], plan[w]
        need = {pid: v for pid, v in items.items() if v[1] is not None}
        done = {pid for pid, (_, th) in need.items() if pid in labels and labels[pid].get("text_hash") == th}
        cov = dict(planned_hours=len(pl["hours"]), hours=len(pl["done"]))
        pending = len(done) < len(need)
        counts = None
        if not pending:
            g = defaultdict(dict)
            for pid, (author, th) in items.items():
                g[author][pid] = "unknown" if th is None else {"bullish": "bull", "bearish": "bear", "neutral": "neutral"}.get(labels[pid]["label_class"], "unknown")
            counts = author_votes({w: g})[w]
        reason = week_reason(cov, counts, pending)
        out.append(dict(week=w, planned_days=len(pl["days"]), planned_hours=len(pl["hours"]), complete_hours=len(pl["done"]),
                        truncated_or_failed_hours=pl["other"], posts_with_author=len(items), posts_to_classify=len(need),
                        posts_classified=len(done), authors=len({a for a, _ in items.values()}),
                        bull=counts["bull"] if counts else None, bear=counts["bear"] if counts else None,
                        neutral=counts["neutral"] if counts else None, unknown=counts["unknown"] if counts else None,
                        share_shown=reason is None, reason=reason or ""))
    with args.output.open("w", encoding="utf-8", newline="") as f:
        w_ = csv.DictWriter(f, list(out[0])); w_.writeheader(); w_.writerows(out)
    summary = Counter(r["reason"] or "SHOWN" for r in out)
    summary["weeks"] = len(out); summary["weeks_with_complete_hours"] = sum(r["complete_hours"] > 0 for r in out)
    print(json.dumps(dict(summary), indent=1))


STAGE_METHOD = "s1-bare-author-week-stage-v1"
STAGE_STATUSES = ("FULL", "PARTIAL")
STAGE_REASONS = ("NOT_SAMPLED", "NOT_COLLECTED", "PLAN_INCOMPLETE", "CLASSIFICATION_PENDING", "NO_ELIGIBLE_AUTHOR")


def stage_status(w):
    """A staged week: FULL (plan pages and classification complete, eligible authors), PARTIAL (plan pages complete,
    some posts classified, eligible authors among them), or a reason and no share."""
    if not w["planned_hours"]:
        return None, "NOT_SAMPLED"
    if not w["hours"]:
        return None, "NOT_COLLECTED"
    if w["incomplete_hours"]:
        return None, "PLAN_INCOMPLETE"
    if w["posts_to_classify"] and not w["posts_classified"]:
        return None, "CLASSIFICATION_PENDING"
    if not w["bull"] + w["bear"] + w["neutral"]:
        return None, "NO_ELIGIBLE_AUTHOR"
    return ("FULL" if w["posts_classified"] == w["posts_to_classify"] else "PARTIAL"), None


def stage(args):
    """Weeks from a verified progress snapshot of a running S1 pass, written to their own file (never the final table).
    Only labels of imported chunks are in the progress file; a post without a label is pending and casts no vote (it is
    neither neutral nor excluded); a classification failure is counted apart and is never a direction."""
    sys.path.insert(0, str(args.research))
    from scripts.qqq_x_10y import probe_summary as ps
    from scripts.x_stance_v1 import provider
    from . import post_filter
    receipt = json.loads(args.labels.with_name("progress_receipt.json").read_bytes())
    with args.labels.open("rb") as f:
        file_hash = hashlib.file_digest(f, "sha256").hexdigest()
    if receipt.get("status") != "PARTIAL_NOT_FINAL" or receipt.get("labels_sha256") != file_hash:
        raise ValueError("progress labels do not match their progress receipt")
    labels = {}
    for path in filter(None, (args.labels, getattr(args, "fill_labels", None))):
        with path.open(encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r["post_id"] in labels or r["inference_identity"] != args.identity:
                    raise ValueError("duplicate label or unexpected inference identity")
                labels[r["post_id"]] = r
    data = json.loads(args.plan.read_bytes())
    with sqlite3.connect((args.snapshot / "probe_ledger.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
        states = dict(db.execute("SELECT unit_id,status FROM probe_units"))
    fill, fstates = [], {}
    if getattr(args, "fill_plan", None):              # the week-fill collection (qqq-x-week-fill-v1): its own plan and ledger
        fill = json.loads(args.fill_plan.read_bytes())
        with sqlite3.connect((args.fill_snapshot / "probe_ledger.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
            fstates = dict(db.execute("SELECT unit_id,status FROM probe_units"))
    parts = defaultdict(list)                          # a truncated S1 hour refilled as quarter-hour parts
    for unit in fill:
        if unit.get("refills"):
            parts[unit["refills"]].append(unit)
    refilled = {u for u, ps_ in parts.items() if all(fstates.get(x["unit_id"]) == "COMPLETE" for x in ps_)}
    keys = weeks(args.as_of)
    plan = {w: dict(days=set(), hours=set(), done=set(), other=set(), fill_days=set(), fill_hours=set()) for w in keys}
    entries = []                                       # (week, author, post, vote, text, day); vote "pending" = no label yet
    sources = ([(u, states.get(u["unit_id"]), args.snapshot, False) for u in data] +
               [(u, fstates.get(u["unit_id"]), args.fill_snapshot, True) for u in fill])
    for unit, state, snap, is_fill in sources:
        if unit["month"] not in months(args.as_of) or unit["day"] > args.as_of or unit["query_id"] != "Q_BARE":
            continue
        w = week_of(unit["day"])
        if w not in plan:
            continue
        if unit.get("refills"):                        # parts add no hour of their own; read only when all are complete
            if unit["refills"] not in refilled:
                continue
        else:
            plan[w]["days"].add(unit["day"]); plan[w]["hours"].add(unit["slice_id"])
            if is_fill:
                plan[w]["fill_days"].add(unit["day"]); plan[w]["fill_hours"].add(unit["slice_id"])
            if unit["unit_id"] in refilled:            # the truncated hour is replaced by its complete parts
                plan[w]["done"].add(unit["slice_id"])
                continue
            if state != "COMPLETE":
                plan[w]["other"].add(unit["slice_id"])
                continue
            plan[w]["done"].add(unit["slice_id"])
        for pid, post in ps.unit_sets(ps.read_pages(snap, unit["unit_id"]), unit["since_time"], unit["until_time"])["MAIN"].items():
            author = ps.author_id(post)
            if not author:
                continue
            norm = provider.normalize_twitterapi_io(post, now="", batch="", mode="RETROSPECTIVE_VISIBLE_NOW")
            label = labels.get(pid)
            if not norm["author_text"].strip():
                vote = "unknown"
            elif not label:
                vote = "pending"
            elif label["text_hash"] != norm["text_hash"]:
                raise ValueError("content revision mismatch")
            else:
                vote = {"bullish": "bull", "bearish": "bear", "neutral": "neutral"}.get(label["label_class"], "unknown")
            entries.append((w, str(author), pid, vote, norm["author_text"], unit["day"],
                            bool(label) and label["label_class"] == "failure", is_fill))
    # S1 posts are filtered against S1 posts only, so the fill never changes an S1 week; fill posts against both
    flags = post_filter.flag({pid: (text, author, day) for _, author, pid, _, text, day, _, f in entries if not f})
    if fill:
        both = post_filter.flag({pid: (text, author, day) for _, author, pid, _, text, day, _, _ in entries})
        flags.update({e[2]: both[e[2]] for e in entries if e[7]})
    votes = defaultdict(lambda: defaultdict(dict))
    stats = {w: Counter() for w in keys}
    seen = set()
    for w, author, pid, vote, text, day, failed, _ in entries:
        if (w, pid) in seen:                           # the same post returned by two hours of one week counts once
            continue
        seen.add((w, pid))
        s = stats[w]
        s["posts"] += 1
        if text.strip():                               # a post with no author text has nothing to classify
            s["posts_to_classify"] += 1
            s["posts_classified"] += vote != "pending"
        s["classification_failed"] += failed
        if flags[pid]["reasons"]:
            s["filtered_posts"] += 1
            continue
        if vote != "pending":
            votes[w][author][pid] = vote
    counts = author_votes(votes)
    rows = []
    for w in keys:
        p, s, c = plan[w], stats[w], counts[w]
        row = dict(week=w, planned_days=len(p["days"]), planned_hours=len(p["hours"]), hours=len(p["done"]),
                   fill_days=len(p["fill_days"]), fill_hours=len(p["fill_hours"]),
                   incomplete_hours=len(p["other"]), posts=s["posts"], posts_to_classify=s["posts_to_classify"],
                   posts_classified=s["posts_classified"], classification_failed=s["classification_failed"],
                   filtered_posts=s["filtered_posts"], authors=len(votes[w]),
                   **{k: c[k] for k in ("bull", "bear", "neutral", "unknown")})
        row["status"], row["reason"] = stage_status(row)
        rows.append(row)
    return rows, receipt, file_hash, post_filter.VERSION


def write_stage(args):
    rows, receipt, file_hash, filter_version = stage(args)
    quotes = read_quotes(args)
    for r in rows:
        stop = min((date.fromisoformat(r["week"]) + timedelta(days=6)).isoformat(), args.as_of)
        last = max((d for d in quotes if r["week"] <= d <= stop), default=None)
        r.update(priceDate=last, close=quotes.get(last))
    snap = json.loads((args.labels.parent / "snapshot_manifest.json").read_bytes()) if (args.labels.parent / "snapshot_manifest.json").exists() else {}
    taken = snap.get("taken_at_utc")
    meta = dict(kind="STAGE", status=receipt["status"], version=f"stage-{taken or receipt['at_utc']}",
                snapshotAt=taken and f"{taken[:4]}-{taken[4:6]}-{taken[6:8]}T{taken[9:11]}:{taken[11:13]}:{taken[13:15]}Z",
                chunksImported=receipt["chunks_imported"], chunksTotal=receipt["chunks_total"], labelsSha256=file_hash,
                identity=args.identity, filter=filter_version)
    if getattr(args, "fill_plan", None):
        fl = getattr(args, "fill_labels", None)
        meta["fill"] = dict(protocol="qqq-x-week-fill-v1", planSha256=_sha(args.fill_plan),
                            ledgerSha256=_sha(args.fill_snapshot / "probe_ledger.sqlite3"), labelsSha256=fl and _sha(fl))
    publish_json(dict(asOf=args.as_of, method=STAGE_METHOD, stage=meta, weeks=rows), args.output)
    print(json.dumps(dict(weeks=len(rows), **Counter(r["status"] or r["reason"] for r in rows)), indent=1))


def _sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_quotes(args):
    quotes = {}
    with args.daily.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            quotes[r["date"]] = float(r["close"])
    with args.tail.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["symbol"] == "US.QQQ" and r["frequency"] == "DAY" and r["autype"] == "0" and r["research_eligible"] == "1":
                quotes[r["local_date"]] = float(r["close"])
    return quotes


def build(args):
    rows, coverage, weekly = monthly_sample(args)
    if args.command == "draw":
        args.output.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return
    if args.command == "final":
        counts = rows
        method = "s1-bare-author-month-final-v1"
    else:
        labels = json.loads(args.labels.read_bytes())
        if set(labels) != {r["key"] for r in rows}:
            raise ValueError("review does not cover this exact draw")
        counts = defaultdict(Counter)
        for r in rows:
            lab = labels[r["key"]]
            if lab["text_sha256"] != r["text_sha256"] or lab["stance"] not in ("bull", "bear", "neutral", "unknown"):
                raise ValueError("invalid review or source revision")
            counts[r["month"]][lab["stance"]] += 1
        method = "s1-bare-author-month-text-review-v1"
    quotes = read_quotes(args)
    result = []
    for m in months(args.as_of):
        last = max((d for d in quotes if d.startswith(m) and d <= args.as_of), default=None)
        c = counts[m]
        result.append(dict(month=m, **coverage[m], **{s: c[s] for s in ("bull","bear","neutral","unknown")},
                           priceDate=last, close=quotes.get(last)))
    extra = {}
    if weekly:
        wcounts, wcoverage = weekly
        extra["weeks"] = []
        for w in weeks(args.as_of):
            stop = min((date.fromisoformat(w) + timedelta(days=6)).isoformat(), args.as_of)
            last = max((d for d in quotes if w <= d <= stop), default=None)
            c, cov = wcounts[w], wcoverage[w]
            extra["weeks"].append(dict(week=w, **cov, **{s: c[s] for s in ("bull","bear","neutral","unknown")},
                                       reason=week_reason(cov, c), priceDate=last, close=quotes.get(last)))
    latest = sorted(day for day in quotes if day <= args.as_of)[-90:]
    publish_json(dict(asOf=args.as_of, method=method, months=result, **extra, **getattr(args, "filter_meta", {}),
                      displayCloses={d: quotes[d] for d in latest if d <= args.as_of}), args.output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["draw","build","final","coverage","stage"])
    parser.add_argument("--as-of", required=True)
    for name in ("research","plan","snapshot","output","labels","daily","tail"):
        parser.add_argument("--"+name, type=Path, required=name in ("research","plan","snapshot","output"))
    parser.add_argument("--identity", help="Expected full inference identity for final merged S1 labels")
    for name in ("fill-plan", "fill-snapshot", "fill-labels"):
        parser.add_argument("--"+name, type=Path, help="stage only: the week-fill collection's plan, snapshot and labels")
    args = parser.parse_args()
    if args.command == "coverage":
        coverage(args); sys.exit(0)
    if args.command != "draw" and not (args.labels and args.daily and args.tail):
        parser.error("build and final require labels, daily prices and the price tail")
    if args.command in ("final", "stage") and (not args.identity or len(args.identity) != 64):
        parser.error("final and stage require a full pinned inference identity")
    if bool(args.fill_plan) != bool(args.fill_snapshot) or (args.fill_labels and not args.fill_plan):
        parser.error("--fill-plan and --fill-snapshot go together; --fill-labels needs both")
    if args.command == "stage":
        write_stage(args); sys.exit(0)
    build(args)
