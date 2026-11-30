"""Neighbour tables for the four PIT-SEC cells (descriptive only; see configs/pit_sec_2020_protocol.json).
Within each cell: cosine ranking with self removed, exact ties broken by the fixed company order, near ties flagged.
Across cells: Top-2 turnover, 2nd-3rd gap, Spearman of rank orders. Coordinates are never compared across models."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

ORDER = ("AAPL", "MSFT", "AMZN", "GOOGL", "META")
NEAR = 1e-4
COMPARISONS = {"year_at_128": ("201912@128", "202412@128"), "year_at_123": ("201912@123", "202412@123"),
               "chunk_in_201912": ("201912@128", "201912@123"), "chunk_in_202412": ("202412@128", "202412@123")}


def ranking(vecs: np.ndarray, names: list[str]) -> dict:
    sim = vecs @ vecs.T
    out = {}
    for i, a in enumerate(names):
        others = [(float(np.float32(sim[i, j])), ORDER.index(b), b) for j, b in enumerate(names) if j != i]
        others.sort(key=lambda t: (-t[0], t[1]))
        sims = [t[0] for t in others]
        out[a] = dict(order=[t[2] for t in others], sims=sims,
                      exact_ties=sum(sims[k] == sims[k + 1] for k in range(len(sims) - 1)),
                      near_ties=[k for k in range(len(sims) - 1) if abs(sims[k] - sims[k + 1]) < NEAR],
                      gap_2_3=sims[1] - sims[2] if len(sims) >= 3 else None)
    return out


def turnover(a: list[str], b: list[str], k: int = 2) -> float:
    return 1 - len(set(a[:k]) & set(b[:k])) / k


def spearman(a: list[str], b: list[str]) -> float:
    ra = {x: i for i, x in enumerate(a)}; rb = {x: i for i, x in enumerate(b)}
    n = len(a)
    d2 = sum((ra[x] - rb[x]) ** 2 for x in a)
    return 1 - 6 * d2 / (n * (n * n - 1))


def compare(cells: dict) -> dict:
    """cells: {"201912@128": {company: ranking entry}, ...}"""
    res = {}
    for name, (x, y) in COMPARISONS.items():
        per = {c: dict(top2_turnover=turnover(cells[x][c]["order"], cells[y][c]["order"]),
                       spearman=spearman(cells[x][c]["order"], cells[y][c]["order"]),
                       top2_a=cells[x][c]["order"][:2], top2_b=cells[y][c]["order"][:2])
               for c in cells[x] if c in cells[y]}
        res[name] = dict(per_company=per, mean_top2_turnover=float(np.mean([v["top2_turnover"] for v in per.values()])),
                         mean_spearman=float(np.mean([v["spearman"] for v in per.values()])))
    y128, y123 = res["year_at_128"]["mean_top2_turnover"], res["year_at_123"]["mean_top2_turnover"]
    c19, c24 = res["chunk_in_201912"]["mean_top2_turnover"], res["chunk_in_202412"]["mean_top2_turnover"]
    sign = lambda v: "year>chunk" if v > 0 else "chunk>year" if v < 0 else "equal"
    crossings = {"128_vs_201912": sign(y128 - c19), "128_vs_202412": sign(y128 - c24),
                 "123_vs_201912": sign(y123 - c19), "123_vs_202412": sign(y123 - c24)}
    res["year_vs_chunk"] = dict(crossings=crossings, reverses=len(set(crossings.values())) > 1)
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cells", nargs=4, type=Path, required=True, help="run dirs in order 201912@128 201912@123 202412@128 202412@123")
    ap.add_argument("--output", type=Path, required=True)
    a = ap.parse_args()
    cells = {}
    for key, d in zip(("201912@128", "201912@123", "202412@128", "202412@123"), a.cells):
        meta = json.loads((d / "cell_receipt.json").read_text(encoding="utf-8"))
        cells[key] = ranking(np.load(d / "company_vectors.npy"), meta["order"])
    out = dict(cells=cells, comparisons=compare(cells))
    a.output.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out["comparisons"]["year_vs_chunk"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
