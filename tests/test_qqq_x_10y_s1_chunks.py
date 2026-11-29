import json

import pytest

from scripts.qqq_x_10y import s1_chunks as K

ID = "ident-abc"


def _line(o):
    return json.dumps(o, sort_keys=True, ensure_ascii=False) + "\n"


def _work(tmp_path, n=6):
    wd = tmp_path / "wd"; wd.mkdir()
    ws = [{"provider": "p", "post_id": f"{i}", "topic_id": "qqq", "target_id": "QQQ", "text_hash": f"h{i}", "cache_key": f"k{i}",
           "kind": "original", "parent_available": None, "prompt": "x", "item": {"item_id": f"p:{i}", "target": "QQQ", "title": "",
                                                                              "text": f"post {i}   line"}} for i in range(n)]
    wf = wd / "s1_work.jsonl"
    wf.write_text("".join(_line(o).replace(" ", "\\u2028") for o in ws), encoding="utf-8", newline="\n")
    K.man_path(wf).write_text(json.dumps({"sha256": K.sha_file(wf), "items": n, "inference_identity": ID, "identity": {"x": 1},
                                          "created_at_utc": "t0"}), encoding="utf-8")
    (wd / "s1_labels_reused.jsonl").write_text(_line({"post_id": "r1", "label_class": "bullish", "quality_status": "OK", "source": "PRODUCTION_REUSE"}),
                                               encoding="utf-8")
    return wd, ws


def _results(chunk, rows, *, manifest=True, work_sha=None, ident=ID):
    res = K.results_of(chunk)
    res.write_text("".join(_line(r) for r in rows), encoding="utf-8", newline="\n")
    if manifest:
        K.man_path(res).write_text(json.dumps({"sha256": K.sha_file(res), "items": len(rows), "inference_identity": ident,
                                               "work_sha256": work_sha or json.loads(K.man_path(chunk).read_text())["sha256"], "stopped": None}), encoding="utf-8")


def _ans(w, stance="BULLISH", attempts=1, **kw):
    return {**{k: w[k] for k in K.KEYS}, "raw_output": json.dumps({"stance": stance}), "attempts": attempts, **kw}


def VAL(raw, w):
    return json.loads(raw)["stance"].lower(), "OK"


def test_two_chunk_drill_interrupt_resume_reimport_and_atomic_final(tmp_path):
    wd, ws = _work(tmp_path)
    fr = K.freeze(wd, "t1")
    assert K.freeze(wd, "t2") == fr                                    # freezing again is a no-op
    idx = K.split(wd, 3)
    assert [c["items"] for c in idx] == [3, 3] and all(c["parent_sha256"] == fr["parent_sha256"] for c in idx)
    c1, c2 = wd / "chunks" / "chunk_0001.jsonl", wd / "chunks" / "chunk_0002.jsonl"
    assert {o["post_id"] for o in K.jl(c1)} | {o["post_id"] for o in K.jl(c2)} == {o["post_id"] for o in ws}
    assert "\\u2028" in c1.read_text(encoding="utf-8")                  # bytes copied, the escape kept
    # chunk 1 done (one item retried), chunk 2 not run -> partial progress only
    _results(c1, [_ans(ws[0]), _ans(ws[1], "BEARISH", attempts=2), _ans(ws[2], "NEUTRAL")])
    assert K.import_chunk(wd, c1, VAL)["import"] == "IMPORTED"
    assert K.verify(wd, c2)["status"] == "NOT_RUN"
    p = K.merge(wd, "t3")
    assert p["status"] == "PARTIAL_NOT_FINAL" and p["chunks_missing"] == ["chunk_0002.jsonl"] and not (wd / "s1_labels.jsonl").exists()
    # chunk 2 interrupted after one answer: set aside, counted as calls, then resumed from the start of the chunk
    _results(c2, [_ans(ws[3])], manifest=False)
    assert K.verify(wd, c2)["status"] == "INTERRUPTED"
    assert K.set_aside_interrupted(c2, "t4") is not None and not K.results_of(c2).exists()
    _results(c2, [_ans(ws[3]), _ans(ws[4]), _ans(ws[5], "BEARISH")])
    assert K.import_chunk(wd, c2, VAL)["import"] == "IMPORTED"
    assert K.import_chunk(wd, c1, VAL)["import"] == "ALREADY_IMPORTED_IDENTICAL"   # re-import is idempotent
    f = K.merge(wd, "t5")
    assert f["status"] == "FINAL" and f["unique_posts_labelled"] == 7 and f["unique_posts_from_model"] == 6 and f["unique_posts_reused"] == 1
    assert (f["model_calls_in_imported_results"], f["model_calls_in_interrupted_results"]) == (7, 1)
    lab = {r["post_id"]: r["label_class"] for r in K.jl(wd / "s1_labels.jsonl")}
    assert lab == {"0": "bullish", "1": "bearish", "2": "neutral", "3": "bullish", "4": "bullish", "5": "bearish", "r1": "bullish"}
    assert K.merge(wd, "t6")["status"] == "FINAL_ALREADY_IDENTICAL"


