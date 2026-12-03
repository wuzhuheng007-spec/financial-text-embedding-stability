"""Fold-local encoders, ridge with a fixed tuning budget, and the evaluation statistics. Numpy only."""
from __future__ import annotations

import math

import numpy as np

PRICE = ["beta", "xret_lag1", "xret_mean5", "xret_mean21", "ret_vol21", "spy_ret_lag1"]


def pca_fit(X: np.ndarray, k: int):
    if X.shape[0] <= k:
        return None
    mu = X.mean(0)
    _, _, vt = np.linalg.svd(X - mu, full_matrices=False)
    return mu, vt[:k]


def pca_apply(model, X: np.ndarray, k: int) -> np.ndarray:
    if model is None:
        return np.zeros((X.shape[0], k))
    mu, comp = model
    return (X - mu) @ comp.T


def block_price(rows) -> np.ndarray:
    return np.array([[r[c] for c in PRICE] for r in rows], dtype=float)


def block_sec(rows, train_rows, vecs: np.ndarray, k: int) -> np.ndarray:
    tr_idx = sorted({r["sec_vec"] for r in train_rows if r.get("sec_available")})
    model = pca_fit(vecs[tr_idx], k) if tr_idx else None
    out = []
    for r in rows:
        if r.get("sec_available"):
            z = pca_apply(model, vecs[[r["sec_vec"]]], k)[0]
            ch = 0.0
            if r.get("sec_prev_vec") is not None:
                ch = 1.0 - float(vecs[r["sec_vec"]] @ vecs[r["sec_prev_vec"]])
            out.append([*z, math.log1p(r["sec_days_since"]), r["sec_is_10k"], ch, 1.0])
        else:
            out.append([0.0] * k + [0.0, 0.0, 0.0, 0.0])
    return np.array(out, dtype=float)


def block_news(rows, train_rows, title_vec: dict, k: int) -> np.ndarray:
    def mean_vec(r):
        vs = [title_vec[x] for x in r.get("news_keys", []) if x in title_vec]
        return np.mean(vs, 0) if vs else None
    tr = [v for v in (mean_vec(r) for r in train_rows) if v is not None]
    model = pca_fit(np.array(tr), k) if len(tr) > k else None
    out = []
    for r in rows:
        v = mean_vec(r)
        z = pca_apply(model, v[None, :], k)[0] if v is not None else np.zeros(k)
        ok = 1.0 if r["news_status"] in ("HAS_NEWS", "NO_NEWS") else 0.0
        out.append([math.log1p(r["news_count"]), *z, ok, 1.0 if r["news_count"] else 0.0])
    return np.array(out, dtype=float)


def design(group_blocks: list[str], rows, train_rows, ctx) -> np.ndarray:
    parts = []
    for b in group_blocks:
        if b == "price":
            parts.append(block_price(rows))
        elif b == "sec":
            parts.append(block_sec(rows, train_rows, ctx["sec_vecs"], ctx["k_sec"]))
        elif b == "news":
            parts.append(block_news(rows, train_rows, ctx["title_vec"], ctx["k_news"]))
    return np.hstack(parts)


def standardize(Xtr: np.ndarray, X: np.ndarray):
    mu, sd = Xtr.mean(0), Xtr.std(0)
    keep = sd > 1e-12
    Z = np.zeros_like(X)
    Z[:, keep] = (X[:, keep] - mu[keep]) / sd[keep]
    return Z


def ridge_fit(X: np.ndarray, y: np.ndarray, alpha: float):
    ym = y.mean()
    A = X.T @ X + alpha * np.eye(X.shape[1])
    w = np.linalg.solve(A, X.T @ (y - ym))
    return w, ym


def ridge_predict(model, X):
    w, b = model
    return X @ w + b


def moving_block_ci(daily: np.ndarray, block: int, draws: int, seed: int) -> tuple[float, float, float]:
    """Mean of a daily series with a moving-block bootstrap 95% interval (each element = one whole day)."""
    n = len(daily)
    if n == 0:
        return float("nan"), float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    nb = math.ceil(n / block)
    starts_max = max(1, n - block + 1)
    means = np.empty(draws)
    for i in range(draws):
        s = rng.integers(0, starts_max, nb)
        idx = (s[:, None] + np.arange(block)[None, :]).ravel()[:n]
        means[i] = daily[np.minimum(idx, n - 1)].mean()
    return float(daily.mean()), float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))


def spearman(a, b) -> float:
    ra = np.argsort(np.argsort(a)); rb = np.argsort(np.argsort(b))
    if np.std(ra) == 0 or np.std(rb) == 0:
        return float("nan")
    return float(np.corrcoef(ra, rb)[0, 1])
