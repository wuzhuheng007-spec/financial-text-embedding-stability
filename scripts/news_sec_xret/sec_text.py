"""MD&A extraction for 10-K (Item 7) and 10-Q (Item 2), and chunk embeddings for one representation cell.

Extraction reuses the frozen PIT-SEC visible-text rule (scripts/pit_sec_sample_2020.visible_lines); the 10-K section
runs from "Item 7. Management's Discussion" to "Item 7A. Quantitative" or "Item 8. Financial Statements"; among all
start lines with an end, the longest span is chosen (table-of-contents entries are short). A filing without a span is
kept with reason NO_MDNA_SPAN and enters the panel as sec_available=0 for its period (never replaced).

Encoder cell "MiniLM-L6-v2@L": pinned ONNX all-MiniLM-L6-v2 (revision 1110a243, model.onnx sha256 6fd5d72f...),
consecutive non-overlapping L-token body chunks, [CLS]/[SEP] added per chunk, masked mean pooling, equal-weight mean of
chunk vectors, L2-normalised. Vectors stay private; only hashes and counts are public.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np

from scripts.pit_sec_sample_2020 import visible_lines, extract_mdna as extract_10q_mdna

SEP = r"\s*[.:\-–—]?\s*"
K_START = re.compile(rf"^item\s*7{SEP}management.{{0,3}}s\s+discussion", re.I)
K_START_BARE = re.compile(rf"^item\s*7{SEP}$", re.I)
K_START_NEXT = re.compile(r"^management.{0,3}s\s+discussion", re.I)
K_END = re.compile(rf"^item\s*(?:7a{SEP}quantitative|8{SEP}financial)", re.I)
K_END_BARE = re.compile(rf"^item\s*(?:7a|8){SEP}$", re.I)
K_END_NEXT = re.compile(r"^(quantitative|financial)", re.I)

MINILM_ONNX_SHA256 = "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452"
MINILM_TOKENIZER_SHA256 = "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037"


def extract_10k_mdna(html: str) -> tuple[str | None, dict]:
    lines = visible_lines(html)

    def is_start(i):
        return bool(K_START.match(lines[i])) or (bool(K_START_BARE.match(lines[i])) and i + 1 < len(lines)
                                                 and bool(K_START_NEXT.match(lines[i + 1])))

    def is_end(i):
        return bool(K_END.match(lines[i])) or (bool(K_END_BARE.match(lines[i])) and i + 1 < len(lines)
                                               and bool(K_END_NEXT.match(lines[i + 1])))

    spans = []
    for s in (i for i in range(len(lines)) if is_start(i)):
        b0 = s + (2 if K_START_BARE.match(lines[s]) else 1)
        e = next((j for j in range(b0, len(lines)) if is_end(j)), None)
        if e is not None:
            spans.append((sum(len(x) for x in lines[b0:e]), b0, e))
    if not spans:
        return None, {"reason": "NO_MDNA_SPAN"}
    n, a, b = max(spans, key=lambda t: (t[0], -t[1]))
    return "\n".join(lines[a:b]), {"chars": n}


def extract(form: str, html: str) -> tuple[str | None, dict]:
    if form == "10-K":
        return extract_10k_mdna(html)
    text, info = extract_10q_mdna(html)
    return text, {k: v for k, v in info.items() if k in ("reason", "chars")}


def file_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class MiniLM:
    def __init__(self, model_dir: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        onnx, tok = model_dir / "onnx" / "model.onnx", model_dir / "tokenizer.json"
        if file_sha(onnx) != MINILM_ONNX_SHA256 or file_sha(tok) != MINILM_TOKENIZER_SHA256:
            raise ValueError("pinned MiniLM files do not match their sha256")
        self.tok = Tokenizer.from_file(str(tok))
        self.tok.no_truncation(); self.tok.no_padding()
        self.cls, self.sep, self.pad = (self.tok.token_to_id(x) for x in ("[CLS]", "[SEP]", "[PAD]"))
        self.sess = ort.InferenceSession(str(onnx), providers=["CPUExecutionProvider"])
        self.identity = {"model": "sentence-transformers/all-MiniLM-L6-v2", "revision": "1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
                         "onnx_sha256": MINILM_ONNX_SHA256, "tokenizer_sha256": MINILM_TOKENIZER_SHA256,
                         "training_cutoff": "not published by the model card (pre-2021 public corpora); recorded as UNKNOWN"}

    def embed(self, text: str, L: int, batch: int = 32) -> tuple[np.ndarray, int]:
        ids = self.tok.encode(text, add_special_tokens=False).ids
        if not ids:
            raise ValueError("empty text")
        chunks = [ids[i:i + L] for i in range(0, len(ids), L)]
        out = []
        for o in range(0, len(chunks), batch):
            seqs = [[self.cls, *c, self.sep] for c in chunks[o:o + batch]]
            w = max(map(len, seqs))
            x = np.full((len(seqs), w), self.pad, dtype=np.int64)
            m = np.zeros_like(x)
            for i, s in enumerate(seqs):
                x[i, :len(s)] = s; m[i, :len(s)] = 1
            h = self.sess.run(None, {"input_ids": x, "attention_mask": m, "token_type_ids": np.zeros_like(x)})[0]
            mm = m[:, :, None].astype(np.float64)
            out.append((h.astype(np.float64) * mm).sum(1) / mm.sum(1))
        v = np.vstack(out).mean(0)
        return v / np.linalg.norm(v), len(chunks)

    def embed_short(self, texts: list[str]) -> np.ndarray:
        """One vector per short text (news titles), truncated at 128 body tokens."""
        vs = []
        for t in texts:
            ids = self.tok.encode(t, add_special_tokens=False).ids[:128] or [self.sep]
            x = np.array([[self.cls, *ids, self.sep]], dtype=np.int64)
            m = np.ones_like(x)
            h = self.sess.run(None, {"input_ids": x, "attention_mask": m, "token_type_ids": np.zeros_like(x)})[0][0]
            v = h.mean(0); vs.append(v / np.linalg.norm(v))
        return np.array(vs)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--private", required=True)
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--L", type=int, nargs="+", default=[128, 123])
    a = ap.parse_args(argv)
    priv = Path(a.private)
    man = json.loads((priv / "sec_manifest.json").read_text(encoding="utf-8"))
    enc = MiniLM(Path(a.model_dir))
    import hashlib as h
    rows, vecs = [], {L: [] for L in a.L}
    for f in man["filings"]:
        key = h.sha256(f["doc_url"].encode()).hexdigest()
        html = (priv / "sec_cache" / f"{key}.bin").read_bytes().decode("utf-8", errors="replace")
        text, info = extract(f["form"], html)
        r = {k: f[k] for k in ("ticker", "cik", "accessionNumber", "form", "reportDate", "acceptanceDateTime",
                               "retrieved_utc", "doc_sha256")}
        r["mdna_status"] = "OK" if text else info.get("reason", "NO_MDNA_SPAN")
        r["mdna_chars"] = len(text) if text else 0
        r["mdna_sha256"] = h.sha256(text.encode()).hexdigest() if text else None
        for L in a.L:
            if text:
                v, n = enc.embed(text, L)
                r[f"chunks_{L}"] = n
                vecs[L].append(v.astype(np.float32))
            else:
                vecs[L].append(np.full(384, np.nan, dtype=np.float32))
        rows.append(r)
    for L in a.L:
        np.save(priv / f"sec_vec_MiniLM-L6-v2@{L}.npy", np.vstack(vecs[L]))
    (priv / "sec_text_index.json").write_text(json.dumps({"encoder": enc.identity, "rows": rows}, indent=1), encoding="utf-8")
    ok = sum(r["mdna_status"] == "OK" for r in rows)
    print(json.dumps({"filings": len(rows), "mdna_ok": ok, "by_status": {s: sum(r["mdna_status"] == s for r in rows) for s in {r["mdna_status"] for r in rows}}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
