"""Exploratory (not frozen): within each market phase, split signal days at the phase median of s = S/(B+S); 10-day up
rate per half against the phase base rate. Saved 2026-12-05 from the inline run that wrote phase_median_split_EXPLORATORY.csv.
  python median_split.py DAYS_FORMAL_PRIVATE.csv OUT.csv"""
import csv, math, sys
rows = [r for r in csv.DictReader(open(sys.argv[1], encoding="utf-8")) if r["r"] not in ("", "None")]
def wil(k, n, z=1.96):
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return f"{c-h:.3f}..{c+h:.3f}"
out = []
for scope in ("ALL", "TEST"):
    for ph in ("NARROW", "DRAWDOWN", "REBOUND", "OTHER"):
        xs = [r for r in rows if r["phase"] == ph and (scope == "ALL" or r["split"] == scope)]
        s = sorted(float(r["s"]) for r in xs); med = s[len(s) // 2]
        for g, sel in (("s_high(>=median)", [r for r in xs if float(r["s"]) >= med]), ("s_low(<median)", [r for r in xs if float(r["s"]) < med])):
            up = sum(float(r["r"]) > 0.001 for r in sel); dn = sum(float(r["r"]) < -0.001 for r in sel); n = len(sel)
            base = sum(float(r["r"]) > 0.001 for r in xs) / len(xs)
            out.append(dict(scope=scope, phase=ph, group=g, median_s=round(med, 4), up=up, down=dn, n=n, p_up=round(up / n, 4), up_wilson95=wil(up, n),
                            phase_base_rate=round(base, 4), diff_pp=round(100 * (up / n - base), 1), months=len({r["day"][:7] for r in sel}),
                            episodes=len({r["episode"] for r in sel})))
with open(sys.argv[2], "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
