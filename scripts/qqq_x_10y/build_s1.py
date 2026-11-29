"""S1 tables from the private S1 output (ledger + gzip pages), without any request (protocol qqq-x-10y-s1-summary-v1).

python -m scripts.qqq_x_10y.build_s1 --plan <s1_plan.json> --out <S1 out dir> --probe-out <probe out dir>
       --probe-plan <probe_plan.json> --cal-plan <cal_plan.json> --snapshot <market_research.sqlite>
       --public <dir> --private <dir> [--labels <jsonl post_id,label_class>]

Public: dates, counts and shares only. Private: the post-level signal-day map and the worked case with its ids.
Windows: requests grouped by gaps of more than 10 minutes in the ledger's settle times.
Remaining-cost estimate (stated as an estimate, not a bill): per year, remaining units x the mean ledger credits and
requests of that year's COMPLETE S1 units of the same query; where a query has no S1 unit yet ($QQQ before its pass),
the bare mean of that year times the probe's cash/bare credit ratio of that year (main and calibration plans, units
COMPLETE on both sides of a pair).
Extra tier ENGAGED (s1_signal.TIER_PROTOCOL): the funnel and query-gain tables again on posts with >= 10 likes or an
author with >= 5000 followers, as fetched; written as s1_tier_engaged_*.csv next to the main-sample tables.
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import probe_summary as PS
from . import s1_signal as G

GAP = timedelta(minutes=10)


def parse(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def ledger(out: Path):
    db = sqlite3.connect(f"file:{(out / 'probe_ledger.sqlite3').as_posix()}?mode=ro", uri=True)
    ust = {r[0]: r[1:] for r in db.execute("SELECT unit_id, status, pages, stop_reason, updated_utc FROM probe_units")}
    req = db.execute("SELECT n, unit_id, status, http, tweets, credits, at_utc FROM probe_requests ORDER BY n").fetchall()
    db.close()
    return ust, req


def windows(req, ust):
    ws = []
    for n, uid, st, http, tw, cr, at in req:
        t = parse(at)
        if not ws or t - ws[-1]["last"] > GAP:
            ws.append({"first": t, "last": t, "requests": 0, "credits": 0, "posts": 0, "reserved_open": 0, "non_ok": 0, "units": set()})
        w = ws[-1]; w["last"] = t; w["requests"] += 1; w["credits"] += cr; w["posts"] += tw or 0
        w["reserved_open"] += st == "RESERVED"; w["non_ok"] += st not in ("OK", "RESERVED"); w["units"].add(uid)
    out = []
    for i, w in enumerate(ws, 1):
        fin = {k: 0 for k in ("COMPLETE", "TRUNCATED", "FAILED", "UNCERTAIN", "OPEN")}
        for uid in w["units"]:
            s, _, _, upd = ust[uid]
            if s == "OPEN" or (upd and w["first"] <= parse(upd) <= w["last"] + timedelta(minutes=1)):
                fin[s] = fin.get(s, 0) + 1
        out.append({"window": i, "first_request_utc": w["first"].strftime("%Y-%m-%dT%H:%M:%SZ"), "last_request_utc": w["last"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "requests": w["requests"], "ledger_credits": w["credits"], "posts_returned": w["posts"], "reserved_open": w["reserved_open"],
                    "non_ok_requests": w["non_ok"], **{f"units_{k.lower()}_in_window": v for k, v in fin.items()}})
    return out


def unit_cost(req):
    c = defaultdict(lambda: [0, 0])
    for n, uid, st, http, tw, cr, at in req:
        c[uid][0] += 1; c[uid][1] += cr
    return c


def remaining(units, ust, req, probe_units, probe_ust, probe_req):
    cost, pc = unit_cost(req), unit_cost(probe_req)
    mean = defaultdict(lambda: [0, 0, 0])
    for u in units:
        if ust.get(u["unit_id"], ("",))[0] == "COMPLETE":
            m = mean[(u["month"][:4], u["query_id"])]; m[0] += 1; m[1] += cost[u["unit_id"]][0]; m[2] += cost[u["unit_id"]][1]
    ratio = defaultdict(lambda: [0, 0])
    for k, q in PS.pairs_of(probe_units, probe_ust).items():
        if all(s == "COMPLETE" for _, s in q.values()) and len(q) == 2:
            y = q["Q_CASH"][0]["month"][:4]; ratio[y][0] += pc[q["Q_CASH"][0]["unit_id"]][1]; ratio[y][1] += pc[q["Q_BARE"][0]["unit_id"]][1]
    rows = []
    for y in sorted({u["month"][:4] for u in units}):
        for qid in ("Q_BARE", "Q_CASH"):
            left = [u for u in units if u["month"][:4] == y and u["query_id"] == qid and ust.get(u["unit_id"], ("NOT_RUN",))[0] in ("NOT_RUN", "OPEN")]
            m = mean.get((y, qid))
            if m and m[0]:
                basis, cr, rq = "S1 mean of this query", m[2] / m[0], m[1] / m[0]
            else:
                b = mean.get((y, "Q_BARE")); r = ratio.get(y)
                if not (b and b[0] and r and r[1]):
                    rows.append({"year": y, "query_id": qid, "units_left": len(left), "basis": "none", "est_credits_left": None, "est_requests_left": None}); continue
                basis, cr, rq = f"S1 bare mean x probe cash/bare ratio {r[0] / r[1]:.3f}", b[2] / b[0] * r[0] / r[1], b[1] / b[0] * r[0] / r[1]
            rows.append({"year": y, "query_id": qid, "units_left": len(left), "basis": basis,
                         "est_credits_left": round(cr * len(left)), "est_requests_left": round(rq * len(left))})
    return rows


def query_gain(units, sets, ust):
    """Per year over PAIRED_COMPLETE slices: posts and known authors found by one query only."""
    by = defaultdict(lambda: {"C": {}, "B": {}})
    for k, q in PS.pairs_of(units, ust).items():
        if len(q) == 2 and q["Q_CASH"][1] == q["Q_BARE"][1] == "COMPLETE":
            y = q["Q_CASH"][0]["month"][:4]
            by[y]["C"].update(sets[q["Q_CASH"][0]["unit_id"]]["MAIN"]); by[y]["B"].update(sets[q["Q_BARE"][0]["unit_id"]]["MAIN"])
    rows = []
    for y, d in sorted(by.items()):
        c, b = set(d["C"]), set(d["B"])
        ac = {PS.author_id(t) for t in d["C"].values()} - {None}; ab = {PS.author_id(t) for t in d["B"].values()} - {None}
        rows.append({"year": y, "union_posts": len(c | b), "bare_new_posts": len(b - c), "cash_new_posts": len(c - b),
                     "union_authors": len(ac | ab), "bare_new_authors": len(ab - ac), "cash_new_authors": len(ac - ab)})
    return rows


def case(units, sets, ust, att, snapshot):
    """One worked case: the earliest-planned 2017 post in an after-close bare slice, traced to its signal day and outcome."""
    from . import prices as PR, forecast as F
    cand = sorted((u for u in units if u["query_id"] == "Q_BARE" and u["month"].startswith("2017") and u["hour_et"] >= 16
                   and ust.get(u["unit_id"], ("",))[0] == "COMPLETE" and sets[u["unit_id"]]["MAIN"]), key=lambda u: u["since_time"])
    if not cand:
        return None, None
    u = cand[0]
    pid, t = sorted(sets[u["unit_id"]]["MAIN"].items(), key=lambda kv: PS.created(kv[1]))[0]
    ts = PS.created(t); a = att.assign(ts)
    sd, ent = a["signal_day"], a["entry_day"]; ex = att.exit_day(sd, F.MAIN_H)
    b = PR.load(snapshot); ix = b.index()
    r = b.close[ix[ex]] / b.open[ix[ent]] - 1 if ent in ix and ex in ix else None
    pub = {"created_utc_minute": ts.strftime("%Y-%m-%dT%H:%MZ"), "et_local_minute": a["et_local"].strftime("%Y-%m-%d %H:%M %Z"),
           "et_weekday": a["et_local"].strftime("%a"), "et_date_is_trading_day": G.cal.is_trading_day(a["et_date"]),
           "close_that_day_et": G.cal.close_time_et(a["et_date"]).strftime("%H:%M") if G.cal.is_trading_day(a["et_date"]) else None,
           "part": a["part"], "signal_day": sd.isoformat(), "slice": f"{u['day']} {u['hour_et']:02d}:00-{u['hour_et'] + 1:02d}:00 ET",
           "entry": f"{ent.isoformat()} regular open (t+1)", "exit_h10": f"{ex.isoformat()} close (t+10)",
           "outcome_h10_direction": F.direction(r) if r is not None else "NOT_MATURE", "split": F.split_of(sd)}
    priv = {**pub, "post_id": pid, "unit_id": u["unit_id"], "return_h10": r}
    return pub, priv


def main(argv=None):
    ap = argparse.ArgumentParser()
    for k in ("--plan", "--out", "--probe-out", "--probe-plan", "--cal-plan", "--snapshot", "--public", "--private"):
        ap.add_argument(k, required=True)
    ap.add_argument("--labels"); ap.add_argument("--regimes")
    a = ap.parse_args(argv)
    pub, prv = Path(a.public), Path(a.private); pub.mkdir(parents=True, exist_ok=True); prv.mkdir(parents=True, exist_ok=True)
    units = json.loads(Path(a.plan).read_text(encoding="utf-8"))
    ust, req = ledger(Path(a.out))
    sets = PS.load_sets(units, Path(a.out), ust)
    p_units = json.loads(Path(a.probe_plan).read_text(encoding="utf-8")) + json.loads(Path(a.cal_plan).read_text(encoding="utf-8"))
    p_ust, p_req = ledger(Path(a.probe_out))
    att = G.Attributor(date(2016, 11, 1), date(2026, 12, 31))
    labels = {}
    if a.labels:                                   # one label file (s1_classify collect) shared by both tiers
        labels = {r["post_id"]: r["label_class"] for r in map(json.loads, open(a.labels, encoding="utf-8")) if r}

    def w(name, rows):
        with open(pub / name, "w", newline="", encoding="utf-8") as f:
            if not rows:
                f.write(""); return
            keys = [k for k in rows[0].keys() if not k.startswith("_")]        # "_" fields (author votes) stay in memory
            wr = csv.DictWriter(f, keys); wr.writeheader(); [wr.writerow({k: PS.na(r.get(k)) for k in keys}) for r in rows]
    wins = windows(req, ust); w("s1_windows.csv", wins)
    for by in ("year", "month"):
        ag = PS.aggregate(units, sets, ust, by); w(f"s1_by_{by}.csv", [{by: k, **v} for k, v in ag.items()])
    rem = remaining(units, ust, req, p_units, p_ust, p_req); w("s1_remaining_estimate.csv", rem)
    gain = query_gain(units, sets, ust); w("s1_query_gain_by_year.csv", gain)
    fs, fdays, fsig = G.funnel(units, sets, ust, att, labels); w("s1_funnel_2016_2019_sample_days.csv", fdays)
    if a.regimes:                                  # the frozen market phase of each signal day (labels only, no prices)
        ph = {r["date"]: r["phase"] for r in csv.DictReader(open(a.regimes, encoding="utf-8"))}
        for r in fsig:
            r["phase"] = ph.get(r["signal_day"], "NO_PRICE_DAY")
    ph = {r["date"]: r["phase"] for r in csv.DictReader(open(a.regimes, encoding="utf-8"))} if a.regimes else {}
    w("s1_funnel_2016_2019_signal_days.csv", fsig)
    keys = ["signal_days", "upper_bound_reaches_10", "meets_10", "status_meets_10", "status_below_10_observed", "status_missing_pages", "status_missing_labels"]

    def year_phase(rows):
        tab = defaultdict(lambda: defaultdict(int))
        for r in rows:
            k = (r["signal_day"][:4], r.get("phase", "NA"))
            tab[k]["signal_days"] += 1; tab[k]["upper_bound_reaches_10"] += r["upper_bound_reaches_10"]
            tab[k]["meets_10"] += r["status"] == "MEETS_10"; tab[k][f"status_{r['status'].lower()}"] += 1
        return [{"year": y, "phase": p, **{k: tab[(y, p)][k] for k in keys}} for (y, p) in sorted(tab)]
    w("s1_funnel_2016_2019_by_year_phase.csv", year_phase(fsig))
    # extra tier ENGAGED (likes >= 10 or author followers >= 5000, counts as fetched): the same tables, main sample untouched
    tsets = G.tier_sets(sets)
    w("s1_tier_engaged_by_year.csv", G.tier_by_year(units, sets, ust))
    w("s1_tier_engaged_query_gain_by_year.csv", query_gain(units, tsets, ust))
    ts_, tdays, tsig = G.funnel(units, tsets, ust, att, labels)
    for r in tsig:
        if ph:
            r["phase"] = ph.get(r["signal_day"], "NO_PRICE_DAY")
    w("s1_tier_engaged_funnel_2016_2019_sample_days.csv", tdays)
    w("s1_tier_engaged_funnel_2016_2019_signal_days.csv", tsig)
    w("s1_tier_engaged_funnel_2016_2019_by_year_phase.csv", year_phase(tsig))
    # whole decade: day states for both tiers, then the two forward-return tables (need the regime file and labels)
    full = {}
    for tier, ss in (("MAIN", sets), ("ENGAGED", tsets)):
        s_, _, sg = G.funnel(units, ss, ust, att, labels, first="2016-12", last="2026-11")
        for r in sg:
            r["phase"] = ph.get(r["signal_day"], "NO_PRICE_DAY") if ph else "NA"
        full[tier] = sg
        w(f"s1_signal_days_{tier.lower()}_2016_2026.csv", sg)
    returns_summary = None
    if a.regimes:
        from . import s1_returns as RT
        reg = RT.load_regimes(a.regimes)
        w("s1_day_states_by_year.csv", RT.day_states(full, reg))
        w("s1_returns_table_a_own_days.csv", RT.table_a(full, reg))
        tb, sw, returns_summary = RT.table_b(full, reg)
        w("s1_returns_table_b_same_days.csv", tb)
        w("s1_returns_table_b_bucket_switches.csv", sw)
    design = G.design_parts(att, date(2016, 12, 1), date(2026, 11, 27))
    cpub, cpriv = case(units, sets, ust, att, a.snapshot)
    # private: every MAIN post of a COMPLETE unit with its signal day and part
    with open(prv / "s1_posts_signal_private.csv", "w", newline="", encoding="utf-8") as f:
        wr = csv.writer(f); wr.writerow(["post_id", "author_id", "unit_id", "created_utc", "signal_day", "part",
                                         "likes_at_fetch", "followers_at_fetch", "tier_engaged"])
        seen = set()
        for u in units:
            s = sets.get(u["unit_id"])
            for pid, t in (s["MAIN"].items() if s else ()):
                if pid in seen:
                    continue
                seen.add(pid); x = att.assign(PS.created(t)); e = G.engagement(t)
                wr.writerow([pid, PS.author_id(t) or "", u["unit_id"], PS.created(t).strftime("%Y-%m-%dT%H:%M:%SZ"), x["signal_day"], x["part"],
                             PS.na(e["likes"]), PS.na(e["followers"]), int(e["engaged"])])
    (prv / "s1_case_private.json").write_text(json.dumps(cpriv, indent=1, default=str), encoding="utf-8")
    st = defaultdict(lambda: defaultdict(int))
    for u in units:
        st[u["query_id"]][ust.get(u["unit_id"], ("NOT_RUN",))[0]] += 1
    summ = {"protocol": "qqq-x-10y-s1-summary-v1", "plan_units": len(units), "units_by_query": {k: dict(v) for k, v in st.items()},
            "ledger_requests": len(req), "ledger_credits": sum(r[5] for r in req), "ledger_usd": round(sum(r[5] for r in req) / 100000, 4),
            "reserved_open": sum(1 for r in req if r[2] == "RESERVED"), "non_ok_requests": sum(1 for r in req if r[2] not in ("OK", "RESERVED")),
            "remaining_estimate_credits": sum(r["est_credits_left"] or 0 for r in rem),
            "remaining_estimate_requests": sum(r["est_requests_left"] or 0 for r in rem),
            "funnel_2016_12_2019_12": fs,
            "tier_engaged": {"protocol": G.TIER_PROTOCOL, "rule": f"likeCount >= {G.TIER_MIN_LIKES} or author followers >= {G.TIER_MIN_FOLLOWERS}",
                             "counts_as_of": "observed at backfill time (2026-11); direction of the historical bias unknown",
                             "role": "post-hoc sensitivity layer; the main sample is unchanged", "funnel_2016_12_2019_12": ts_},
            "status_by_tier_2016_12_2026_11": {t: dict(Counter(r["status"] for r in v)) for t, v in full.items()},
            "returns_same_day_summary": returns_summary,
            "design_signal_windows_2016_12_2026_11": design, "worked_case": cpub,
            "labels_supplied": len(labels)}
    (pub / "s1_summary.json").write_text(json.dumps(summ, indent=1, default=str), encoding="utf-8")
    print(json.dumps(summ, indent=1, default=str)[:6000])


if __name__ == "__main__":
    main()
