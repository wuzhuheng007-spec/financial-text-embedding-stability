"""Chunk, embed and pool MD&A texts with a pinned PIT base model, per configs/pit_sec_2020_protocol.json.

  boundaries  tokenize every text once with each model's tokenizer, check both tokenizers give identical ids, and
              write the chunk boundaries for L=128 and L=123 (CPU only)
  smoke       synthetic-text checks on a model directory (padding mask, last-token index, finite values, width,
              batch order, single vs batch) -- with --tiny, on a 2-layer random-weight model built from the same
              pinned architecture code, so the code path is tested without the 4B weights
  run         one cell: model x L -> per-chunk vectors and the L2-normalised company vector (float32)

The model code is the pinned repository's configuration_pit.py / modeling_pit.py, imported from the local pinned copy
as a package (no download at run time)."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
import time
from pathlib import Path

import numpy as np

COMPANIES = ("AAPL", "MSFT", "AMZN", "GOOGL", "META")
TOKENIZER_FILES = ("tokenizer.json", "vocab.json", "merges.txt", "tokenizer_config.json", "special_tokens_map.json")


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 24), b""):
            h.update(b)
    return h.hexdigest()


def chunk_ids(ids: list[int], L: int) -> list[list[int]]:
    """Consecutive non-overlapping L-token slices from token 0; the shorter remainder is its own chunk."""
    if L <= 0:
        raise ValueError("L")
    return [ids[i:i + L] for i in range(0, len(ids), L)]


def pool(chunk_vectors: np.ndarray) -> np.ndarray:
    """Equal-weight mean of chunk vectors, then L2 normalisation."""
    v = chunk_vectors.astype(np.float64).mean(axis=0)
    n = np.linalg.norm(v)
    if not np.isfinite(n) or n == 0:
        raise ValueError("ZERO_OR_NONFINITE_COMPANY_VECTOR")
    return (v / n).astype(np.float32)


def load_pit_package(model_dir: Path):
    """Import the pinned configuration_pit / modeling_pit from model_dir as package 'pit_pinned'."""
    pkg = "pit_pinned"
    if pkg in sys.modules:
        return sys.modules[pkg + ".configuration_pit"], sys.modules[pkg + ".modeling_pit"]
    spec = importlib.util.spec_from_loader(pkg, loader=None, is_package=True)
    mod = importlib.util.module_from_spec(spec); mod.__path__ = [str(model_dir)]; sys.modules[pkg] = mod
    out = []
    for name in ("configuration_pit", "modeling_pit"):
        s = importlib.util.spec_from_file_location(f"{pkg}.{name}", model_dir / f"{name}.py")
        m = importlib.util.module_from_spec(s); sys.modules[f"{pkg}.{name}"] = m; s.loader.exec_module(m); out.append(m)
    return out


def load_model(model_dir: Path, device: str, dtype_name: str, tiny: bool = False):
    import torch
    cfg_mod, mdl_mod = load_pit_package(model_dir)
    dtype = dict(bfloat16=torch.bfloat16, float32=torch.float32)[dtype_name]
    if tiny:
        torch.manual_seed(0)
        cfg = cfg_mod.PITConfig(n_layer=2, n_head=2, n_embd=64, rms_norm_eps=1.1920928955078125e-07)
        model = mdl_mod.PITForCausalLM(cfg)
        for p in model.parameters():                       # c_proj weights start at zero; give them values
            torch.nn.init.normal_(p, std=0.05)
    else:
        model = mdl_mod.PITForCausalLM.from_pretrained(str(model_dir), torch_dtype=dtype, local_files_only=True)
    return model.to(device=device, dtype=dtype).eval()


def embed(model, chunks: list[list[int]], device: str, batch: int = 8) -> np.ndarray:
    """Final hidden state (after the final RMSNorm) at the last valid token of each chunk, float32, input order kept.
    Equal-length chunks are batched without padding; a mixed batch is right-padded with an attention mask."""
    import torch
    out = [None] * len(chunks)
    order = sorted(range(len(chunks)), key=lambda i: (len(chunks[i]), i))
    with torch.inference_mode():
        for s in range(0, len(order), batch):
            idx = order[s:s + batch]
            T = max(len(chunks[i]) for i in idx)
            ids = torch.full((len(idx), T), 50256, dtype=torch.long)
            mask = torch.zeros((len(idx), T), dtype=torch.long)
            for r, i in enumerate(idx):
                ids[r, :len(chunks[i])] = torch.tensor(chunks[i]); mask[r, :len(chunks[i])] = 1
            res = model(input_ids=ids.to(device), attention_mask=mask.to(device), output_hidden_states=True, use_cache=False,
                        logits_to_keep=1)
            h = res.hidden_states[-1].float().cpu()
            for r, i in enumerate(idx):
                out[i] = h[r, len(chunks[i]) - 1].numpy()
    return np.stack(out)


def smoke(model, device: str, tol: dict) -> dict:
    import torch
    rng = np.random.default_rng(SMOKE_CONFIG["seed"])
    texts = [list(map(int, rng.integers(100, 50000, n))) for n in SMOKE_CONFIG["lengths"]]
    single = np.stack([embed(model, [t], device, batch=1)[0] for t in texts])
    batched = embed(model, texts, device, batch=len(texts))           # mixed lengths -> right padding + mask
    rev = embed(model, texts[::-1], device, batch=len(texts))[::-1]    # batch order preserved
    with torch.inference_mode():                                        # last-token index: compare with a plain forward
        t = texts[1]
        h = model(input_ids=torch.tensor([t], device=device), output_hidden_states=True, use_cache=False).hidden_states[-1].float().cpu()[0]
    cos = lambda a, b: float((a * b).sum() / (np.linalg.norm(a) * np.linalg.norm(b)))
    r = dict(width=int(single.shape[1]), finite=bool(np.isfinite(single).all() and np.isfinite(batched).all()),
             max_abs_single_vs_batch=float(np.abs(single - batched).max()),
             min_cos_single_vs_batch=min(cos(a, b) for a, b in zip(single, batched)),
             max_abs_order=float(np.abs(batched - rev).max()),
             last_token_index_ok=bool(np.allclose(h[len(t) - 1].numpy(), single[1], atol=tol["abs"])),
             not_first_token=bool(not np.allclose(h[0].numpy(), single[1], atol=tol["abs"])))
    r["pass"] = (r["finite"] and r["last_token_index_ok"] and r["not_first_token"] and r["max_abs_single_vs_batch"] <= tol["abs"]
                 and r["min_cos_single_vs_batch"] >= tol["cos"] and r["max_abs_order"] <= tol["abs"])
    return r


TOL = {"bfloat16": dict(abs=0.05, cos=0.999), "float32": dict(abs=1e-4, cos=0.99999)}
SMOKE_CONFIG = {"version": "pit-sec-smoke-v1", "seed": 20261130, "lengths": [7, 12, 12, 5, 9]}


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("boundaries"); b.add_argument("--sample", type=Path, required=True); b.add_argument("--models", type=Path, nargs=2, required=True)
    b.add_argument("--output", type=Path, required=True)
    s = sub.add_parser("smoke"); s.add_argument("--model-dir", type=Path, required=True); s.add_argument("--tiny", action="store_true")
    s.add_argument("--device", default="cpu"); s.add_argument("--dtype", default="float32"); s.add_argument("--output", type=Path, required=True)
    s.add_argument("--weights-sha256", default=None, help="hash of model.safetensors as verified by the caller")
    r = sub.add_parser("run"); r.add_argument("--model-dir", type=Path, required=True); r.add_argument("--boundaries", type=Path, required=True)
    r.add_argument("--L", type=int, required=True); r.add_argument("--device", default="cuda"); r.add_argument("--dtype", default="bfloat16")
    r.add_argument("--batch", type=int, default=8); r.add_argument("--output", type=Path, required=True)
    r.add_argument("--weights-sha256", default=None, help="hash of model.safetensors as verified by the caller")
    a = ap.parse_args()
    import torch
    env = dict(torch=torch.__version__, cuda=torch.cuda.is_available(),
               device_name=torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu", python=sys.version.split()[0])
    if a.cmd == "boundaries":
        from transformers import AutoTokenizer
        tk_hash = [{f: sha(m / f) for f in TOKENIZER_FILES} for m in a.models]
        if tk_hash[0] != tk_hash[1]:
            raise SystemExit("TOKENIZERS_DIFFER: freeze one shared boundary before running")
        receipt = json.loads((a.sample / "sample_receipt.json").read_text(encoding="utf-8"))
        toks = [AutoTokenizer.from_pretrained(str(m), local_files_only=True) for m in a.models]
        out = dict(schema="pit_sec_boundaries_v1", tokenizer_sha256=tk_hash[0], env=env, companies={})
        for c in receipt["companies"]:
            if c["status"] != "OK":
                out["companies"][c["ticker"]] = dict(status=c["status"], reason=c.get("reason")); continue
            text = (a.sample / f"{c['ticker']}_mdna.txt").read_text(encoding="utf-8")
            assert hashlib.sha256(text.encode("utf-8")).hexdigest() == c["mdna_sha256"]
            ids = [t(text, add_special_tokens=False)["input_ids"] for t in toks]
            if ids[0] != ids[1]:
                raise SystemExit(f"TOKEN_IDS_DIFFER {c['ticker']}")
            out["companies"][c["ticker"]] = dict(status="OK", mdna_sha256=c["mdna_sha256"], tokens=len(ids[0]),
                                                 ids_sha256=hashlib.sha256(json.dumps(ids[0]).encode()).hexdigest(),
                                                 chunks={str(L): dict(n=len(chunk_ids(ids[0], L)), last_len=len(chunk_ids(ids[0], L)[-1])) for L in (128, 123)},
                                                 ids=ids[0])
        a.output.parent.mkdir(parents=True, exist_ok=True)
        a.output.write_text(json.dumps(out), encoding="utf-8")
        print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "ids"} for k, v in out["companies"].items()}, indent=1))
    elif a.cmd == "smoke":
        t0 = time.time()
        model = load_model(a.model_dir, a.device, a.dtype, tiny=a.tiny)
        res = dict(model_dir=str(a.model_dir), tiny=a.tiny, device=a.device, dtype=a.dtype, env=env, tolerance=TOL[a.dtype],
                   weights_sha256=a.weights_sha256, embed_code_sha256=sha(Path(__file__)), smoke_config=SMOKE_CONFIG,
                   **smoke(model, a.device, TOL[a.dtype]), seconds=round(time.time() - t0, 1))
        a.output.parent.mkdir(parents=True, exist_ok=True)
        a.output.write_text(json.dumps(res, indent=1), encoding="utf-8"); print(json.dumps(res, indent=1))
        return 0 if res["pass"] else 1
    else:
        bnd = json.loads(a.boundaries.read_text(encoding="utf-8"))
        model = load_model(a.model_dir, a.device, a.dtype)
        a.output.mkdir(parents=True, exist_ok=False)
        vec, meta = {}, dict(model_dir=str(a.model_dir), L=a.L, device=a.device, dtype=a.dtype, env=env,
                             weights_sha256=a.weights_sha256, embed_code_sha256=sha(Path(__file__)),
                             boundaries_sha256=sha(a.boundaries), companies={})
        t0 = time.time()
        for tk in COMPANIES:
            c = bnd["companies"][tk]
            if c["status"] != "OK":
                meta["companies"][tk] = dict(status="MISSING"); continue
            ch = chunk_ids(c["ids"], a.L)
            cv = embed(model, ch, a.device, a.batch)
            if not np.isfinite(cv).all():
                raise SystemExit(f"NONFINITE {tk}")
            np.save(a.output / f"{tk}_chunks.npy", cv)
            vec[tk] = pool(cv)
            meta["companies"][tk] = dict(status="OK", chunks=len(ch), last_len=len(ch[-1]), width=int(cv.shape[1]),
                                         chunks_npy_sha256=sha(a.output / f"{tk}_chunks.npy"))
        np.save(a.output / "company_vectors.npy", np.stack([vec[t] for t in COMPANIES if t in vec]))
        meta.update(order=[t for t in COMPANIES if t in vec], seconds=round(time.time() - t0, 1),
                    company_vectors_sha256=sha(a.output / "company_vectors.npy"))
        (a.output / "cell_receipt.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
        print(json.dumps(meta, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
