"""Fetch the original 10-K / 10-Q primary documents of the pilot companies from SEC EDGAR (public data).

Rules (frozen in configs/news_sec_xret_pilot_v1.json):
- Only https://data.sec.gov and https://www.sec.gov. The contact comes from SEC_USER_AGENT and is never written.
- At most one request per `min_interval_seconds`. Any HTTP 429 or 403 stops the whole run at once: no retry loop.
- Every response is cached with its retrieval time (UTC) and sha256; a cached body is reused only if its hash matches.
- `retrieved_utc` is the *system first-received time* for that document. Because every retrieval happens long after the
  filings were accepted, all historical rows built from these documents are HISTORICAL_EXPLORATION (see panel.py).

Usage: python -m scripts.news_sec_xret.sec_fetch --config configs/news_sec_xret_pilot_v1.json --private <dir>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

ALLOWED = {"www.sec.gov", "data.sec.gov"}


class StopRun(RuntimeError):
    """Raised on 429/403 or any condition where the rules say stop instead of retrying."""


def contact() -> str:
    v = os.environ.get("SEC_USER_AGENT", "").strip()
    if not re.search(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", v):
        raise StopRun("SEC_USER_AGENT missing or without a contact address")
    return v


class Fetcher:
    def __init__(self, cache: Path, min_interval: float = 0.25, opener=urlopen, ua: str | None = None):
        self.cache, self.min_interval, self.opener = cache, min_interval, opener
        self.ua = ua
        self.last = 0.0
        self.requests = 0
        self.cache.mkdir(parents=True, exist_ok=True)

    def get(self, url: str) -> tuple[bytes, dict]:
        u = urlparse(url)
        if u.scheme != "https" or u.hostname not in ALLOWED:
            raise StopRun(f"non-SEC url refused: {url}")
        key = hashlib.sha256(url.encode()).hexdigest()
        bp, mp = self.cache / f"{key}.bin", self.cache / f"{key}.json"
        if bp.exists() and mp.exists():
            body = bp.read_bytes()
            meta = json.loads(mp.read_text(encoding="utf-8"))
            if meta.get("sha256") == hashlib.sha256(body).hexdigest():
                return body, {**meta, "cache_hit": True}
            raise StopRun(f"cache integrity failure for {url}")
        if self.ua is None:
            self.ua = contact()
        wait = self.min_interval - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()
        self.requests += 1
        req = Request(url, headers={"User-Agent": self.ua, "Accept-Encoding": "identity"})
        try:
            with self.opener(req, timeout=60) as r:
                if urlparse(r.geturl()).hostname not in ALLOWED:
                    raise StopRun("redirect off SEC host")
                body = r.read()
                status = r.status
        except HTTPError as e:
            if e.code in (429, 403):
                raise StopRun(f"HTTP {e.code} from SEC; stopping without retry") from e
            raise StopRun(f"HTTP {e.code} for {url}") from e
        except (URLError, TimeoutError) as e:
            raise StopRun(f"network failure {type(e).__name__} for {url}") from e
        meta = {"url": url, "retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body), "http_status": status}
        bp.write_bytes(body)
        mp.write_text(json.dumps(meta, indent=1), encoding="utf-8")
        return body, {**meta, "cache_hit": False}


def filing_rows(sub: dict) -> list[dict]:
    """Flatten an EDGAR submissions 'filings.recent'-shaped block into dict rows."""
    keys = ["accessionNumber", "form", "filingDate", "reportDate", "acceptanceDateTime", "primaryDocument"]
    cols = {k: sub.get(k, []) for k in keys}
    n = len(cols["accessionNumber"])
    return [{k: cols[k][i] if i < len(cols[k]) else None for k in keys} for i in range(n)]


def select_filings(rows: list[dict], forms: list[str], lo: str, hi: str) -> list[dict]:
    """Original forms only (amendments never substituted); acceptance literal date within [lo, hi]; de-duplicated."""
    out, seen = [], set()
    for r in rows:
        if r["form"] not in forms or r["accessionNumber"] in seen:
            continue
        d = (r.get("acceptanceDateTime") or "")[:10]
        if lo <= d <= hi:
            seen.add(r["accessionNumber"])
            out.append(r)
    return sorted(out, key=lambda r: (r["acceptanceDateTime"], r["accessionNumber"]))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--private", required=True)
    a = ap.parse_args(argv)
    cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
    sec = cfg["sec"]
    priv = Path(a.private)
    f = Fetcher(priv / "sec_cache", sec["min_interval_seconds"])
    manifest = []
    status = "COMPLETE"
    try:
        for co in cfg["companies"]:
            cik = co["cik"]
            sub, m = f.get(f"https://data.sec.gov/submissions/CIK{cik}.json")
            subj = json.loads(sub)
            rows = filing_rows(subj["filings"]["recent"])
            oldest = min((r["filingDate"] for r in rows), default="9999")
            for extra in subj["filings"].get("files", []):
                if oldest <= sec["accepted_from"]:
                    break
                b, _ = f.get(f"https://data.sec.gov/submissions/{extra['name']}")
                more = filing_rows(json.loads(b))
                rows += more
                oldest = min([oldest] + [r["filingDate"] for r in more])
            for r in select_filings(rows, sec["forms"], sec["accepted_from"], sec["accepted_to"]):
                url = (f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
                       f"{r['accessionNumber'].replace('-', '')}/{r['primaryDocument']}")
                body, dm = f.get(url)
                manifest.append({"ticker": co["ticker"], "cik": cik, **r, "doc_url": url,
                                 "doc_sha256": dm["sha256"], "doc_bytes": dm["bytes"],
                                 "retrieved_utc": dm["retrieved_utc"],
                                 "submissions_retrieved_utc": m["retrieved_utc"],
                                 "submissions_sha256": m["sha256"]})
    except StopRun as e:
        status = f"STOPPED: {e}"
    out = {"status": status, "requests_made": f.requests, "filings": manifest,
           "written_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (priv / "sec_manifest.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({"status": status, "requests_made": f.requests, "filings": len(manifest)}))
    return 0 if status == "COMPLETE" else 2


if __name__ == "__main__":
    sys.exit(main())
