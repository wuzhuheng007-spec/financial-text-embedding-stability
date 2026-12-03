"""Private sidecar SQLite cache, bound to exactly one portal owner ID.

The public Django market tables and the owner's account database are not used
as provider caches. Provider text and quote values never enter public receipts.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def published_utc(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def safe_source_url(value: object) -> str | None:
    if not isinstance(value, str) or any(ord(c) < 32 for c in value):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme == "https" and parts.hostname and not parts.username and not parts.password:
            return value
    except ValueError:
        pass
    return None


class PersonalFeedStore:
    def __init__(self, path: Path, owner_id: int):
        if owner_id <= 0:
            raise ValueError("A real portal owner ID is required")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        try:
            self._initialize(owner_id)
        except Exception:
            self.db.close()
            raise

    def _initialize(self, owner_id: int) -> None:
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA busy_timeout=10000")
        # Switching a new file to WAL needs an exclusive lock, and SQLite
        # returns "locked" at once instead of using the busy handler when
        # another first opener holds the file. Retry only that, for up to the
        # same 10 s; any other error, or the deadline, propagates.
        deadline = time.monotonic() + 10
        while True:
            try:
                self.db.execute("PRAGMA journal_mode=WAL")
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        timeline_config = Path(__file__).resolve().parents[2] / "configs/quant_portal_personal_timeline_v14_20261116.json"
        retention = json.loads(timeline_config.read_text(encoding="utf-8")) if timeline_config.is_file() else {}
        self.raw_response_recent_hours = int(retention.get("raw_response_recent_hours", 48))
        self.raw_response_extra_count = int(retention.get("raw_response_extra_count", 100))
        self._next_raw_retention_monotonic = 0.0
        self.raw_retention_last_error: str | None = None
        if not 1 <= self.raw_response_recent_hours <= 168 or not 0 <= self.raw_response_extra_count <= 1000:
            raise ValueError("Invalid personal raw-response retention limits")
        # The web workers, the feed process and one-off commands can all open
        # a brand-new cache at the same moment on a cloud first start. Run the
        # whole check-then-migrate sequence under one write lock: later openers
        # wait (busy_timeout), then see the finished schema. Real errors roll
        # back and propagate unchanged.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self._migrate(owner_id)
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")
        self.owner_id = owner_id

    def _migrate(self, owner_id: int) -> None:
        schema = """
          CREATE TABLE IF NOT EXISTS owner_binding (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), owner_id INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS provider_state (
            provider TEXT PRIMARY KEY, state TEXT NOT NULL, heartbeat_at TEXT NOT NULL,
            last_success_at TEXT, last_received_at TEXT, last_source_at TEXT,
            last_error_class TEXT, requests_total INTEGER NOT NULL DEFAULT 0,
            business_calls_today INTEGER NOT NULL DEFAULT 0, business_day_utc TEXT);
          CREATE TABLE IF NOT EXISTS provider_state_events (
            id INTEGER PRIMARY KEY, provider TEXT NOT NULL, state TEXT NOT NULL, at_utc TEXT NOT NULL);
          CREATE INDEX IF NOT EXISTS provider_state_events_time ON provider_state_events(provider,at_utc);
          CREATE TABLE IF NOT EXISTS provider_incidents (
            id INTEGER PRIMARY KEY, provider TEXT NOT NULL, at_utc TEXT NOT NULL, kind TEXT NOT NULL,
            phase TEXT NOT NULL, recorded_state TEXT, error_class TEXT, reason_code TEXT NOT NULL,
            detail_json TEXT NOT NULL);
          CREATE INDEX IF NOT EXISTS provider_incidents_time ON provider_incidents(provider,at_utc);
          CREATE TABLE IF NOT EXISTS quotes (
            id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL, provider TEXT NOT NULL,
            symbol TEXT NOT NULL, provider_code TEXT NOT NULL, display_name TEXT,
            price_text TEXT NOT NULL, currency TEXT, provider_time TEXT NOT NULL,
            received_at TEXT NOT NULL, market_state TEXT NOT NULL,
            delay_status TEXT NOT NULL, content_sha256 TEXT NOT NULL,
            UNIQUE(owner_id,provider,symbol,provider_time,content_sha256));
          CREATE INDEX IF NOT EXISTS quotes_latest ON quotes(owner_id,symbol,received_at DESC,id DESC);
          CREATE INDEX IF NOT EXISTS quotes_source_latest ON quotes(owner_id,symbol,provider_time DESC,received_at DESC,id DESC);
          CREATE TABLE IF NOT EXISTS session_quotes (
            id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL, symbol TEXT NOT NULL,
            provider_code TEXT NOT NULL, session TEXT NOT NULL, price_text TEXT NOT NULL,
            currency TEXT, source_at TEXT, received_at TEXT NOT NULL,
            provider_field_path TEXT NOT NULL, source_time_field_path TEXT,
            trade_date TEXT, date_basis TEXT NOT NULL,
            parent_date_hint TEXT, parent_source_at_hint TEXT, delay_status TEXT NOT NULL,
            source_channel TEXT NOT NULL, raw_sha256 TEXT NOT NULL);
          CREATE INDEX IF NOT EXISTS session_quotes_latest ON session_quotes
            (owner_id,symbol,session,source_at DESC,received_at DESC,id DESC);
          CREATE INDEX IF NOT EXISTS session_quotes_last_written ON session_quotes
            (owner_id,symbol,session,source_channel,id DESC);
          CREATE INDEX IF NOT EXISTS session_quotes_source_range ON session_quotes
            (owner_id,symbol,source_at);
          CREATE TABLE IF NOT EXISTS session_capabilities (
            owner_id INTEGER NOT NULL, symbol TEXT NOT NULL, session TEXT NOT NULL,
            state TEXT NOT NULL, checked_at TEXT NOT NULL, source_channel TEXT NOT NULL,
            PRIMARY KEY(owner_id,symbol,session));
          CREATE TABLE IF NOT EXISTS session_raw_responses (
            sha256 TEXT PRIMARY KEY, received_at TEXT NOT NULL,
            source_channel TEXT NOT NULL, raw_json TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS symbol_state (
            symbol TEXT PRIMARY KEY, owner_id INTEGER NOT NULL, state TEXT NOT NULL,
            reason TEXT, updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS news_items (
            item_key TEXT PRIMARY KEY, owner_id INTEGER NOT NULL,
            source_key_kind TEXT NOT NULL, first_received_at TEXT NOT NULL,
            latest_received_at TEXT NOT NULL, latest_version INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS news_versions (
            id INTEGER PRIMARY KEY, item_key TEXT NOT NULL REFERENCES news_items(item_key),
            owner_id INTEGER NOT NULL, version INTEGER NOT NULL, provider_id TEXT,
            title TEXT, content TEXT NOT NULL, source_url TEXT,
            published_raw TEXT, published_at_utc TEXT, received_at TEXT NOT NULL,
            content_sha256 TEXT NOT NULL, raw_item_json TEXT NOT NULL,
            UNIQUE(item_key,content_sha256));
          CREATE INDEX IF NOT EXISTS news_latest ON news_versions(owner_id,received_at DESC,id DESC);
          CREATE TABLE IF NOT EXISTS news_screening (
            content_sha256 TEXT PRIMARY KEY, owner_id INTEGER NOT NULL,
            status TEXT NOT NULL, scope TEXT NOT NULL, reason_key TEXT NOT NULL,
            evidence_phrase TEXT, evidence_location TEXT, rule_version TEXT NOT NULL,
            first_received_at TEXT NOT NULL, last_received_at TEXT NOT NULL,
            legacy INTEGER NOT NULL DEFAULT 0, seen_count INTEGER NOT NULL DEFAULT 0);
          CREATE INDEX IF NOT EXISTS news_screening_owner_status ON news_screening(owner_id,status);
          CREATE TABLE IF NOT EXISTS news_screening_pending (
            content_sha256 TEXT PRIMARY KEY, owner_id INTEGER NOT NULL,
            title TEXT, content TEXT NOT NULL, source_url TEXT, published_at_utc TEXT,
            received_at TEXT NOT NULL, expires_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS news_screening_metrics (
            owner_id INTEGER PRIMARY KEY, raw_received_rows INTEGER NOT NULL DEFAULT 0,
            relevant_new_versions INTEGER NOT NULL DEFAULT 0,
            pending_rows INTEGER NOT NULL DEFAULT 0, excluded_rows INTEGER NOT NULL DEFAULT 0,
            last_received_at TEXT);
          CREATE TABLE IF NOT EXISTS quote_selection (
            symbol TEXT PRIMARY KEY, owner_id INTEGER NOT NULL, desired INTEGER NOT NULL,
            position INTEGER NOT NULL, updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS selection_meta (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS news_interest (
            interest_key TEXT PRIMARY KEY, owner_id INTEGER NOT NULL,
            enabled INTEGER NOT NULL, updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS event_preferences (
            owner_id INTEGER PRIMARY KEY, entities_json TEXT NOT NULL,
            categories_json TEXT NOT NULL, updated_at TEXT NOT NULL);
        """
        # One statement at a time: executescript() would COMMIT the
        # surrounding transaction first.
        for statement in schema.split(";"):
            if statement.strip():
                self.db.execute(statement)
        row = self.db.execute("SELECT owner_id FROM owner_binding WHERE singleton=1").fetchone()
        if row is None:
            self.db.execute("INSERT INTO owner_binding(singleton,owner_id) VALUES(1,?)", (owner_id,))
        elif row["owner_id"] != owner_id:
            raise ValueError("Personal feed cache is bound to a different owner; refuse access")
        additions = {
            "last_push_at": "TEXT", "last_quote_saved_at": "TEXT",
            "duplicate_quote_packets": "INTEGER NOT NULL DEFAULT 0",
            "business_attempts_today": "INTEGER NOT NULL DEFAULT 0",
            "business_success_total": "INTEGER NOT NULL DEFAULT 0",
            "business_failure_total": "INTEGER NOT NULL DEFAULT 0",
            "handshake_attempts_total": "INTEGER NOT NULL DEFAULT 0",
            "handshake_success_total": "INTEGER NOT NULL DEFAULT 0",
            "worker_alive": "INTEGER NOT NULL DEFAULT 0",
            "coverage_gap": "TEXT",
            "last_page_fingerprints": "TEXT",
        }
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(provider_state)")}
        for name, definition in additions.items():
            if name not in columns:
                self.db.execute(f"ALTER TABLE provider_state ADD COLUMN {name} {definition}")
        session_columns = {row[1] for row in self.db.execute("PRAGMA table_info(session_quotes)")}
        if "parent_source_at_hint" not in session_columns:
            self.db.execute("ALTER TABLE session_quotes ADD COLUMN parent_source_at_hint TEXT")
        if "source_time_field_path" not in session_columns:
            self.db.execute("ALTER TABLE session_quotes ADD COLUMN source_time_field_path TEXT")
        # Legacy counter is only a lower bound: older failures were not counted.
        self.db.execute("""UPDATE provider_state SET business_attempts_today=business_calls_today
          WHERE business_day_utc=? AND business_attempts_today<business_calls_today""", (utc_now()[:10],))

    def close(self) -> None:
        self.db.close()

    def state(self, provider: str, state: str, *, success: bool = False,
              source_at: str | None = None, received_at: str | None = None,
              error_class: str | None = None, request_increment: int = 0,
              business_increment: int = 0) -> None:
        now = utc_now()
        day = now[:10]
        prior = self.db.execute("SELECT business_day_utc,state FROM provider_state WHERE provider=?", (provider,)).fetchone()
        self.db.execute("""
          INSERT INTO provider_state(provider,state,heartbeat_at,last_success_at,
            last_received_at,last_source_at,last_error_class,requests_total,
            business_calls_today,business_day_utc)
          VALUES(?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(provider) DO UPDATE SET
            state=excluded.state, heartbeat_at=excluded.heartbeat_at,
            last_success_at=COALESCE(excluded.last_success_at,provider_state.last_success_at),
            last_received_at=COALESCE(excluded.last_received_at,provider_state.last_received_at),
            last_source_at=CASE WHEN excluded.last_source_at IS NULL THEN provider_state.last_source_at
              WHEN provider_state.last_source_at IS NULL OR excluded.last_source_at>provider_state.last_source_at
              THEN excluded.last_source_at ELSE provider_state.last_source_at END,
            last_error_class=excluded.last_error_class,
            requests_total=provider_state.requests_total+excluded.requests_total,
            business_calls_today=CASE WHEN provider_state.business_day_utc=excluded.business_day_utc
              THEN provider_state.business_calls_today+excluded.business_calls_today
              ELSE excluded.business_calls_today END,
            business_day_utc=excluded.business_day_utc
        """, (provider,state,now,now if success else None,received_at,source_at,
              error_class,request_increment,business_increment,day))
        if prior is None or prior["state"] != state:
            self.db.execute("INSERT INTO provider_state_events(provider,state,at_utc) VALUES(?,?,?)",
                            (provider,state,now))
            self.db.execute("DELETE FROM provider_state_events WHERE at_utc<?",
                            ((datetime.now(timezone.utc)-timedelta(days=7)).isoformat().replace("+00:00","Z"),))
        if prior and prior[0] != day:
            self.db.execute("UPDATE provider_state SET business_attempts_today=0 WHERE provider=?", (provider,))

    def daily_business_calls(self, provider: str) -> int:
        row = self.db.execute("SELECT business_calls_today,business_day_utc FROM provider_state WHERE provider=?",
                              (provider,)).fetchone()
        return row["business_calls_today"] if row and row["business_day_utc"] == utc_now()[:10] else 0

    def daily_business_attempts(self, provider: str) -> int:
        row = self.db.execute("SELECT business_attempts_today,business_day_utc FROM provider_state WHERE provider=?",
                              (provider,)).fetchone()
        return row["business_attempts_today"] if row and row["business_day_utc"] == utc_now()[:10] else 0

    INCIDENT_ROWS_KEPT = 500

    def record_incident(self, record: dict) -> None:
        """Store one sanitized incident / recovery record (see incidents.py). Only the newest INCIDENT_ROWS_KEPT
        rows per provider are kept, so a failure loop cannot grow the table without bound."""
        provider = str(record["provider"])
        self.db.execute("""INSERT INTO provider_incidents(provider,at_utc,kind,phase,recorded_state,error_class,reason_code,detail_json)
          VALUES(?,?,?,?,?,?,?,?)""", (provider, record["at_utc"], record["kind"], record["phase"], record.get("recorded_state"),
                                     record.get("error_class"), record["reason_code"], json.dumps(record, ensure_ascii=True, sort_keys=True)))
        self.db.execute("""DELETE FROM provider_incidents WHERE provider=? AND id NOT IN (
          SELECT id FROM provider_incidents WHERE provider=? ORDER BY id DESC LIMIT ?)""", (provider, provider, self.INCIDENT_ROWS_KEPT))

    def incidents(self, provider: str, limit: int = 50) -> list[dict]:
        return [json.loads(r[0]) for r in self.db.execute(
            "SELECT detail_json FROM provider_incidents WHERE provider=? ORDER BY id DESC LIMIT ?", (provider, int(limit)))]

    def provider_metric(self, provider: str, **changes: object) -> None:
        allowed = {"last_push_at", "last_quote_saved_at", "duplicate_quote_packets",
                   "business_attempts_today", "business_success_total", "business_failure_total",
                   "handshake_attempts_total", "handshake_success_total", "worker_alive", "coverage_gap",
                   "last_page_fingerprints"}
        if not changes or set(changes) - allowed:
            raise ValueError("Unknown provider metric")
        row = self.db.execute("SELECT state FROM provider_state WHERE provider=?", (provider,)).fetchone()
        if row is None:
            self.state(provider, "CONNECTING")
        increments = {"duplicate_quote_packets", "business_attempts_today", "business_success_total",
                      "business_failure_total", "handshake_attempts_total", "handshake_success_total"}
        assignments = [f"{key}={key}+?" if key in increments else f"{key}=?" for key in changes]
        self.db.execute(f"UPDATE provider_state SET {', '.join(assignments)} WHERE provider=?",
                        (*changes.values(), provider))

    def ensure_selection(self, symbols: list[str]) -> None:
        self.db.execute("INSERT OR IGNORE INTO selection_meta(singleton,generation) VALUES(1,0)")
        if self.db.execute("SELECT COUNT(*) FROM quote_selection WHERE owner_id=?", (self.owner_id,)).fetchone()[0] == 0:
            for position, symbol in enumerate(symbols):
                self.db.execute("INSERT INTO quote_selection VALUES(?,?,?,?,?)",
                                (symbol,self.owner_id,1,position,utc_now()))
        for key in ("SNDK", "SKHYNIX", "SPACEX"):
            self.db.execute("INSERT OR IGNORE INTO news_interest VALUES(?,?,1,?)",
                            (key,self.owner_id,utc_now()))

    def selection(self) -> tuple[int, list[str]]:
        row = self.db.execute("SELECT generation FROM selection_meta WHERE singleton=1").fetchone()
        generation = row[0] if row else 0
        rows = self.db.execute("SELECT symbol FROM quote_selection WHERE owner_id=? AND desired=1 ORDER BY position,symbol",
                               (self.owner_id,)).fetchall()
        return generation, [r[0] for r in rows]

    def change_selection(self, symbol: str, action: str, verified_symbols: set[str],
                         budget: int, replace_symbol: str | None = None) -> str:
        if action not in {"subscribe", "unsubscribe"}:
            return "INVALID_ACTION"
        if action == "subscribe" and symbol not in verified_symbols:
            return "UNVERIFIED_CODE"
        self.db.execute("BEGIN IMMEDIATE")
        try:
            _, desired = self.selection()
            if action == "unsubscribe":
                if symbol not in desired:
                    result = "ALREADY_STOPPED"
                else:
                    self.db.execute("UPDATE quote_selection SET desired=0,updated_at=? WHERE symbol=? AND owner_id=?",
                                    (utc_now(),symbol,self.owner_id))
                    result = "PENDING_STOP"
            elif symbol in desired:
                result = "ALREADY_SELECTED"
            elif len(desired) >= budget and (not replace_symbol or replace_symbol not in desired or replace_symbol == symbol):
                result = "BUDGET_FULL"
            else:
                if replace_symbol:
                    self.db.execute("UPDATE quote_selection SET desired=0,updated_at=? WHERE symbol=? AND owner_id=?",
                                    (utc_now(),replace_symbol,self.owner_id))
                position = self.db.execute("SELECT COALESCE(MAX(position),-1)+1 FROM quote_selection").fetchone()[0]
                self.db.execute("""INSERT INTO quote_selection(symbol,owner_id,desired,position,updated_at)
                  VALUES(?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET desired=1,position=excluded.position,
                  updated_at=excluded.updated_at""", (symbol,self.owner_id,1,position,utc_now()))
                result = "PENDING_SUBSCRIBE"
            if result in {"PENDING_STOP", "PENDING_SUBSCRIBE"}:
                self.db.execute("UPDATE selection_meta SET generation=generation+1 WHERE singleton=1")
            self.db.execute("COMMIT")
            return result
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    def set_news_interest(self, key: str, enabled: bool) -> None:
        if key not in {"SNDK", "SKHYNIX", "SPACEX"}:
            raise ValueError("Unknown news interest")
        self.db.execute("""INSERT INTO news_interest VALUES(?,?,?,?) ON CONFLICT(interest_key)
          DO UPDATE SET enabled=excluded.enabled,updated_at=excluded.updated_at""",
          (key,self.owner_id,int(enabled),utc_now()))

    def set_event_preferences(self, entities: list[str], categories: list[str]) -> None:
        from .event_rules import ENTITY_RULES, CATEGORY_RULES
        if len(entities) != len(set(entities)) or len(categories) != len(set(categories)):
            raise ValueError("Duplicate event preference")
        if not set(entities) <= set(ENTITY_RULES) or not set(categories) <= set(CATEGORY_RULES):
            raise ValueError("Unknown event preference")
        self.db.execute("""INSERT INTO event_preferences(owner_id,entities_json,categories_json,updated_at)
          VALUES(?,?,?,?) ON CONFLICT(owner_id) DO UPDATE SET
          entities_json=excluded.entities_json,categories_json=excluded.categories_json,
          updated_at=excluded.updated_at""",
          (self.owner_id,json.dumps(entities),json.dumps(categories),utc_now()))

    def symbol_state(self, owner_id: int, symbol: str, state: str, reason: str | None = None) -> None:
        if owner_id != self.owner_id:
            raise ValueError("Owner ID mismatch")
        self.db.execute("""INSERT INTO symbol_state(symbol,owner_id,state,reason,updated_at)
          VALUES(?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET owner_id=excluded.owner_id,
          state=excluded.state,reason=excluded.reason,updated_at=excluded.updated_at""",
          (symbol,owner_id,state,reason,utc_now()))

    def put_quote(self, owner_id: int, quote: dict, *, symbol: str, display_name: str,
                  market_state: str, limit: int) -> bool:
        if owner_id != self.owner_id:
            raise ValueError("Owner ID mismatch")
        price = quote.get("payload", {}).get("price")
        if isinstance(price, bool) or not isinstance(price, (int,float,str)) or str(price).strip() == "":
            return False
        # The personal card displays last price. Other push fields can change
        # while provider_time and last price stay fixed during a closed market;
        # those repeated packets must not fill the bounded quote history.
        digest = hashlib.sha256(str(price).encode("utf-8")).hexdigest()
        before = self.db.total_changes
        self.db.execute("""INSERT OR IGNORE INTO quotes
          (owner_id,provider,symbol,provider_code,display_name,price_text,currency,
           provider_time,received_at,market_state,delay_status,content_sha256)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
          (owner_id,"MOOMOO_WEBAPI_WS",symbol,quote["instrument_id"],display_name,
           str(price),None,quote["provider_time"],quote["received_at"],market_state,
           quote.get("delay_status") or "UNKNOWN",digest))
        inserted = self.db.total_changes > before
        # An unchanged push cannot increase this symbol's history. Running the
        # ordered pruning query for every duplicate held the shared SQLite
        # writer slot while Jin10 tried to record its own heartbeat.
        if inserted:
            self.db.execute("""DELETE FROM quotes WHERE id IN (
              SELECT id FROM quotes WHERE owner_id=? AND symbol=? ORDER BY provider_time DESC,received_at DESC,id DESC
              LIMIT -1 OFFSET ?)""", (owner_id,symbol,limit))
        return inserted

    def put_session_quotes(self, owner_id: int, rows: list[dict], *,
                           states: dict[str, dict[str, str]], checked_at: str,
                           raw_json: str | None = None, raw_sha256: str | None = None,
                           source_channel: str) -> dict[str, int]:
        """Append changed session values; never overwrite prior quote evidence."""
        from .session_quotes import SESSIONS
        if owner_id != self.owner_id:
            raise ValueError("Owner ID mismatch")
        inserted = duplicate = 0
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if raw_json is not None and raw_sha256 is not None:
                if hashlib.sha256(raw_json.encode("utf-8")).hexdigest() != raw_sha256:
                    raise ValueError("Raw response hash mismatch")
                self.db.execute("""INSERT OR IGNORE INTO session_raw_responses
                  (sha256,received_at,source_channel,raw_json) VALUES(?,?,?,?)""",
                  (raw_sha256,checked_at,source_channel,raw_json))
            for symbol, by_session in states.items():
                for session, state in by_session.items():
                    if session not in SESSIONS or state not in {"HAS_SOURCE_TIME", "SNAPSHOT_TIME_UNKNOWN",
                       "NO_OBSERVED_VALUE", "NO_OBSERVED_VALUE_OR_TIME", "DATE_CONFLICT", "NOT_YET_VERIFIED"}:
                        raise ValueError("Invalid session state")
                    self.db.execute("""INSERT INTO session_capabilities
                      (owner_id,symbol,session,state,checked_at,source_channel) VALUES(?,?,?,?,?,?)
                      ON CONFLICT(owner_id,symbol,session) DO UPDATE SET
                      state=excluded.state,checked_at=excluded.checked_at,
                      source_channel=excluded.source_channel""",
                      (owner_id,symbol,session,state,checked_at,source_channel))
            for row in rows:
                if row["session"] not in SESSIONS:
                    raise ValueError("Invalid session")
                latest = self.db.execute("""SELECT price_text,source_at,parent_date_hint,
                  source_time_field_path,date_basis,raw_sha256 FROM session_quotes
                  WHERE owner_id=? AND symbol=? AND session=? AND source_channel=?
                  ORDER BY id DESC LIMIT 1""",
                  (owner_id,row["symbol"],row["session"],source_channel)).fetchone()
                if (latest and latest["price_text"] == row["price_text"] and
                    latest["source_at"] == row["source_at"] and
                    latest["parent_date_hint"] == row["parent_date_hint"] and
                    latest["source_time_field_path"] == row.get("source_time_field_path") and
                    latest["date_basis"] == row["date_basis"] and
                    self.db.execute("SELECT 1 FROM session_raw_responses WHERE sha256=?",
                                    (latest["raw_sha256"],)).fetchone()):
                    duplicate += 1
                    continue
                self.db.execute("""INSERT INTO session_quotes
                  (owner_id,symbol,provider_code,session,price_text,currency,source_at,
                   received_at,provider_field_path,source_time_field_path,trade_date,date_basis,parent_date_hint,
                   parent_source_at_hint,delay_status,source_channel,raw_sha256)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (owner_id,row["symbol"],row["provider_code"],row["session"],row["price_text"],
                   row["currency"],row["source_at"],row["received_at"],
                   row["provider_field_path"],row.get("source_time_field_path"),
                   row["trade_date"],row["date_basis"],
                   row["parent_date_hint"],row.get("parent_source_at_hint"),row["delay_status"],source_channel,row["raw_sha256"]))
                inserted += 1
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        if time.monotonic() >= self._next_raw_retention_monotonic:
            # Retention is housekeeping. The quote above is already committed, so a
            # housekeeping failure must not surface as a provider disconnect (it did:
            # the old window query spilled its sort to a small tmpfs, raised "database
            # or disk is full" after every reconnect, and the collector looped). The
            # failure is recorded and logged with its class and SQLite message only,
            # and retried on the normal five-minute cadence.
            self._next_raw_retention_monotonic = time.monotonic() + 300
            try:
                self._prune_raw_responses()
                self.raw_retention_last_error = None
            except sqlite3.Error as exc:
                if self.db.in_transaction:
                    self.db.rollback()
                # class name and the engine's result code only: exception text is never written to a log
                from .incidents import safe_message
                self.raw_retention_last_error = f"{type(exc).__name__}: {safe_message(exc)}"
                print(f"personal_feed raw retention failed, will retry: {self.raw_retention_last_error}",
                      file=sys.stderr, flush=True)
        return {"inserted": inserted, "duplicate": duplicate}

    def _stale_raw_hashes(self) -> list[str]:
        """Hashes the v1.4 retention rule allows deleting, newest first.

        Same rule as before: a raw response is kept while a session quote
        received inside the recent window refers to it, or while it backs the
        latest quote of any (owner, symbol, session) cell; of the rest the
        newest `raw_response_extra_count` are kept too. What changed is the
        cost. The old statement ranked every session quote with a window
        function, so SQLite sorted the whole, never-pruned table and spilled to
        its temporary directory. Here the per-cell latest row is a LIMIT 1
        pair of indexed lookups per cell, "referred to recently" is an index probe per raw row,
        and the final ordering only ever holds LIMIT + OFFSET rows.
        """
        cutoff = (datetime.now(timezone.utc)-timedelta(hours=self.raw_response_recent_hours)
                  ).isoformat().replace("+00:00", "Z")
        self._ensure_raw_reference_index()
        keep: set[str] = set()
        cells = self.db.execute("SELECT DISTINCT owner_id,symbol,session FROM session_quotes").fetchall()
        for cell in cells:
            # Latest row of the cell under the unchanged ordering
            #   (source_at IS NOT NULL) DESC, source_at DESC, parent_source_at_hint DESC, received_at DESC, id DESC
            # taken in two indexed steps, so no step sorts more than the rows sharing one source time
            # (or, for a cell that never had a source time, its untimed rows).
            cell = tuple(cell)
            top = self.db.execute("""SELECT source_at FROM session_quotes
              WHERE owner_id=? AND symbol=? AND session=? AND source_at IS NOT NULL
              ORDER BY source_at DESC LIMIT 1""", cell).fetchone()
            row = self.db.execute(f"""SELECT raw_sha256 FROM session_quotes
              WHERE owner_id=? AND symbol=? AND session=? AND source_at {"=?" if top else "IS NULL"}
              ORDER BY parent_source_at_hint DESC,received_at DESC,id DESC LIMIT 1""",
              cell + ((top[0],) if top else ())).fetchone()
            if row:
                keep.add(row[0])
        latest = sorted(keep)
        placeholders = ",".join("?" for _ in latest) or "NULL"
        rows = self.db.execute(f"""SELECT r.sha256 FROM session_raw_responses r
          WHERE NOT EXISTS (SELECT 1 FROM session_quotes q INDEXED BY session_quotes_raw_ref
                            WHERE q.raw_sha256=r.sha256 AND q.received_at>=?)
            AND r.sha256 NOT IN ({placeholders})
          ORDER BY r.received_at DESC,r.sha256 DESC LIMIT 10000 OFFSET ?""",
            (cutoff, *latest, self.raw_response_extra_count)).fetchall()
        return [row[0] for row in rows]

    def _ensure_raw_reference_index(self) -> None:
        """Create the (raw_sha256, received_at) index the retention probe uses.

        Built here, by the only pruner (the collector), not in the shared
        migration every web worker runs. Building it sorts the table once, so
        that one statement keeps its sort in memory instead of the small tmpfs.
        """
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='session_quotes_raw_ref'").fetchone():
            return
        previous = self.db.execute("PRAGMA temp_store").fetchone()[0]
        self.db.execute("PRAGMA temp_store=MEMORY")
        try:
            self.db.execute("CREATE INDEX IF NOT EXISTS session_quotes_raw_ref ON session_quotes(raw_sha256,received_at)")
        finally:
            self.db.execute(f"PRAGMA temp_store={int(previous)}")

    def _prune_raw_responses(self) -> None:
        """Select stale hashes without a writer lock; delete in short batches.

        The WS collector is the only session-quote writer while the separate
        REST snapshot endpoint is disabled. This preserves the v1.4 retention
        rule but avoids holding SQLite's writer slot for the full window scan.
        """
        hashes = self._stale_raw_hashes()
        for offset in range(0, len(hashes), 400):
            batch = hashes[offset:offset + 400]
            placeholders = ",".join("?" for _ in batch)
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self.db.execute(f"DELETE FROM session_raw_responses WHERE sha256 IN ({placeholders})", batch)
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise

    def put_news(self, owner_id: int, item: dict, *, received_at: str,
                 max_items: int, max_versions: int) -> str:
        if owner_id != self.owner_id:
            raise ValueError("Owner ID mismatch")
        title = str(item.get("title") or "")
        content = str(item.get("content") or "")
        published_raw = str(item.get("time") or "")
        url = safe_source_url(item.get("url"))
        provider_id = str(item.get("id")) if item.get("id") not in (None, "") else None
        if provider_id:
            key_kind, source_key = "PROVIDER_ID_CANDIDATE", provider_id
        elif url:
            key_kind, source_key = "SOURCE_URL_CANDIDATE", url
        else:
            key_kind, source_key = "TIME_TEXT_FALLBACK", published_raw + "\n" + (title or content[:120])
        item_key = hashlib.sha256((key_kind + "\n" + source_key).encode("utf-8")).hexdigest()
        digest = hashlib.sha256((title + "\n" + content).encode("utf-8")).hexdigest()
        current = self.db.execute("SELECT latest_version FROM news_items WHERE item_key=?", (item_key,)).fetchone()
        if current is None:
            self.db.execute("""INSERT INTO news_items
              (item_key,owner_id,source_key_kind,first_received_at,latest_received_at,latest_version)
              VALUES(?,?,?,?,?,1)""", (item_key,owner_id,key_kind,received_at,received_at))
            version = 1
        else:
            existing = self.db.execute("SELECT 1 FROM news_versions WHERE item_key=? AND content_sha256=?",
                                       (item_key,digest)).fetchone()
            if existing:
                self.db.execute("UPDATE news_items SET latest_received_at=? WHERE item_key=?",
                                (received_at,item_key))
                return "DUPLICATE"
            version = current["latest_version"]+1
            self.db.execute("UPDATE news_items SET latest_received_at=?,latest_version=? WHERE item_key=?",
                            (received_at,version,item_key))
        self.db.execute("""INSERT INTO news_versions
          (item_key,owner_id,version,provider_id,title,content,source_url,published_raw,
           published_at_utc,received_at,content_sha256,raw_item_json)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
          (item_key,owner_id,version,provider_id,title,content,url,published_raw,
           published_utc(published_raw),received_at,digest,json.dumps(item,ensure_ascii=False)))
        self.db.execute("""DELETE FROM news_versions WHERE id IN (
          SELECT id FROM news_versions WHERE item_key=? ORDER BY version DESC LIMIT -1 OFFSET ?)""",
          (item_key,max_versions))
        self.db.execute("""DELETE FROM news_items WHERE item_key IN (
          SELECT item_key FROM news_items WHERE owner_id=? ORDER BY latest_received_at DESC
          LIMIT -1 OFFSET ?)""", (owner_id,max_items))
        self.db.execute("DELETE FROM news_versions WHERE item_key NOT IN (SELECT item_key FROM news_items)")
        return "NEW" if version == 1 else "REVISION"

    def record_news_screening(self, owner_id: int, item: dict, decision: dict, *,
                              received_at: str, legacy: bool = False,
                              insertion_result: str | None = None,
                              pending_limit: int = 50, pending_hours: int = 24) -> None:
        """Keep only a hash/reason for excluded items; bound uncertain text locally."""
        if owner_id != self.owner_id or decision.get("status") not in {"INCLUDE", "PENDING_REVIEW", "EXCLUDE"}:
            raise ValueError("Invalid owner or screening decision")
        title, content = str(item.get("title") or ""), str(item.get("content") or "")
        content_hash = hashlib.sha256((title + "\n" + content).encode("utf-8")).hexdigest()
        self.db.execute("""INSERT INTO news_screening
          (content_sha256,owner_id,status,scope,reason_key,evidence_phrase,evidence_location,
           rule_version,first_received_at,last_received_at,legacy,seen_count)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(content_sha256) DO UPDATE SET
          status=excluded.status,scope=excluded.scope,reason_key=excluded.reason_key,
          evidence_phrase=excluded.evidence_phrase,evidence_location=excluded.evidence_location,
          rule_version=excluded.rule_version,last_received_at=excluded.last_received_at,
          seen_count=news_screening.seen_count+excluded.seen_count""",
          (content_hash,owner_id,decision["status"],decision["scope"],decision["reason_key"],
           decision.get("evidence_phrase"),decision.get("evidence_location"),decision["rule_version"],
           received_at,received_at,int(legacy),0 if legacy else 1))
        if not legacy:
            self.db.execute("""INSERT INTO news_screening_metrics
              (owner_id,raw_received_rows,relevant_new_versions,pending_rows,excluded_rows,last_received_at)
              VALUES(?,?,?,?,?,?) ON CONFLICT(owner_id) DO UPDATE SET
              raw_received_rows=raw_received_rows+excluded.raw_received_rows,
              relevant_new_versions=relevant_new_versions+excluded.relevant_new_versions,
              pending_rows=pending_rows+excluded.pending_rows,
              excluded_rows=excluded_rows+excluded.excluded_rows,
              last_received_at=excluded.last_received_at""",
              (owner_id,1,int(insertion_result in {"NEW", "REVISION"}),
               int(decision["status"] == "PENDING_REVIEW"),int(decision["status"] == "EXCLUDE"),received_at))
        if decision["status"] == "PENDING_REVIEW" and not legacy:
            if not 1 <= pending_limit <= 200 or not 1 <= pending_hours <= 168:
                raise ValueError("Invalid pending screening retention")
            expiry = (datetime.now(timezone.utc)+timedelta(hours=pending_hours)).isoformat().replace("+00:00","Z")
            self.db.execute("""INSERT INTO news_screening_pending
              (content_sha256,owner_id,title,content,source_url,published_at_utc,received_at,expires_at)
              VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(content_sha256) DO UPDATE SET
              received_at=excluded.received_at,expires_at=excluded.expires_at""",
              (content_hash,owner_id,title,content,safe_source_url(item.get("url")),
               published_utc(item.get("time")),received_at,expiry))
            self.db.execute("DELETE FROM news_screening_pending WHERE owner_id=? AND expires_at<?",
                            (owner_id,utc_now()))
            self.db.execute("""DELETE FROM news_screening_pending WHERE content_sha256 IN
              (SELECT content_sha256 FROM news_screening_pending WHERE owner_id=?
               ORDER BY received_at DESC,content_sha256 DESC LIMIT -1 OFFSET ?)""",
              (owner_id,pending_limit))


# Latest row per (symbol, session): non-null source_at first, then julianday(source_at), parent hint, received_at, id.
# Sorting every row of a key by julianday() cannot use an index and took over 10 s once the table held millions of
# rows. source_at is written as UTC ISO text ending in Z (session_quotes._utc_millis), whose first 19 characters
# (to the second) sort as time does; only the fraction may not ("...:05Z" sorts after "...:05.5Z"). So the latest row
# shares its second with the textually largest source_at, and it is enough to apply the full ordering to the rows
# from that second on (an index range). A key with no source_at at all falls back to every row of the key.
_LATEST_ORDER = """ORDER BY (q2.source_at IS NOT NULL) DESC,julianday(q2.source_at) DESC,
              q2.parent_source_at_hint DESC,q2.received_at DESC,q2.id DESC LIMIT 1"""
_SAME_KEY = "q2.owner_id=? AND q2.symbol=keys.symbol AND q2.session=keys.session"
LATEST_SESSION_QUOTES_SQL = f"""SELECT q.symbol,q.provider_code,q.session,q.price_text,q.currency,
          q.source_at,q.received_at,q.provider_field_path,q.source_time_field_path,
          q.trade_date,q.date_basis,
          q.parent_date_hint,q.parent_source_at_hint,q.delay_status,q.source_channel
          FROM (SELECT k.symbol,k.session,
                  (SELECT q3.source_at FROM session_quotes q3 WHERE q3.owner_id=? AND q3.symbol=k.symbol
                     AND q3.session=k.session AND q3.source_at IS NOT NULL ORDER BY q3.source_at DESC LIMIT 1) AS top_source
                FROM (SELECT symbol,session FROM session_quotes WHERE owner_id=? GROUP BY symbol,session) k) keys
          JOIN session_quotes q ON q.id=COALESCE(
            (SELECT q2.id FROM session_quotes q2 WHERE {_SAME_KEY} AND q2.source_at>=substr(keys.top_source,1,19) {_LATEST_ORDER}),
            (SELECT q2.id FROM session_quotes q2 WHERE {_SAME_KEY} {_LATEST_ORDER}))
          ORDER BY q.symbol,q.session"""


def read_personal_cache(path: Path, owner_id: int, *, news_limit: int = 40,
                        included_only: bool = False) -> dict:
    """Return owner-only values to an already authenticated loopback view."""
    if not path.is_file():
        return {"quotes": [], "news": [], "news_total": 0, "states": [], "symbols": [], "cache_state": "NOT_STARTED"}
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        binding = db.execute("SELECT owner_id FROM owner_binding WHERE singleton=1").fetchone()
        if binding is None or binding["owner_id"] != owner_id:
            return {"quotes": [], "news": [], "news_total": 0, "states": [], "symbols": [], "cache_state": "OWNER_MISMATCH"}
        quotes = db.execute("""SELECT q.symbol,q.provider_code,q.display_name,q.price_text,
          q.currency,q.provider_time,q.received_at,q.market_state,q.delay_status
          FROM (SELECT symbol FROM quotes WHERE owner_id=? GROUP BY symbol) symbols
          JOIN quotes q ON q.id=(SELECT q2.id FROM quotes q2 WHERE q2.owner_id=?
            AND q2.symbol=symbols.symbol ORDER BY julianday(q2.provider_time) DESC,q2.received_at DESC,q2.id DESC LIMIT 1)
          ORDER BY q.symbol""", (owner_id,owner_id)).fetchall()
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        include_join = "JOIN news_screening s ON s.content_sha256=v.content_sha256 AND s.status='INCLUDE'" if included_only and "news_screening" in tables else ""
        news = db.execute(f"""SELECT v.provider_id,v.title,v.content,v.source_url,
          v.published_raw,v.published_at_utc,v.received_at,v.version,
          v.content_sha256,i.source_key_kind,i.item_key FROM news_versions v JOIN news_items i ON i.item_key=v.item_key
          {include_join}
          WHERE v.owner_id=? AND v.version=i.latest_version
          ORDER BY v.received_at DESC,v.id DESC LIMIT ?""", (owner_id,news_limit)).fetchall()
        states = db.execute("SELECT * FROM provider_state ORDER BY provider").fetchall()
        symbols = db.execute("SELECT symbol,state,reason,updated_at FROM symbol_state WHERE owner_id=?",
                             (owner_id,)).fetchall()
        screening = {row["content_sha256"]: dict(row) for row in db.execute(
            "SELECT * FROM news_screening WHERE owner_id=?", (owner_id,)).fetchall()
            } if "news_screening" in tables else {}
        screening_metrics = dict(db.execute(
            "SELECT * FROM news_screening_metrics WHERE owner_id=?", (owner_id,)).fetchone() or {}) if "news_screening_metrics" in tables else {}
        decision_counts = {row["status"]: row["n"] for row in db.execute(
            "SELECT status,COUNT(*) AS n FROM news_screening WHERE owner_id=? GROUP BY status",
            (owner_id,)).fetchall()} if "news_screening" in tables else {}
        selection = db.execute("SELECT symbol,desired,updated_at FROM quote_selection WHERE owner_id=? ORDER BY position,symbol",
                               (owner_id,)).fetchall() if "quote_selection" in tables else []
        interests = db.execute("SELECT interest_key,enabled FROM news_interest WHERE owner_id=? ORDER BY interest_key",
                               (owner_id,)).fetchall() if "news_interest" in tables else []
        event_prefs = db.execute("SELECT entities_json,categories_json,updated_at FROM event_preferences WHERE owner_id=?",
                                 (owner_id,)).fetchone() if "event_preferences" in tables else None
        news_total = db.execute("SELECT COUNT(*) FROM news_items WHERE owner_id=?",(owner_id,)).fetchone()[0]
        session_quotes = db.execute(LATEST_SESSION_QUOTES_SQL, (owner_id,)*4).fetchall() if "session_quotes" in tables else []
        session_capabilities = db.execute("""SELECT symbol,session,state,checked_at,source_channel
          FROM session_capabilities WHERE owner_id=? ORDER BY symbol,session""",
          (owner_id,)).fetchall() if "session_capabilities" in tables else []
        from .quote_select_v16 import choose_latest
        legacy_quotes = [dict(row) for row in quotes]
        all_sessions = [dict(row) for row in session_quotes]
        by_legacy = {row["symbol"]: row for row in legacy_quotes}
        all_symbols = set(by_legacy) | {row["symbol"] for row in all_sessions}
        latest_quotes = {symbol: choose_latest(symbol, all_sessions, by_legacy.get(symbol))
                         for symbol in sorted(all_symbols)}
        return {"quotes": legacy_quotes,
                "latest_quotes": latest_quotes,
                "session_quotes": all_sessions,
                "session_capabilities": [dict(row) for row in session_capabilities],
                "news": [dict(row) | {"screening": screening.get(row["content_sha256"])} for row in news],
                "news_total": news_total,
                "news_screening_counts": decision_counts,
                "news_screening_metrics": screening_metrics,
                "states": [dict(row) for row in states],
                "symbols": [dict(row) for row in symbols],
                "selection": [dict(row) for row in selection],
                "news_interests": [dict(row) for row in interests],
                "event_preferences": {"entities":json.loads(event_prefs["entities_json"]),
                                      "categories":json.loads(event_prefs["categories_json"]),
                                      "updated_at":event_prefs["updated_at"],"explicit":True} if event_prefs else None,
                "cache_state": "READY"}
