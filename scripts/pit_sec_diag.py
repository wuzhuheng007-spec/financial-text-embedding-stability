"""Diagnose PIT-SEC smoke failure (single vs batch max abs 0.25 > 0.05 in bfloat16). Fixed inputs (pit-sec-smoke-v1 seed and
lengths), fixed weights (sha checked by the caller). Nothing here changes the protocol or its tolerance.
Controls, each reported as max abs diff, the element's magnitude, that diff in bf16 ULPs at that magnitude, and cosine:
  C1 single vs mixed batch (right padding + mask)         = the failing smoke check
  C2 single vs equal-length batch of the two 12-token texts (no padding at all)
  C3 mixed batch with pad id 50256 vs pad id 0            (does anything leak through the mask)
  C4 last-token index: plain forward position len-1 vs embed(), and vs position 0
  C5 run-to-run: single twice                              (determinism)
  C6 the same in float16 (10 mantissa bits vs bfloat16's 7): single vs mixed batch, and fp16 vs bf16 single
Usage: python sec_diag.py --model-dir DIR --code WORKTREE --out JSON"""
import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np


def ulp_bf16(x):
    x = abs(float(x))
    return 2.0 ** (math.floor(math.log2(x)) - 7) if x > 0 else 2.0 ** -133


def cmp(a, b):
    d = np.abs(a - b); i = np.unravel_index(int(d.argmax()), d.shape)
    mag = max(abs(float(a[i])), abs(float(b[i])))
    cos = [float((x * y).sum() / (np.linalg.norm(x) * np.linalg.norm(y))) for x, y in zip(a.reshape(len(a), -1), b.reshape(len(b), -1))]
    return dict(max_abs=float(d.max()), at_magnitude=round(mag, 4), bf16_ulp_there=ulp_bf16(mag), diff_in_bf16_ulps=round(float(d.max()) / ulp_bf16(mag), 3),
                elements_over_0_05=int((d > 0.05).sum()), elements=int(d.size), min_cos=min(cos))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", type=Path, required=True); ap.add_argument("--code", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True); ap.add_argument("--dtypes", default="bfloat16,float16")
    a = ap.parse_args()
    sys.path.insert(0, str(a.code / "scripts")); sys.path.insert(0, str(a.code))
    import torch
    import pit_sec_embed as E
    rng = np.random.default_rng(E.SMOKE_CONFIG["seed"])
    texts = [list(map(int, rng.integers(100, 50000, n))) for n in E.SMOKE_CONFIG["lengths"]]
    res = dict(model_dir=str(a.model_dir), weights_sha256=E.sha(a.model_dir / "model.safetensors") if (a.model_dir / "model.safetensors").exists() else None,
               smoke_config=E.SMOKE_CONFIG, tolerance_unchanged=E.TOL, torch=torch.__version__, runs={})
    singles = {}
    for dt in a.dtypes.split(","):
        t0 = time.time()
        model = E.load_model(a.model_dir, "cuda", dt) if dt != "float16" else None
        if dt == "float16":
            model = E.load_model(a.model_dir, "cuda", "bfloat16").to(torch.float16)
        r = {}
        single = np.stack([E.embed(model, [t], "cuda", batch=1)[0] for t in texts])
        single2 = np.stack([E.embed(model, [t], "cuda", batch=1)[0] for t in texts])
        batched = E.embed(model, texts, "cuda", batch=len(texts))
        r["finite"] = bool(np.isfinite(single).all() and np.isfinite(batched).all())
        r["value_abs_max"] = float(np.abs(single).max()); r["value_abs_p99"] = float(np.quantile(np.abs(single), 0.99))
        r["C1_single_vs_mixed_batch"] = cmp(single, batched)
        eq = [i for i, t in enumerate(texts) if len(t) == 12]
        pair = E.embed(model, [texts[i] for i in eq], "cuda", batch=len(eq))
        r["C2_single_vs_equal_length_batch_no_padding"] = cmp(single[eq], pair)
        # C3: same mixed batch with another pad id: valid positions must not change
        orig_full = torch.full
        def full0(size, fill, **kw):
            return orig_full(size, 0 if fill == 50256 else fill, **kw)
        torch.full = full0
        try:
            batched_pad0 = E.embed(model, texts, "cuda", batch=len(texts))
        finally:
            torch.full = orig_full
        r["C3_pad_50256_vs_pad_0"] = cmp(batched, batched_pad0)
        with torch.inference_mode():
            t = texts[1]
            h = model(input_ids=torch.tensor([t], device="cuda"), output_hidden_states=True, use_cache=False).hidden_states[-1].float().cpu()[0].numpy()
        r["C4_last_token"] = dict(plain_forward_last_vs_embed=cmp(h[len(t) - 1][None], single[1][None]),
                                  plain_forward_first_vs_embed_max_abs=float(np.abs(h[0] - single[1]).max()))
        r["C5_single_run_to_run"] = cmp(single, single2)
        # per-text view of C1: which lengths carry the gap
        r["C1_by_text"] = [dict(length=len(t), **{k: v for k, v in cmp(single[i][None], batched[i][None]).items() if k in ("max_abs", "diff_in_bf16_ulps", "elements_over_0_05", "min_cos")})
                           for i, t in enumerate(texts)]
        r["seconds"] = round(time.time() - t0, 1)
        singles[dt] = single
        res["runs"][dt] = r
        del model; torch.cuda.empty_cache()
    if "bfloat16" in singles and "float16" in singles:
        res["C6_fp16_single_vs_bf16_single"] = cmp(singles["float16"], singles["bfloat16"])
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=1), encoding="utf-8", newline="\n")
    for dt, r in res["runs"].items():
        print(dt, json.dumps({k: (v if not isinstance(v, dict) else {kk: v[kk] for kk in ("max_abs", "diff_in_bf16_ulps", "min_cos") if kk in v}) for k, v in r.items() if k != "C1_by_text"}))
        print(dt, "C1_by_text", r["C1_by_text"])
    if "C6_fp16_single_vs_bf16_single" in res:
        print("C6", res["C6_fp16_single_vs_bf16_single"])


if __name__ == "__main__":
    main()
