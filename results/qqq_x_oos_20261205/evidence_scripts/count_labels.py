"""Counts of the S1 FINAL label file by class and quality status (the inline counts quoted since 2026-11-29).
  python count_labels.py s1_labels.jsonl"""
import hashlib, json, sys
from collections import Counter
raw = open(sys.argv[1], "rb").read()
rows = [json.loads(x) for x in raw.decode("utf-8").split("\n") if x.strip()]
print(json.dumps(dict(sha256=hashlib.sha256(raw).hexdigest(), posts=len(rows), by_class=dict(Counter(r["label_class"] for r in rows)),
                      failure_by_status=dict(Counter(r["quality_status"] for r in rows if r["label_class"] == "failure")),
                      by_source=dict(Counter(r.get("source") for r in rows))), indent=1))
