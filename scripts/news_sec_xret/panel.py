"""One row per company per trading day, built only from what was public and obtainable at the prediction cutoff.

Pure functions (tested on synthetic data in tests/test_news_sec_xret.py):
- cutoff_utc(day): 15:30 America/New_York on that day, as UTC.
- sec_time(literal): EDGAR acceptanceDateTime read conservatively (clock read as New York time).
- assign_news(...): news window (previous cutoff, this cutoff]; status HAS_NEWS / NO_NEWS / SOURCE_MISSING.
- beta_at(...): OLS beta on the 252 trading days ending t-1, at least 126 paired observations.
- build_rows(...): the panel. Every row keeps the published time, the system first-received time and the time used.
"""
from __future__ import annotations

import bisect
import hashlib
import math
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
CUTOFF_ET = time(15, 30)


def cutoff_utc(d: date) -> datetime:
    return datetime.combine(d, CUTOFF_ET, ET).astimezone(UTC)


def parse_utc(s: str) -> datetime:
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=UTC)).astimezone(UTC)


def sec_time(literal: str) -> datetime:
    """Conservative availability of an EDGAR acceptanceDateTime: its clock read as New York time (the later reading)."""
    naive = datetime.fromisoformat(literal.replace("Z", "").split(".")[0])
    as_et = naive.replace(tzinfo=ET).astimezone(UTC)
    as_utc = naive.replace(tzinfo=UTC)
    return max(as_et, as_utc)


@dataclass
class Article:
    key: str                 # vendor id + version
    tickers: tuple
    published_at: datetime   # vendor's own creation time
    received_at: datetime    # system first received time
    title: str = ""
    via: str = ""

    @property
    def available_at(self) -> datetime:
        return max(self.published_at, self.received_at)


@dataclass
class Coverage:
    """Intervals [start, end) during which the news source was connected (or gap-filled) for the listed tickers."""
    intervals: list = field(default_factory=list)

    def covers(self, lo: datetime, hi: datetime) -> bool:
        return any(a <= lo and hi <= b for a, b in self.intervals)


def news_window(days: list[date], k: int) -> tuple[datetime, datetime]:
    hi = cutoff_utc(days[k])
    lo = cutoff_utc(days[k - 1]) if k > 0 else hi - timedelta(days=1)
    return lo, hi


def assign_news(articles: list[Article], ticker: str, lo: datetime, hi: datetime, cov: Coverage) -> tuple[str, list]:
    got = [a for a in articles if ticker in a.tickers and lo < a.available_at <= hi]
    if not cov.covers(lo, hi):
        # Articles that did arrive are kept for audit, but the day is not called "no news".
        return "SOURCE_MISSING", got
    return ("HAS_NEWS" if got else "NO_NEWS"), got


def beta_at(r_i: list, r_m: list, k: int, window: int = 252, min_obs: int = 126) -> tuple[float | None, int]:
    """Uses returns at indices k-window .. k-1 only (day k is not complete at the cutoff)."""
    xs, ys = [], []
    for j in range(max(0, k - window), k):
        if r_i[j] is not None and r_m[j] is not None:
            xs.append(r_m[j]); ys.append(r_i[j])
    n = len(xs)
    if n < min_obs:
        return None, n
    mx, my = sum(xs) / n, sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    if vx <= 0:
        return None, n
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx, n


@dataclass
class Filing:
    ticker: str
    accession: str
    form: str
    accepted_literal: str
    retrieved_utc: datetime
    vec_index: int
    ok: bool

    @property
    def available_at(self) -> datetime:
        return sec_time(self.accepted_literal)


def latest_filing(filings: list[Filing], at: datetime) -> tuple[Filing | None, Filing | None]:
    """Latest filing with availability <= at, and the one before it (for the change feature)."""
    vis = [f for f in filings if f.available_at <= at]
    if not vis:
        return None, None
    vis.sort(key=lambda f: (f.available_at, f.accession))
    return vis[-1], (vis[-2] if len(vis) > 1 else None)


