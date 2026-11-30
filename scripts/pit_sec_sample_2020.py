"""Freeze the 2020 10-Q MD&A sample of configs/pit_sec_2020_protocol.json.
Per company: the latest original 10-Q accepted by EDGAR in 2020 up to the as-of time, its primary document, and the
MD&A (Item 2) text by the frozen rule. Raw bytes, text and the receipt go to a private output directory. The SEC
contact comes from SEC_USER_AGENT and is never written. `extract_mdna` is pure and tested on synthetic HTML."""
from __future__ import annotations

import argparse
import hashlib
import html as htmllib
import json
import re
import sys
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
ET = ZoneInfo("America/New_York")
SEP = r"\s*[.:\-–—]?\s*"
START = re.compile(rf"^item\s*2{SEP}management.{{0,3}}s\s+discussion", re.I)
START_BARE = re.compile(rf"^item\s*2{SEP}$", re.I)
START_NEXT = re.compile(r"^management.{0,3}s\s+discussion", re.I)
END = re.compile(rf"^item\s*(?:3{SEP}quantitative|4{SEP}controls)", re.I)
END_BARE = re.compile(rf"^item\s*[34]{SEP}$", re.I)
END_NEXT = re.compile(r"^(quantitative|controls)", re.I)
BLOCK = {"p", "div", "br", "tr", "li", "table", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "td", "th"}


class Visible(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        elif tag in BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def visible_lines(html: str) -> list[str]:
    p = Visible(); p.feed(html); p.close()
    text = htmllib.unescape("".join(p.parts))
    text = re.sub(r"[  -​  　\t\r\f\v ]+", " ", text)
    return [ln.strip() for ln in text.split("\n") if ln.strip()]


def extract_mdna(html: str) -> tuple[str | None, dict]:
    lines = visible_lines(html)

    def is_start(i):
        return bool(START.match(lines[i])) or (bool(START_BARE.match(lines[i])) and i + 1 < len(lines) and bool(START_NEXT.match(lines[i + 1])))

    def is_end(i):
        return bool(END.match(lines[i])) or (bool(END_BARE.match(lines[i])) and i + 1 < len(lines) and bool(END_NEXT.match(lines[i + 1])))

    starts = [i for i in range(len(lines)) if is_start(i)]
    spans = []
    for s in starts:
        body0 = s + (2 if START_BARE.match(lines[s]) else 1)
        e = next((j for j in range(body0, len(lines)) if is_end(j)), None)
        if e is not None:
            spans.append((sum(len(x) for x in lines[body0:e]), body0, e))
    info = dict(lines=len(lines), start_candidates=len(starts), spans=[(n, a, b) for n, a, b in spans])
    if not spans:
        return None, dict(info, reason="NO_ITEM2_TO_ITEM3_OR_4_SPAN")
    n, a, b = max(spans, key=lambda t: (t[0], -t[1]))
    if sum(1 for t in spans if t[0] == n) > 1:
        return None, dict(info, reason="TIED_LONGEST_SPANS")
    return "\n".join(lines[a:b]), dict(info, chosen=(a, b), chars=n)


def acceptance(v: str) -> datetime:
    d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    return d.replace(tzinfo=ET) if d.tzinfo is None else d.astimezone(ET)


def main() -> int:
    sys.path.insert(0, str(ROOT / "src"))
    from dataclasses import replace
    from finembed.config import load_config
    from finembed.sec import SecClient, contact_from_environment, _rows
    ap = argparse.ArgumentParser()
    ap.add_argument("--protocol", type=Path, default=ROOT / "configs/pit_sec_2020_protocol.json")
    ap.add_argument("--output", type=Path, required=True)
    a = ap.parse_args()
    proto_bytes = a.protocol.read_bytes(); proto = json.loads(proto_bytes)
    a.output.mkdir(parents=True, exist_ok=False)
    cfg = load_config(ROOT / "configs/smoke.yaml")
    client = SecClient(replace(cfg, cache=a.output / "cache"), contact_from_environment())
    as_of = datetime(2020, 12, 31, 23, 59, 59, tzinfo=ET); start = datetime(2020, 1, 1, tzinfo=ET)
    out = []
    for c in proto["companies"]:
        rec = dict(ticker=c["ticker"], cik=c["cik"])
        try:
            main_js, _ = client.json(f"https://data.sec.gov/submissions/CIK{c['cik']}.json")
            rows = _rows(main_js["filings"]["recent"])
            for f in main_js["filings"].get("files", []):
                if not re.fullmatch(r"CIK\d{10}-submissions-\d{3}\.json", f["name"]):
                    raise RuntimeError("UNEXPECTED_HISTORY_NAME")
                old, _ = client.json(f"https://data.sec.gov/submissions/{f['name']}")
                rows.extend(_rows(old))
            q = [r for r in rows if r.get("form") == "10-Q" and start <= acceptance(r["acceptanceDateTime"]) <= as_of]
            if not q:
                rec["status"] = "MISSING"; rec["reason"] = "NO_ORIGINAL_10Q_ACCEPTED_IN_2020"; out.append(rec); continue
            r = max(q, key=lambda r: (acceptance(r["acceptanceDateTime"]), r["accessionNumber"]))
            acc = acceptance(r["acceptanceDateTime"])
            url = f"https://www.sec.gov/Archives/edgar/data/{int(c['cik'])}/{r['accessionNumber'].replace('-', '')}/{r['primaryDocument']}"
            body, meta = client.get(url)
            raw_path = a.output / f"{c['ticker']}_{r['accessionNumber']}_{r['primaryDocument']}"
            raw_path.write_bytes(body)
            text, info = extract_mdna(body.decode("utf-8", errors="replace"))
            rec.update(accession=r["accessionNumber"], form=r["form"], filing_date=r.get("filingDate"), report_date=r.get("reportDate"),
                       acceptance_raw=r["acceptanceDateTime"], acceptance_et=acc.isoformat(),
                       days_from_acceptance_to_as_of=round((as_of - acc).total_seconds() / 86400, 2),
                       primary_document=r["primaryDocument"], url=url, raw_sha256=meta["sha256"], raw_bytes=meta["bytes"],
                       retrieved_utc=meta.get("retrieved_utc"), extraction=info,
                       other_2020_original_10q=sorted(x["accessionNumber"] for x in q if x is not r))
            if text is None:
                rec.update(status="MISSING", reason=info["reason"])
            else:
                tp = a.output / f"{c['ticker']}_mdna.txt"
                tp.write_text(text, encoding="utf-8", newline="\n")
                rec.update(status="OK", mdna_chars=len(text), mdna_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                           mdna_first_line=text.split("\n", 1)[0][:120])
        except Exception as e:                                      # recorded, never replaced
            rec.update(status="MISSING", reason=f"{type(e).__name__}: {e}"[:300])
        out.append(rec)
    receipt = dict(schema="pit_sec_2020_sample_receipt_v1", protocol_sha256=hashlib.sha256(proto_bytes).hexdigest(),
                   code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                   run_utc=datetime.utcnow().isoformat() + "Z", companies=out)
    (a.output / "sample_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print(json.dumps([{k: v for k, v in r.items() if k not in ("extraction",)} for r in out], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
