"""End-to-end tests of scripts/run_pit_sec_cells.ps1 in a temporary directory, with no GPU and no model weights.
A fake interpreter stands in only for the expensive steps (pit_sec_embed.py smoke / run, and pit_sec_neighbors.py when a
failure is injected); every check (pit_sec_resume.py) and the neighbour tables run the real code.
Needs Windows PowerShell and an interpreter with numpy (PIT_TEST_PYTHON, default: this interpreter)."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PS1 = ROOT / "scripts" / "run_pit_sec_cells.ps1"
PY = os.environ.get("PIT_TEST_PYTHON", sys.executable)
COMPANIES = ("AAPL", "MSFT", "AMZN", "GOOGL", "META")
MODELS = ("PIT-4B-201912", "PIT-4B-202412")

FAKE = r'''
import json, os, subprocess, sys
from pathlib import Path
import numpy as np
REAL, ROOT = sys.argv[1], Path(sys.argv[2])
args = sys.argv[3:]
if args and args[0] == "-B":
    args = args[1:]
script, rest = Path(args[0]), args[1:]
def opt(k):
    return rest[rest.index(k) + 1]
if script.name == "pit_sec_embed.py" and rest and rest[0] in ("smoke", "run"):
    sys.path.insert(0, str(ROOT / "scripts"))
    import pit_sec_embed as E
    log = Path(os.environ["FAKE_LOG"]); log.open("a").write(rest[0] + " " + opt("--model-dir") + (" L=" + opt("--L") if rest[0] == "run" else "") + "\n")
    if rest[0] == "smoke":
        ok = os.environ.get("FAKE_SMOKE_PASS", "1") == "1"
        r = dict(model_dir=opt("--model-dir"), tiny=False, device=opt("--device"), dtype=opt("--dtype"), env={},
                 tolerance=E.TOL[opt("--dtype")], weights_sha256=opt("--weights-sha256"), embed_code_sha256=E.sha(Path(E.__file__)),
                 smoke_config=E.SMOKE_CONFIG, width=8, finite=True, pass_=ok)
        r["pass"] = r.pop("pass_")
        Path(opt("--output")).write_text(json.dumps(r), encoding="utf-8")
        sys.exit(0 if ok else 1)
    out = Path(opt("--output")); out.mkdir(parents=True, exist_ok=False)
    bnd = json.loads(Path(opt("--boundaries")).read_text(encoding="utf-8")); L = int(opt("--L"))
    rng = np.random.default_rng(abs(hash((opt("--model-dir"), L))) % 2**32)
    meta = dict(model_dir=opt("--model-dir"), L=L, device=opt("--device"), dtype=opt("--dtype"), env={},
                weights_sha256=opt("--weights-sha256"), embed_code_sha256=E.sha(Path(E.__file__)),
                boundaries_sha256=E.sha(Path(opt("--boundaries"))), companies={})
    vec = []
    for tk in E.COMPANIES:
        ch = E.chunk_ids(bnd["companies"][tk]["ids"], L)
        cv = rng.normal(size=(len(ch), 8)).astype(np.float32)
        np.save(out / f"{tk}_chunks.npy", cv); vec.append(E.pool(cv))
        meta["companies"][tk] = dict(status="OK", chunks=len(ch), last_len=len(ch[-1]), width=8, chunks_npy_sha256=E.sha(out / f"{tk}_chunks.npy"))
    np.save(out / "company_vectors.npy", np.stack(vec))
    meta.update(order=list(E.COMPANIES), company_vectors_sha256=E.sha(out / "company_vectors.npy"))
    (out / "cell_receipt.json").write_text(json.dumps(meta), encoding="utf-8")
    sys.exit(0)
if script.name == "pit_sec_neighbors.py" and os.environ.get("FAKE_NEIGH") == "exit1":
    sys.exit(1)
if script.name == "pit_sec_neighbors.py" and os.environ.get("FAKE_NEIGH") == "incomplete":
    Path(opt("--output")).write_text(json.dumps({"cells": {}}), encoding="utf-8"); sys.exit(0)
sys.exit(subprocess.call([REAL, "-B", str(script)] + rest))
'''


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


@unittest.skipUnless(sys.platform == "win32" and shutil.which("powershell"), "Windows PowerShell only")
class RunResume(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pit_sec_resume_test_"))
        self.priv, self.models, self.s1 = self.tmp / "private", self.tmp / "models", self.tmp / "s1"
        for d in (self.priv, self.models, self.s1):
            d.mkdir()
        hashes = {}
        for m in MODELS:
            (self.models / m).mkdir()
            w = self.models / m / "model.safetensors"; w.write_bytes(m.encode() * 1000)
            hashes[f"{m}/model.safetensors"] = dict(sha256=sha(w))
        (self.models / "pit_file_hashes.json").write_text(json.dumps(hashes), encoding="utf-8")
        rng = np.random.default_rng(1)
        bnd = {"companies": {tk: dict(status="OK", ids=[int(x) for x in rng.integers(0, 50000, 300 + 40 * i)]) for i, tk in enumerate(COMPANIES)}}
        (self.priv / "boundaries_v1.json").write_text(json.dumps(bnd), encoding="utf-8")
        self.set_s1("FINAL")
        (self.tmp / "fake.py").write_text(FAKE, encoding="utf-8")
        (self.tmp / "fakepy.cmd").write_text(f'@"{PY}" "{self.tmp / "fake.py"}" "{PY}" "{ROOT}" %*\r\n', encoding="ascii")
        self.fake_log = self.tmp / "fake_calls.log"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def set_s1(self, status, good_hash=True):
        lab = self.s1 / "s1_labels.jsonl"; lab.write_text('{"post_id": "1"}\n', encoding="utf-8", newline="\n")
        rec = dict(status=status, chunks_total=2, chunks_imported=2 if status.startswith("FINAL") else 1,
                   chunks_missing=[] if status.startswith("FINAL") else ["chunk_0002.jsonl"],
                   labels_sha256=sha(lab) if good_hash else "0" * 64)
        if status.startswith("FINAL"):
            (self.s1 / "merge_receipt.json").write_text(json.dumps(rec), encoding="utf-8")
        else:
            (self.s1 / "merge_receipt.json").unlink(missing_ok=True)
            (self.s1 / "progress_receipt.json").write_text(json.dumps(rec), encoding="utf-8")

    def run_ps(self, wait_pid=0, pattern="no_such_process_marker_zz", max_wait=0, env=None):
        e = dict(os.environ, FAKE_LOG=str(self.fake_log), **(env or {}))
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PS1), "-Private", str(self.priv),
               "-Models", str(self.models), "-Python", str(self.tmp / "fakepy.cmd"), "-S1WorkDir", str(self.s1),
               "-WaitForPid", str(wait_pid), "-S1ProcessPattern", pattern, "-PollSeconds", "1", "-MaxWaitSeconds", str(max_wait),
               "-Device", "cpu", "-Dtype", "bfloat16"]
        p = subprocess.run(cmd, capture_output=True, text=True, env=e, timeout=600)
        return p.returncode

    def calls(self):
        return self.fake_log.read_text().splitlines() if self.fake_log.exists() else []

    def status(self):
        return (self.priv / "pit_sec_run_status.txt").read_text(encoding="utf-8-sig")

    def cell_dirs(self):
        return sorted(p.name for p in self.priv.glob("cell_*"))

    def put_smoke(self, model, **over):
        sys.path.insert(0, str(ROOT / "scripts")); import pit_sec_embed as E
        r = dict(model_dir=str(self.models / model), tiny=False, device="cpu", dtype="bfloat16", tolerance=E.TOL["bfloat16"],
                 weights_sha256=sha(self.models / model / "model.safetensors"), embed_code_sha256=E.sha(Path(E.__file__)),
                 smoke_config=E.SMOKE_CONFIG)
        r["pass"] = True
        r.update(over)
        p = self.priv / f"smoke_real_{model}_bfloat16.json"
        p.write_text(over.pop("_raw", None) or json.dumps(r), encoding="utf-8")
        return p

    # ---- smoke receipts -----------------------------------------------------------------------------------------
    def test_pass_false_receipt_cannot_reach_cells(self):
        self.put_smoke(MODELS[0], **{"pass": False})
        rc = self.run_ps(env={"FAKE_SMOKE_PASS": "0"})
        self.assertNotEqual(rc, 0)
        self.assertIn("FAILED SMOKE_FAILED PIT-4B-201912", self.status())
        self.assertEqual(self.cell_dirs(), [])
        self.assertFalse(any(c.startswith("run") for c in self.calls()))
        self.assertEqual(len(list((self.priv / "rejected").glob("smoke_real_PIT-4B-201912_bfloat16.json.*"))), 1)
        self.assertFalse((self.priv / "pit_sec_run_complete.json").exists())

    def test_pass_false_receipt_is_retested_then_run_completes(self):
        self.put_smoke(MODELS[0], **{"pass": False})
        self.assertEqual(self.run_ps(), 0, self.status())
        self.assertIn("smoke " + str(self.models / MODELS[0]), self.calls())
        self.assertEqual(len(self.cell_dirs()), 4)
        done = json.loads((self.priv / "pit_sec_run_complete.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(done["cells"]), ["PIT-4B-201912@123", "PIT-4B-201912@128", "PIT-4B-202412@123", "PIT-4B-202412@128"])
        nb = json.loads((self.priv / "neighbors_bfloat16.json").read_text(encoding="utf-8"))
        self.assertTrue(all(len(nb["cells"][k]) == 5 for k in nb["cells"]))

    def test_corrupt_or_mismatched_smoke_receipts_rejected(self):
        p = self.priv / f"smoke_real_{MODELS[0]}_bfloat16.json"; p.write_text("{not json", encoding="utf-8")
        self.put_smoke(MODELS[1], weights_sha256="f" * 64)
        self.assertEqual(self.run_ps(), 0, self.status())
        smokes = [c for c in self.calls() if c.startswith("smoke")]
        self.assertEqual(len(smokes), 2)                                # both re-tested
        self.assertEqual(len(list((self.priv / "rejected").glob("smoke_real_*"))), 2)

    def test_valid_smoke_receipt_reused(self):
        for m in MODELS:
            self.put_smoke(m)
        self.assertEqual(self.run_ps(), 0, self.status())
        self.assertFalse(any(c.startswith("smoke") for c in self.calls()))

    def test_tiny_or_float32_receipt_not_reused(self):
        self.put_smoke(MODELS[0], tiny=True)
        self.put_smoke(MODELS[1], dtype="float32")
        self.assertEqual(self.run_ps(), 0, self.status())
        self.assertEqual(len([c for c in self.calls() if c.startswith("smoke")]), 2)

    # ---- cells and resume -----------------------------------------------------------------------------------------
    def test_resume_redoes_only_the_damaged_cell(self):
        self.assertEqual(self.run_ps(), 0, self.status())
        (self.priv / "pit_sec_run_complete.json").unlink()
        bad = self.priv / "cell_PIT-4B-202412_L123_bfloat16" / "MSFT_chunks.npy"
        bad.write_bytes(bad.read_bytes()[:40])                           # truncated vector file
        self.fake_log.unlink()
        self.assertEqual(self.run_ps(), 0, self.status())
        self.assertEqual([c for c in self.calls() if c.startswith("run")], [f"run {self.models / 'PIT-4B-202412'} L=123"])
        self.assertTrue((self.priv / "pit_sec_run_complete.json").exists())
        self.assertEqual(len(list((self.priv / "rejected").glob("cell_PIT-4B-202412_L123_bfloat16.*"))), 1)

    def test_changed_boundaries_reject_every_cell(self):
        self.assertEqual(self.run_ps(), 0, self.status())
        b = json.loads((self.priv / "boundaries_v1.json").read_text(encoding="utf-8")); b["note"] = "changed"
        (self.priv / "boundaries_v1.json").write_text(json.dumps(b), encoding="utf-8")
        self.fake_log.unlink()
        self.assertEqual(self.run_ps(), 0, self.status())
        self.assertEqual(len([c for c in self.calls() if c.startswith("run")]), 4)

    def test_neighbour_exit_code_and_output_checked(self):
        self.assertNotEqual(self.run_ps(env={"FAKE_NEIGH": "exit1"}), 0)
        self.assertIn("FAILED NEIGHBOURS_EXIT_1", self.status())
        self.assertFalse((self.priv / "pit_sec_run_complete.json").exists())
        self.assertNotEqual(self.run_ps(env={"FAKE_NEIGH": "incomplete"}), 0)
        self.assertIn("FAILED NEIGHBOURS_OUTPUT_INVALID", self.status())
        self.assertFalse((self.priv / "pit_sec_run_complete.json").exists())

    # ---- waiting for S1 -------------------------------------------------------------------------------------------
    def test_waits_while_s1_not_final(self):
        self.set_s1("PARTIAL_NOT_FINAL")
        self.assertEqual(self.run_ps(max_wait=2), 3)
        self.assertIn("WAIT_S1_NOT_FINAL", self.status())
        self.assertEqual(self.calls(), [])

    def test_waits_on_label_hash_mismatch(self):
        self.set_s1("FINAL", good_hash=False)
        self.assertEqual(self.run_ps(max_wait=2), 3)
        self.assertIn("FINAL_LABELS_HASH_MISMATCH", self.status())

    def test_waits_while_s1_process_or_old_pid_alive(self):
        marker = "pit_resume_test_marker_" + self.tmp.name.replace("-", "_")
        dummy = subprocess.Popen(["powershell", "-NoProfile", "-Command", f"Start-Sleep -Seconds 60; # {marker}"])
        try:
            time.sleep(1)
            self.assertEqual(self.run_ps(pattern=marker, max_wait=2), 3)
            self.assertIn("WAIT_S1_PROCESS", self.status())
            self.assertEqual(self.run_ps(wait_pid=dummy.pid, max_wait=2), 3)
            self.assertIn(f"WAIT_OLD_S1_PID {dummy.pid}", self.status())
            self.assertEqual(self.calls(), [])
        finally:
            dummy.kill()

    def test_single_waiter(self):
        self.set_s1("PARTIAL_NOT_FINAL")
        e = dict(os.environ, FAKE_LOG=str(self.fake_log))
        first = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PS1), "-Private", str(self.priv),
                                  "-Models", str(self.models), "-Python", str(self.tmp / "fakepy.cmd"), "-S1WorkDir", str(self.s1),
                                  "-S1ProcessPattern", "no_such_marker", "-PollSeconds", "1", "-MaxWaitSeconds", "20",
                                  "-Device", "cpu"], env=e)
        try:
            for _ in range(40):
                if (self.priv / "pit_sec_waiter.lock").exists():
                    break
                time.sleep(0.5)
            self.assertEqual(self.run_ps(max_wait=2), 2)                  # second copy exits
        finally:
            first.kill()


if __name__ == "__main__":
    unittest.main()
