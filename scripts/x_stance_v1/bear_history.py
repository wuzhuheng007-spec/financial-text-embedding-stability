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
    for unit in data:
        month = unit["month"]
        if month not in months(args.as_of) or unit["day"] > args.as_of or unit["query_id"] != "Q_BARE":
            continue
        state = states.get(unit["unit_id"])
        if final and state in (None, "NOT_RUN", "OPEN"):
            raise ValueError("bare-query collection is unfinished")
        if state != "COMPLETE":
            continue
        hours[month].add(unit["slice_id"])
        week = week_of(unit["day"])
        if week in week_keys:
            whours[week].add(unit["slice_id"])
        rows = ps.unit_sets(ps.read_pages(args.snapshot, unit["unit_id"]), unit["since_time"], unit["until_time"])["MAIN"]
        for pid, post in rows.items():
            author = ps.author_id(post)
            if author:
                if final:
                    norm = provider.normalize_twitterapi_io(post, now="", batch="", mode="RETROSPECTIVE_VISIBLE_NOW")
                    label = labels.get(pid)
                    if not norm["author_text"].strip():
                        vote = "unknown"
                    elif not label or label["text_hash"] != norm["text_hash"]:
                        raise ValueError("missing label or content revision mismatch")
                    else:
                        vote = {"bullish":"bull","bearish":"bear","neutral":"neutral"}.get(label["label_class"], "unknown")
                    groups[month][str(author)][pid] = vote
                    if week in week_keys:
                        wgroups[week][str(author)][pid] = vote
                else:
                    groups[month][str(author)][pid] = post["text"]
    coverage = {m: dict(hours=len(hours[m]), authors=len(groups[m])) for m in months(args.as_of)}
    if final:
        weekly = (author_votes(wgroups), {w: dict(hours=len(whours[w]), authors=len(wgroups[w])) for w in weeks(args.as_of)})
        return author_votes(groups), coverage, weekly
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


def author_votes(groups):
    """One vote per author per period: the majority of that author's valid posts, ties neutral."""
    counts = defaultdict(Counter)
    for period, authors in groups.items():
        for items in authors.values():
            votes = Counter(s for s in items.values() if s != "unknown")
            leaders = [k for k in votes if votes[k] == max(votes.values())]
            counts[period][leaders[0] if len(leaders) == 1 else "neutral" if leaders else "unknown"] += 1
    return counts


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
    quotes = {}
    with args.daily.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            quotes[r["date"]] = float(r["close"])
    with args.tail.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["symbol"] == "US.QQQ" and r["frequency"] == "DAY" and r["autype"] == "0" and r["research_eligible"] == "1":
                quotes[r["local_date"]] = float(r["close"])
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
            c = wcounts[w]
            extra["weeks"].append(dict(week=w, **wcoverage[w], **{s: c[s] for s in ("bull","bear","neutral","unknown")},
                                       priceDate=last, close=quotes.get(last)))
    latest = sorted(day for day in quotes if day <= args.as_of)[-90:]
    import tempfile
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=args.output.parent, delete=False) as f:
        json.dump(dict(asOf=args.as_of, method=method, months=result, **extra,
                       displayCloses={d: quotes[d] for d in latest if d <= args.as_of}), f, indent=2)
        tmp = f.name
    os.replace(tmp, args.output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["draw","build","final"])
    parser.add_argument("--as-of", required=True)
    for name in ("research","plan","snapshot","output","labels","daily","tail"):
        parser.add_argument("--"+name, type=Path, required=name in ("research","plan","snapshot","output"))
    parser.add_argument("--identity", help="Expected full inference identity for final merged S1 labels")
    args = parser.parse_args()
    if args.command != "draw" and not (args.labels and args.daily and args.tail):
        parser.error("build and final require labels, daily prices and the price tail")
    if args.command == "final" and (not args.identity or len(args.identity) != 64):
        parser.error("final requires a full pinned inference identity")
    build(args)
