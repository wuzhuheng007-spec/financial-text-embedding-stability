"""Adjacent-week pairs of the weekly out-of-sample rows (qqq-x-weekly-oos-v1 rows from scripts/qqq_x_10y/weekly_oos.py):
every week with a change against the calendar week right before, whether it entered the 21 + 19 comparison, and why
not. Saved 2026-12-05 from the inline run that wrote adjacent_pairs.csv / adjacent_pairs_private.csv.
  python adjacent_pairs.py WEEKLY_ROWS_PRIVATE.csv WEEKLY_OOS.json OUTDIR"""
import csv, json, sys
from collections import Counter
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8")))
last = json.load(open(sys.argv[2], encoding="utf-8"))["inputs"]["price_last_day"]
pub, priv = [], []
for i, r in enumerate(rows):
    if r["change"] == "":
        continue
    prev = rows[i - 1]
    inc = r["r_q"] != "" and r["q_down"] != ""
    why = "" if inc else ("NO_FUTURE_RETURN: exit day after the last price day " + last if r["entry"] else "NO_ENTRY_DAY")
    grp = ("rose" if float(r["change"]) > 0 else "not_rose") if inc else "excluded"
    pub.append(dict(prev_week=prev["week"], week=r["week"], prev_bear=prev["bear"], prev_eligible=int(prev["bull"]) + int(prev["bear"]) + int(prev["neutral"]),
                    prev_share_pct=round(float(prev["share"]), 2), bear=r["bear"], eligible=int(r["bull"]) + int(r["bear"]) + int(r["neutral"]),
                    share_pct=round(float(r["share"]), 2), change_pp=round(float(r["change"]), 2), entry=r["entry"], exit=r["exit"] or "",
                    in_21_19=inc, group=grp, excluded_reason=why))
    priv.append(dict(pub[-1], r_q=r["r_q"], q_down=r["q_down"], resid=r["resid"], rel_weak=r["rel_weak"]))
for name, data in (("adjacent_pairs.csv", pub), ("adjacent_pairs_private.csv", priv)):
    with open(f"{sys.argv[3]}/{name}", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(data[0])); w.writeheader(); w.writerows(data)
print(len(pub), dict(Counter(p["group"] for p in pub)), [p["week"] for p in pub if not p["in_21_19"]])