def build_rows(days: list[date], rets: dict[str, list], tickers: list[str], bench: str,
               filings: dict[str, list[Filing]], articles: list[Article], cov: Coverage,
               prices_retrieved_utc: datetime, cfg_beta: dict, start: date | None = None) -> list[dict]:
    """rets[ticker][k] is the CRSP return on days[k] or None. The label uses k+1 and is attached with its maturity time."""
    rm = rets[bench]
    W, M = cfg_beta["window_trading_days"], cfg_beta["min_observations"]
    rows = []
    for k, d in enumerate(days):
        if start and d < start:
            continue
        cut = cutoff_utc(d)
        lo, hi = news_window(days, k)
        for t in tickers:
            ri = rets[t]
            beta, nobs = beta_at(ri, rm, k, W, M)
            row = {"row_id": f"{t}|{d.isoformat()}", "ticker": t, "date": d.isoformat(),
                   "cutoff_utc": cut.isoformat(), "beta": beta, "beta_nobs": nobs}
            # price features (through t-1 only)
            if beta is not None:
                x = [(ri[j] - beta * rm[j]) if (ri[j] is not None and rm[j] is not None) else None
                     for j in range(max(0, k - 21), k)]
                xs = [v for v in x if v is not None]
                raw = [ri[j] for j in range(max(0, k - 21), k) if ri[j] is not None]
                row.update(xret_lag1=x[-1] if x else None,
                           xret_mean5=(sum(v for v in x[-5:] if v is not None) / max(1, sum(v is not None for v in x[-5:]))) if x else None,
                           xret_mean21=(sum(xs) / len(xs)) if xs else None,
                           ret_vol21=(math.sqrt(sum((v - sum(raw) / len(raw)) ** 2 for v in raw) / (len(raw) - 1)) if len(raw) > 2 else None),
                           spy_ret_lag1=rm[k - 1] if k > 0 else None)
            # label: matures at the close of t+1, used only for scoring
            if beta is not None and k + 1 < len(days) and ri[k + 1] is not None and rm[k + 1] is not None:
                row["label"] = ri[k + 1] - beta * rm[k + 1]
                row["label_matures_date"] = days[k + 1].isoformat()
            else:
                row["label"] = None
            # SEC
            f, prev = latest_filing(filings.get(t, []), cut)
            if f is not None and f.ok:
                row.update(sec_available=1, sec_accession=f.accession, sec_form=f.form,
                           sec_published_at=sec_time(f.accepted_literal).isoformat(),
                           sec_accepted_literal=f.accepted_literal,
                           sec_first_received_utc=f.retrieved_utc.isoformat(),
                           sec_days_since=(cut - f.available_at).total_seconds() / 86400,
                           sec_is_10k=int(f.form == "10-K"), sec_vec=f.vec_index,
                           sec_prev_vec=prev.vec_index if prev is not None and prev.ok else None)
            else:
                row.update(sec_available=0)
            # news
            status, got = assign_news(articles, t, lo, hi, cov)
            items = {a.key.split("#")[0] for a in got}  # an updated version of the same article is not a new article
            row.update(news_status=status, news_count=len(items) if status != "SOURCE_MISSING" else 0,
                       news_window_lo_utc=lo.isoformat(), news_window_hi_utc=hi.isoformat(),
                       news_keys=[a.key for a in got] if status != "SOURCE_MISSING" else [],
                       news_published_at=[a.published_at.isoformat() for a in got],
                       news_received_at=[a.received_at.isoformat() for a in got])
            # history flag: any input first received by this system after the cutoff
            late = prices_retrieved_utc > cut or (f is not None and f.retrieved_utc > cut) or \
                any(a.received_at > cut for a in got)
            row["data_class"] = "HISTORICAL_EXPLORATION" if late else "FORWARD_VERIFIABLE"
            rows.append(row)
    return rows


def row_hash(row: dict, keys: list[str]) -> str:
    return hashlib.sha256(repr([(k, row.get(k)) for k in keys]).encode()).hexdigest()