def test_refusals_parent_hash_fields_identity_conflicts(tmp_path):
    wd, ws = _work(tmp_path)
    K.freeze(wd, "t1"); K.split(wd, 3)
    c1 = wd / "chunks" / "chunk_0001.jsonl"
    # a result naming another text version
    _results(c1, [_ans(ws[0]), {**_ans(ws[1]), "text_hash": "other"}, _ans(ws[2])])
    with pytest.raises(K.ChunkError) as e:
        K.verify(wd, c1)
    assert e.value.code == "RESULT_LINES_REFUSED" and e.value.detail["mismatch"][0]["fields"] == ["text_hash"]
    # two different answers for one post
    _results(c1, [_ans(ws[0]), _ans(ws[0], "BEARISH"), _ans(ws[1]), _ans(ws[2])])
    with pytest.raises(K.ChunkError) as e:
        K.verify(wd, c1)
    assert e.value.detail["mismatch"][0]["why"] == "CONFLICTING_RESULTS_FOR_ONE_POST"
    # results made for another work file, or by another identity
    _results(c1, [_ans(w) for w in ws[:3]], work_sha="f" * 64)
    with pytest.raises(K.ChunkError, match="RESULTS_DO_NOT_MATCH_THE_CHUNK"):
        K.verify(wd, c1)
    _results(c1, [_ans(w) for w in ws[:3]], ident="other-identity")
    with pytest.raises(K.ChunkError, match="RESULTS_DO_NOT_MATCH_THE_CHUNK"):
        K.verify(wd, c1)
    # imported once, then a results file with other content for the same chunk stops with the differing posts
    _results(c1, [_ans(w) for w in ws[:3]])
    K.import_chunk(wd, c1, VAL)
    _results(c1, [_ans(ws[0], "BEARISH"), _ans(ws[1]), _ans(ws[2])])
    with pytest.raises(K.ChunkError) as e:
        K.import_chunk(wd, c1, VAL)
    assert e.value.code == "IMPORT_CONFLICTS_WITH_EARLIER_IMPORT" and e.value.detail["differences"][0]["post_id"] == "0"
    # a chunk whose manifest names another parent
    m = json.loads(K.man_path(c1).read_text()); m["parent_sha256"] = "0" * 64; K.man_path(c1).write_text(json.dumps(m))
    with pytest.raises(K.ChunkError, match="CHUNK_PARENT_HASH_MISMATCH"):
        K.verify(wd, c1)


def test_incomplete_results_are_not_imported_and_a_changed_final_is_refused(tmp_path):
    wd, ws = _work(tmp_path, n=4)
    K.freeze(wd, "t1"); K.split(wd, 2)
    c1, c2 = (wd / "chunks" / f"chunk_000{k}.jsonl" for k in (1, 2))
    _results(c1, [_ans(ws[0])])                                         # worker stopped after one of two
    r = K.import_chunk(wd, c1, VAL)
    assert r["status"] == "INCOMPLETE" and r["missing"] == 1 and not (wd / "imported" / "chunk_0001.labels.jsonl").exists()
    _results(c1, [_ans(w) for w in ws[:2]]); _results(c2, [_ans(w) for w in ws[2:]])
    K.import_chunk(wd, c1, VAL); K.import_chunk(wd, c2, VAL)
    assert K.merge(wd, "t2")["status"] == "FINAL"
    (wd / "s1_labels.jsonl").write_text('{"post_id": "0", "label_class": "bearish"}\n', encoding="utf-8")
    with pytest.raises(K.ChunkError, match="FINAL_LABELS_EXIST_WITH_OTHER_CONTENT"):
        K.merge(wd, "t3")
    with pytest.raises(K.ChunkError, match="ANOTHER_PARENT_IS_ALREADY_FROZEN"):
        (wd / "s1_work.jsonl").write_text(_line(ws[0]), encoding="utf-8")
        K.man_path(wd / "s1_work.jsonl").write_text(json.dumps({"sha256": K.sha_file(wd / "s1_work.jsonl"), "items": 1, "inference_identity": ID}))
        K.freeze(wd, "t4")
