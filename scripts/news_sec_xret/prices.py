"""Private CRSP daily extract for the pilot companies and the benchmark (read-only, streaming).

PERMNO rule (config.identity.permno_rule): the PERMNO whose CRSP Ticker equals the pilot ticker on the first trading
day of 2025, then required to cover every benchmark trading day. Output rows keep only the fields the pilot uses.
Nothing here is written to the public tree; the caller passes a private directory.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

KEEP = ["permno", "Ticker", "DlyCalDt", "DlyRet", "DlyRetMissFlg", "DlyRetDurFlg", "DlyPrc", "DlyPrevDt"]


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def resolve_permnos(csv_2025: Path, tickers: list[str], day: str = "2025-01-02") -> dict[str, str]:
    found: dict[str, set] = {t: set() for t in tickers}
    with open(csv_2025, newline="") as f:
        for r in csv.DictReader(f):
            if r["DlyCalDt"] == day and r["Ticker"] in found:
                found[r["Ticker"]].add(r["permno"])
            elif r["DlyCalDt"] > day:
                break
    out = {}
    for t, s in found.items():
        if len(s) != 1:
            raise ValueError(f"{t}: {len(s)} PERMNOs on {day}")
        out[t] = s.pop()
    return out


def parse_ret(r: dict) -> float | None:
    """A usable one-day return: numeric, finite, > -1, no missing flag, and a one-day duration flag (D1-D4, DU)."""
    try:
        v = float(r["DlyRet"])
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v) or v <= -1:
        return None
    if r.get("DlyRetMissFlg") not in ("NA", "", None):
        return None
    if r.get("DlyRetDurFlg") not in ("D1", "D2", "D3", "D4", "DU"):
        return None
    return v


def extract(segments: list[Path], permnos: dict[str, str], out: Path) -> dict:
    inv = {p: t for t, p in permnos.items()}
    n = 0
    with open(out, "w", newline="") as fo:
        w = csv.writer(fo)
        w.writerow(["ticker"] + KEEP)
        for seg in segments:
            with open(seg, newline="") as f:
                for r in csv.DictReader(f):
                    t = inv.get(r["permno"])
                    if t:
                        w.writerow([t] + [r.get(k, "") for k in KEEP])
                        n += 1
    return {"rows": n, "segments": [{"name": s.name, "sha256": sha256(s)} for s in segments], "out_sha256": sha256(out)}


def load(path: Path) -> dict[str, dict[str, float | None]]:
    """ticker -> {date: return or None}."""
    out: dict[str, dict] = {}
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            out.setdefault(r["ticker"], {})[r["DlyCalDt"]] = parse_ret(r)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--segments", nargs="+", required=True, help="CRSP daily CSVs in date order; the 2025 one resolves PERMNOs")
    ap.add_argument("--resolve-from", required=True)
    ap.add_argument("--private", required=True)
    ap.add_argument("--extra", nargs="*", default=[], help="extra tickers, e.g. QQQ for the benchmark sensitivity")
    a = ap.parse_args(argv)
    cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
    tickers = [c["ticker"] for c in cfg["companies"]] + [cfg["benchmark"]["ticker"]] + list(a.extra)
    perm = resolve_permnos(Path(a.resolve_from), tickers)
    priv = Path(a.private)
    rec = extract([Path(s) for s in a.segments], perm, priv / "crsp_pilot_daily.csv")
    rec["permnos"] = perm
    (priv / "crsp_pilot_receipt.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    print(json.dumps({"rows": rec["rows"], "segments": len(rec["segments"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
