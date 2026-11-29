"""The page's queue summary is reused while the store file is unchanged and rebuilt after any committed write; the
fields that move with the clock are recomputed on every read. Synthetic store, no real data."""
import os
import sqlite3
import time

from scripts.x_stance_v1 import portal_read, stance


def _store(tmp_path):
    p = tmp_path / "x.sqlite3"
    db = sqlite3.connect(p)
    db.executescript("CREATE TABLE x_posts(post_id TEXT, first_seen_at_utc TEXT);"
                     "CREATE TABLE x_stance_labels(post_id TEXT, inference_identity TEXT, identity_status TEXT, label_written_at_utc TEXT);")
    db.commit(); db.close()
    return p


def _fake(calls):
    def q(db, cfg, *, now=None, versions=None, days=14):
        calls.append(1)
        return {"recent": {"pairs": len(calls), "pending": 1, "oldest_pending_received_at_utc": "2026-11-29T00:00:00Z",
                           "newest_pending_received_at_utc": "2026-11-29T06:00:00Z", "oldest_pending_age_hours": 0.0,
                           "newest_pending_age_hours": 0.0, "by_sample_day": {}},
                "history": {"pairs": 0, "pending": 0, "oldest_pending_received_at_utc": None, "newest_pending_received_at_utc": None,
                            "oldest_pending_age_hours": None, "newest_pending_age_hours": None, "by_sample_day": {}},
                "rates_last_7_days": {"posts_received": 0, "model_inferences_completed": 0, "posts_received_per_day": 0.0,
                                      "model_inferences_per_day": 0.0, "note": "n"},
                "inference_identity": "i", "as_of_utc": "2026-11-29T06:00:00Z", "history_yields_to_recent": True}
    return q


def test_reused_until_the_store_is_written_and_clock_fields_stay_live(tmp_path, monkeypatch):
    p, calls = _store(tmp_path), []
    monkeypatch.setattr(stance, "queue_status", _fake(calls))
    monkeypatch.setattr(stance, "identity_hash", lambda cfg: "i")
    monkeypatch.setattr(portal_read.cfgmod, "config_hash", lambda cfg: "c")
    portal_read._QUEUE_CACHE.clear()
    ro = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
    first = portal_read._queue_status_cached(ro, {}, ["v1"])
    second = portal_read._queue_status_cached(ro, {}, ["v1"])
    assert len(calls) == 1 and second["recent"]["pairs"] == first["recent"]["pairs"] == 1
    assert second["recent"]["oldest_pending_age_hours"] > 0            # recomputed against the clock, not the cached 0.0
    assert second["as_of_utc"] != "2026-11-29T06:00:00Z"
    second["recent"]["pairs"] = 99                                      # a caller changing its copy does not touch the cache
    assert portal_read._queue_status_cached(ro, {}, ["v1"])["recent"]["pairs"] == 1 and len(calls) == 1
    portal_read._queue_status_cached(ro, {}, ["v2"])                    # another sample version: its own summary
    assert len(calls) == 2
    time.sleep(0.01)
    w = sqlite3.connect(p); w.execute("INSERT INTO x_posts VALUES ('1', '2026-11-29T07:00:00Z')"); w.commit(); w.close()
    os.utime(p, ns=(time.time_ns(), time.time_ns() + 10**6))            # coarse file clocks: make the change visible
    after = portal_read._queue_status_cached(ro, {}, ["v2"])
    assert len(calls) == 3 and after["rates_last_7_days"]["posts_received"] in (0, 1)
    open(str(p) + "-journal", "w").close()                              # a write in flight: never cached, never reused
    portal_read._queue_status_cached(ro, {}, ["v2"]); portal_read._queue_status_cached(ro, {}, ["v2"])
    assert len(calls) == 5
    ro.close()
