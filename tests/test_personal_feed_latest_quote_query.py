"""The latest-row-per-session query must pick exactly what the original full sort picked, and use the index range."""
import random
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.quant_personal_feed.store import LATEST_SESSION_QUOTES_SQL, PersonalFeedStore

ORIGINAL = """SELECT q.symbol,q.session,q.id FROM (SELECT symbol,session FROM session_quotes WHERE owner_id=? GROUP BY symbol,session) keys
  JOIN session_quotes q ON q.id=(SELECT q2.id FROM session_quotes q2
    WHERE q2.owner_id=? AND q2.symbol=keys.symbol AND q2.session=keys.session
    ORDER BY (q2.source_at IS NOT NULL) DESC,julianday(q2.source_at) DESC,
      q2.parent_source_at_hint DESC,q2.received_at DESC,q2.id DESC LIMIT 1)
  ORDER BY q.symbol,q.session"""


def _iso(dt):                               # as session_quotes._utc_millis writes it: no fraction when it is zero
    return dt.isoformat().replace("+00:00", "Z")


def _fill(db, rng, owner):
    base = datetime(2026, 12, 3, 20, 0, 0, tzinfo=timezone.utc)
    for sym in ("NVDA", "QQQ", "MU"):
        for sess in ("REGULAR", "PRE", "POST", "OVERNIGHT"):
            only_null = sym == "MU" and sess == "OVERNIGHT"
            for _ in range(rng.randint(1, 60)):
                sec = rng.choice((0, 0, 0, 1, 2, 59))                       # crowd a few seconds, so fractions collide
                ms = rng.choice((0, 0, 1, 500, 999))
                src = None if only_null or rng.random() < 0.1 else _iso(base + timedelta(seconds=sec, milliseconds=ms))
                db.execute("""INSERT INTO session_quotes(owner_id,symbol,provider_code,session,price_text,source_at,received_at,
                  provider_field_path,date_basis,parent_source_at_hint,delay_status,source_channel,raw_sha256)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (owner, sym, "US." + sym, sess, "1", src, _iso(base + timedelta(seconds=rng.randint(0, 3))), "p", "SOURCE",
                   rng.choice((None, "a", "b")), "REALTIME", "WS_QUOTE", "x"))


def test_matches_the_original_full_sort_on_random_histories():
    with tempfile.TemporaryDirectory() as d:
        store = PersonalFeedStore(Path(d) / "feed.sqlite3", 1)
        try:
            db = store.db
            for seed in range(40):
                db.execute("DELETE FROM session_quotes")
                rng = random.Random(seed)
                _fill(db, rng, 1)
                _fill(db, rng, 2)                                            # another owner's rows must not leak in
                want = [tuple(r) for r in db.execute(ORIGINAL, (1, 1))]
                got = [(r[0], r[2], None) for r in db.execute(LATEST_SESSION_QUOTES_SQL, (1,) * 4)]
                ids = [tuple(r) for r in db.execute(
                    LATEST_SESSION_QUOTES_SQL.replace("SELECT q.symbol,q.provider_code,", "SELECT q.symbol,q.session,q.id,q.provider_code,", 1),
                    (1,) * 4)]
                assert [r[:3] for r in ids] == want, seed
                assert len(got) == 12
        finally:
            store.close()


def test_uses_the_ordered_index_range_instead_of_sorting_every_row():
    with tempfile.TemporaryDirectory() as d:
        store = PersonalFeedStore(Path(d) / "feed.sqlite3", 1)
        try:
            plan = " | ".join(r[3] for r in store.db.execute("EXPLAIN QUERY PLAN " + LATEST_SESSION_QUOTES_SQL, (1,) * 4))
            assert "session_quotes_latest (owner_id=? AND symbol=? AND session=? AND source_at>?)" in plan
        finally:
            store.close()


def test_a_large_history_is_read_quickly():
    import time
    with tempfile.TemporaryDirectory() as d:
        store = PersonalFeedStore(Path(d) / "feed.sqlite3", 1)
        try:
            db = store.db
            base = datetime(2026, 1, 1, tzinfo=timezone.utc)
            rows = [(1, s, "US." + s, se, "1", _iso(base + timedelta(seconds=i, milliseconds=i % 1000)), _iso(base), "p", "SOURCE",
                     None, "REALTIME", "WS_QUOTE", "x")
                    for s in ("NVDA", "QQQ") for se in ("REGULAR", "OVERNIGHT") for i in range(60000)]
            db.executemany("""INSERT INTO session_quotes(owner_id,symbol,provider_code,session,price_text,source_at,received_at,
              provider_field_path,date_basis,parent_source_at_hint,delay_status,source_channel,raw_sha256)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
            t = time.time(); new = db.execute(LATEST_SESSION_QUOTES_SQL, (1,) * 4).fetchall(); fast = time.time() - t
            t = time.time(); old = db.execute(ORIGINAL, (1, 1)).fetchall(); slow = time.time() - t
            assert [r["source_at"] for r in new] == [db.execute("SELECT source_at FROM session_quotes WHERE id=?", (r[2],)).fetchone()[0] for r in old]
            assert fast < slow / 3, (fast, slow)
        finally:
            store.close()


READ_LATEST_ORIGINAL = """SELECT symbol,provider_code,session,price_text,currency,
      source_at,received_at,provider_field_path,source_time_field_path,trade_date,date_basis,
      parent_date_hint,parent_source_at_hint,
      delay_status,source_channel FROM session_quotes WHERE owner_id=? AND symbol=?
      ORDER BY julianday(source_at) DESC,id DESC LIMIT 20"""


def test_read_latest_picks_the_same_20_rows_as_the_full_sort():
    import scripts.quant_personal_feed.quote_select_v16 as QS
    seen = []
    real = QS.choose_latest
    with tempfile.TemporaryDirectory() as d:
        store = PersonalFeedStore(Path(d) / "feed.sqlite3", 1)
        try:
            db = store.db
            QS.choose_latest = lambda symbol, rows, legacy: seen.append(rows) or real(symbol, rows, legacy)
            for seed in range(60):
                db.execute("DELETE FROM session_quotes")
                rng = random.Random(1000 + seed)
                _fill(db, rng, 1)
                if seed % 3 == 0:                                   # a symbol with few rows: the fallback
                    db.execute("DELETE FROM session_quotes WHERE symbol='MU' AND id NOT IN (SELECT id FROM session_quotes WHERE symbol='MU' LIMIT 7)")
                for sym in ("NVDA", "QQQ", "MU"):
                    db.row_factory = sqlite3.Row
                    want = [dict(r) for r in db.execute(READ_LATEST_ORIGINAL, (1, sym))]
                    seen.clear(); QS.read_latest(db, 1, sym)
                    assert seen[0] == want, (seed, sym)
        finally:
            QS.choose_latest = real
            store.close()


def test_lite_timeline_has_the_same_points_and_news_without_coverage():
    from scripts.quant_personal_feed.timeline import read_timeline
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "feed.sqlite3"
        store = PersonalFeedStore(path, 1)
        try:
            now = datetime.now(timezone.utc).replace(microsecond=0)
            for i in range(300):
                t = _iso(now - timedelta(seconds=20 * i, milliseconds=(i * 37) % 1000))
                store.db.execute("""INSERT INTO session_quotes(owner_id,symbol,provider_code,session,price_text,source_at,received_at,
                  provider_field_path,date_basis,delay_status,source_channel,raw_sha256) VALUES(1,'QQQ','US.QQQ',?,?,?,?,'p','SOURCE','REALTIME','WS_QUOTE','x')""",
                  ("REGULAR" if i % 2 else "OVERNIGHT", str(600 + i % 7), t, t))
            store.db.commit()
        finally:
            store.close()
        full = read_timeline(path, 1, symbol="QQQ", range_key="2h", now=now)
        lite = read_timeline(path, 1, symbol="QQQ", range_key="2h", now=now, lite=True)
        assert full["coverage"] and full["latest_quote"] and full["points"]
        assert lite["coverage"] == [] and "latest_quote" not in lite
        for k in ("points", "point_metrics", "news", "news_metrics", "connection_transitions", "scan_truncated"):
            assert lite[k] == full[k], k
