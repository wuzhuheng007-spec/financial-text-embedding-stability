"""Independent check of one ten-year cell (all years, NARROW): recompute each day's 10-day return from the raw daily bars
(regime_daily_private.csv plus the moomoo tail), r = close[t+10] / open[t+1] - 1, up > +0.1 %; compare with the stored r.
  python narrow_recompute.py REGIME_DAILY.csv TAIL.csv DAYS_FORMAL_PRIVATE.csv"""
import csv, json, sys
reg = list(csv.DictReader(open(sys.argv[1], encoding="utf-8-sig")))
px = {r["date"]: (float(r["open"]), float(r["close"])) for r in reg}
for r in csv.DictReader(open(sys.argv[2], encoding="utf-8-sig")):
    d = r.get("local_date") or r.get("date")
    px.setdefault(d, (float(r["open"]), float(r["close"])))
days = sorted(px); ix = {d: i for i, d in enumerate(days)}
rows = [r for r in csv.DictReader(open(sys.argv[3], encoding="utf-8")) if r["phase"] == "NARROW" and r["r"] not in ("", "None")]
up = n = mism = 0
for r in rows:
    i = ix[r["day"]]
    if i + 10 >= len(days):
        continue
    ret = px[days[i + 10]][1] / px[days[i + 1]][0] - 1
    n += 1; up += ret > 0.001; mism += abs(ret - float(r["r"])) > 1e-9
print(json.dumps(dict(cell="ALL NARROW", up=up, n=n, stored_rows=len(rows), return_mismatches=mism)))
