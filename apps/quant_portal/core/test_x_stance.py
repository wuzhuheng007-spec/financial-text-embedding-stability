"""x-stance.json: owner only, never cached, reads the study store without calling a provider or a model, and with
no store it reports what is missing instead of showing sample rows. The rows used below are made up."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

PASSWORD = "GraniteRiver!23Complex"


@override_settings(PERSONAL_MODE=True, PERSONAL_FEED_OWNER_USERNAME="owner@example.org")
class XStanceJsonTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.db = Path(self.tmp.name) / "x.sqlite3"
        os.environ["QUANT_X_STANCE_DB"] = str(self.db)
        users = get_user_model().objects
        self.owner = users.create_user(username="owner@example.org", email="owner@example.org", password=PASSWORD)
        self.other = users.create_user(username="other@example.org", email="other@example.org", password=PASSWORD)

    def tearDown(self):
        os.environ.pop("QUANT_X_STANCE_DB", None); os.environ.pop("TWITTERAPI_IO_API_KEY", None); self.tmp.cleanup()

    def get(self):
        self.client.force_login(self.owner)
        r = self.client.get(reverse("x_stance_json")); self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Cache-Control"], "private, no-store")
        return r

    def test_owner_only(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("x_stance_json")).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("x_stance_json")).status_code, 302)

    def test_no_store_means_empty_panels_and_a_list_of_missing_inputs(self):
        d = self.get().json()
        self.assertFalse(d["has_data"])
        for k in ("daily", "narratives", "episodes", "returns", "conditional"):
            self.assertEqual(d[k], [])
        self.assertFalse(self.db.exists())                                         # reading does not create a store
        missing = {m["input"] for m in d["missing_inputs"]}
        self.assertTrue({"WORKER_HEALTH", "validation.holdout_start"} <= missing and "PROVIDER_KEY" not in missing)
        self.assertFalse(any(m.startswith(("classifier.", "market.")) for m in missing))           # the model and the price bundle are pinned
        self.assertEqual((d["classifier"]["quality"], d["market"]["input_version"]), ("UNVALIDATED", "phase5_bundle/c5b5ec22"))
        self.assertEqual((d["budget"]["today"]["cap_posts"], d["budget"]["today"]["cap_usd"], d["budget"]["rolling"]["cap_usd"], d["budget"]["today"]["returned_posts"]), (5000, "0.75", "22.5", 0))
        self.assertEqual(d["settings"]["key_env_name"], "TWITTERAPI_IO_API_KEY")
        self.assertEqual((d["preflight"]["state"], d["history_queue"]["state"]), ("NOT_RUN", "NOT_STARTED"))
        self.assertEqual(d["collection"]["state"], "NOT_STARTED")
        self.assertFalse(d["settings"]["acquisition_gate"]["allowed"])
        self.assertEqual([t["id"] for t in d["settings"]["topics"]], ["memory", "technology", "market", "qqq"])
        self.assertFalse(d["settings"]["automatic_paid_fallback"])

    def test_a_configured_key_is_never_echoed(self):
        os.environ["TWITTERAPI_IO_API_KEY"] = "tw-FAKE-not-a-real-key-000"
        body = self.get().content.decode()
        self.assertNotIn("tw-FAKE", body)
        self.assertNotIn("PROVIDER_KEY_MISSING", body)
        self.assertEqual(json.loads(body)["settings"]["acquisition_gate"]["reasons"], ["PREFLIGHT_NOT_PASSED"])   # a key alone starts nothing

    def test_stored_rows_are_served_with_their_mode_and_without_post_id_lists(self):
        from scripts.x_stance_v1 import store
        db = store.connect(self.db)
        payload = {"shares": {"bullish": 0.5, "bearish": 0.25, "neutral": 0.25}, "accounts_total": 40, "posts_total": 55, "unjudged_total": 3, "state": "bullish",
                   "state_reason": None, "lang_scope": "all", "mode": "RETROSPECTIVE_VISIBLE_NOW", "vote_post_ids": ["1", "2"], "availability": "RETROSPECTIVE_VISIBLE_NOW_HYPOTHETICAL"}
        db.execute("INSERT INTO x_daily_sentiment VALUES(?,?,?,?,?,?,?,?,?,?,?)", ("session", "2025-06-02", "a", "b", "qqq", "QQQ", "all", "RETROSPECTIVE_VISIBLE_NOW",
                                                                               json.dumps(payload), "bullish", "2026-11-22T00:00:00Z"))
        db.commit(); db.close()
        d = self.get().json()
        self.assertTrue(d["has_data"])
        row = d["daily"][0]
        self.assertEqual((row["window_label"], row["mode"], row["state"]), ("2025-06-02", "RETROSPECTIVE_VISIBLE_NOW", "bullish"))
        self.assertNotIn("vote_post_ids", row)

    def test_dashboard_carries_the_panel_and_its_script(self):
        self.client.force_login(self.owner)
        html = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn('id="x-stance"', html)
        self.assertRegex(html, r"core/x_stance_v1(\.[0-9a-f]{8,})?\.js")   # the image serves it under a hashed name (manifest storage)
        self.assertIn('data-xtab="authors"', html); self.assertIn('data-xpanel="authors"', html); self.assertIn(reverse("x_stance_watch"), html)
        for tab in ("settings", "daily", "views", "history"):
            self.assertIn(f'data-xtab="{tab}"', html)

    # ---------- keyword editing ----------
    def post(self, changes, user=None, csrf=False):
        from django.test import Client
        c = Client(enforce_csrf_checks=csrf)
        c.force_login(user or self.owner)
        return c.post(reverse("x_stance_vocabulary"), data=json.dumps({"changes": changes}), content_type="application/json")

    def test_keyword_edit_is_owner_only_post_only_and_needs_csrf(self):
        self.assertEqual(self.post([{"action": "add", "topic_id": "qqq", "keyword": "QQQM"}], user=self.other).status_code, 404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse("x_stance_vocabulary")).status_code, 405)
        self.assertEqual(self.post([{"action": "add", "topic_id": "qqq", "keyword": "QQQM"}], csrf=True).status_code, 403)
        self.assertFalse(self.db.exists())                                         # none of the refused requests wrote anything

    def test_keyword_edit_creates_a_pending_version_that_the_page_then_shows(self):
        r = self.post([{"action": "add", "topic_id": "memory", "keyword": "HBM4"}, {"action": "disable", "topic_id": "market", "keyword": "关税"}])
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["result"], "PENDING_VERSION_CREATED")
        self.assertTrue(d["version"].startswith("vocab-"))
        self.assertFalse(d["impact"]["budget_changed"])
        view = self.get().json()
        self.assertEqual(view["vocabulary"]["pending"]["version"], d["version"])
        self.assertEqual(view["vocabulary"]["active"]["version"], "vocab-20261122-a")                # still the old one until the next batch
        self.assertEqual(view["settings"]["vocabulary_version"], "vocab-20261122-a")
        self.assertIn("HBM4", next(t for t in view["vocabulary"]["pending"]["topics"] if t["id"] == "memory")["keywords"])

    def test_keyword_edit_rejects_query_syntax_and_bad_requests(self):
        for changes, reason in (([{"action": "add", "topic_id": "qqq", "keyword": "QQQ) OR (bitcoin"}], "KEYWORD_HAS_QUERY_SYNTAX"),
                                ([{"action": "add", "topic_id": "qqq", "keyword": "$QQQ"}], "KEYWORD_EXISTS"), ([], "BAD_REQUEST"), ("x", "BAD_REQUEST")):
            r = self.post(changes)
            self.assertEqual(r.status_code, 400)
            self.assertEqual(r.json()["reason"], reason)
        self.client.force_login(self.owner)
        self.assertIsNone(self.client.get(reverse("x_stance_json")).json()["vocabulary"]["pending"])

    # ---------- watched authors ----------
    def watch(self, body, user=None, csrf=False):
        from django.test import Client
        c = Client(enforce_csrf_checks=csrf)
        c.force_login(user or self.owner)
        return c.post(reverse("x_stance_watch"), data=json.dumps(body), content_type="application/json")

    def seed_list(self):
        from datetime import datetime, timezone
        from scripts.x_stance_v1 import store, watchlist
        acc = [{"watch_id": f"watch-{i:02d}", "display_name_from_image": f"Author {i}", "handle": f"Synth_User{i}", "source_lists": ["list-a"], "requested_monitoring": True,
                "source_type": "USER_PROVIDED_SCREENSHOT", "stable_author_id": None, "identity_status": "SCREENSHOT_HANDLE_PENDING_PROVIDER_ID", "scheduling_priority": 2, "aliases": [], "handle_candidates": []}
               for i in (1, 2)]
        acc.append({"watch_id": "watch-90", "display_name_from_image": "Ambiguous Person", "handle": None, "source_lists": ["list-b"], "requested_monitoring": True, "source_type": "USER_PROVIDED_SCREENSHOT",
                    "stable_author_id": None, "identity_status": "AMBIGUOUS_HANDLE_BLOCKED", "scheduling_priority": 2, "aliases": [], "handle_candidates": [{"handle": "AmbigCandidat"}], "handle_text_in_image": "AmbigCandidate"})
        db = store.connect(self.db)
        watchlist.import_seed(db, {"schema_version": "x-platform-watchlist-seed-v1", "watchlist_version": "synthetic-list-1", "accounts": acc}, datetime(2026, 11, 23, tzinfo=timezone.utc))
        db.close()

    def test_watch_switch_is_owner_only_post_only_and_needs_csrf(self):
        self.seed_list()
        self.assertEqual(self.watch({"watch_id": "watch-01", "enabled": False}, user=self.other).status_code, 404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse("x_stance_watch")).status_code, 405)
        self.assertEqual(self.watch({"watch_id": "watch-01", "enabled": False}, csrf=True).status_code, 403)
        self.assertTrue(all(a["enabled"] for a in self.get().json()["watchlist"]["authors"]))      # none of the refused requests changed anything

    def test_the_page_lists_the_authors_and_a_switch_changes_only_the_platform_list(self):
        self.seed_list()
        d = self.get().json()
        s = d["watchlist"]["summary"]
        self.assertEqual((s["logical_authors"], s["ready_for_queries"], s["blocked_ambiguous"], s["stable_ids_bound"], s["collected_at_least_once"]), (3, 2, 1, 0, 0))
        blocked = [a for a in d["watchlist"]["authors"] if a["identity_status"] == "AMBIGUOUS_HANDLE_BLOCKED"][0]
        self.assertIsNone(blocked["profile_url"]); self.assertEqual(blocked["handle_text_in_image"], "AmbigCandidate")
        self.assertEqual(d["budget"]["sub_pools"]["watchlist"]["cap_posts"], 600); self.assertEqual(d["budget"]["sub_pools"]["recent"]["cap_posts"], 2400)
        self.assertTrue(d["panels"]["watchlist"]["available"]); self.assertEqual(d["panels"]["watchlist"]["daily"], []); self.assertEqual(d["watchlist"]["reading"], [])
        r = self.watch({"watch_id": "watch-02", "enabled": False})
        self.assertEqual((r.status_code, r.json()["result"], r.json()["enabled"], r["Cache-Control"]), (200, "UPDATED", False, "private, no-store"))
        d = self.get().json()
        self.assertEqual({a["watch_id"]: a["enabled"] for a in d["watchlist"]["authors"]}, {"watch-01": True, "watch-02": False, "watch-90": True})
        self.assertEqual(d["watchlist"]["summary"]["ready_for_queries"], 1)
        from scripts.x_stance_v1 import store
        db = store.connect(self.db, readonly=True)
        self.assertEqual(db.execute("SELECT count(*) FROM x_cost_ledger").fetchone()[0], 0)          # no provider was contacted
        db.close()

    def test_watch_switch_rejects_unknown_authors_and_bad_requests(self):
        self.seed_list()
        self.assertEqual(self.watch({"watch_id": "watch-55", "enabled": False}).json()["reason"], "UNKNOWN_WATCH_ID")
        for body in ({"watch_id": "watch-01"}, {"watch_id": "watch-01", "enabled": "no"}, {"watch_id": 7, "enabled": True}, {"watch_id": "x" * 60, "enabled": True}, []):
            self.assertEqual(self.watch(body).status_code, 400, body)
        from django.test import Client
        c = Client(); c.force_login(self.owner)
        self.assertEqual(c.post(reverse("x_stance_vocabulary"), data="[]", content_type="application/json").status_code, 400)      # the keyword endpoint answered 500 to a JSON list before


@override_settings(PERSONAL_MODE=True, PERSONAL_FEED_OWNER_USERNAME="owner@example.org")
class DayAndNewsJudgementJsonTests(TestCase):
    """The per-day material and the news judgement view: owner only, never cached, empty without a store."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        os.environ["QUANT_X_STANCE_DB"] = str(Path(self.tmp.name) / "x.sqlite3")
        os.environ["QUANT_NEWS_STANCE_DB"] = str(Path(self.tmp.name) / "news_stance.sqlite3")
        users = get_user_model().objects
        self.owner = users.create_user(username="owner@example.org", email="owner@example.org", password=PASSWORD)
        self.other = users.create_user(username="other@example.org", email="other@example.org", password=PASSWORD)

    def tearDown(self):
        os.environ.pop("QUANT_X_STANCE_DB", None); os.environ.pop("QUANT_NEWS_STANCE_DB", None); self.tmp.cleanup()

    def test_owner_only_and_never_cached(self):
        for name in ("x_stance_day_json", "news_stance_json"):
            self.client.force_login(self.other)
            self.assertEqual(self.client.get(reverse(name)).status_code, 404)
            self.client.logout()
            self.assertEqual(self.client.get(reverse(name)).status_code, 302)

    def test_day_request_is_validated_and_no_store_is_a_state(self):
        self.client.force_login(self.owner)
        url = reverse("x_stance_day_json")
        for bad in ("?scope=nope&target=QQQ&date=2026-11-19", "?scope=keyword&target=QQQ&date=19-11-2026", "?scope=keyword&date=2026-11-19"):
            self.assertEqual(self.client.get(url + bad).status_code, 400, bad)
        r = self.client.get(url + "?scope=keyword&target=QQQ&date=2026-11-19")
        self.assertEqual((r.status_code, r["Cache-Control"], r.json()["state"]), (200, "private, no-store", "NO_STORE"))
        self.assertFalse(Path(os.environ["QUANT_X_STANCE_DB"]).exists())                       # reading does not create a store

    def test_news_judgement_view_without_labels_is_empty_and_labelled(self):
        self.client.force_login(self.owner)
        r = self.client.get(reverse("news_stance_json"))
        d = r.json()
        self.assertEqual((r.status_code, r["Cache-Control"]), (200, "private, no-store"))
        self.assertIn(d["state"], ("NOT_STARTED", "NOTHING_JUDGED_YET"))
        self.assertEqual((d["items"], d["note"]), ([], "模型判断，待人工验证"))
        self.assertFalse(Path(os.environ["QUANT_NEWS_STANCE_DB"]).exists())
        page = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn('data-xtab="news"', page); self.assertIn("news-stance.json", page); self.assertIn("x-stance/day.json", page)


@override_settings(PERSONAL_MODE=True, PERSONAL_FEED_OWNER_USERNAME="owner@example.org")
class XStanceBearJsonTests(TestCase):
    """bear.json: only the two-year panel, owner only, never cached, and a newly published sidecar is read at once."""
    @staticmethod
    def sidecar():                                                                   # made-up counts, no prices
        import sys
        from .personal_feed_cache import REPO_ROOT
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        from scripts.x_stance_v1.bear_history import months
        rows = [dict(month=m, hours=6, authors=10, bull=3, bear=2, neutral=4, unknown=1, priceDate=None, close=None) for m in months("2026-11-29")]
        rows[-1]["bear"] = 0
        return dict(asOf="2026-11-29", method="s1-bare-author-month-text-review-v1", months=rows, displayCloses={})

    def setUp(self):
        self.tmp = TemporaryDirectory()
        os.environ["QUANT_X_STANCE_DB"] = str(Path(self.tmp.name) / "x.sqlite3")
        users = get_user_model().objects
        self.owner = users.create_user(username="owner@example.org", email="owner@example.org", password=PASSWORD)
        self.other = users.create_user(username="other@example.org", email="other@example.org", password=PASSWORD)

    def tearDown(self):
        os.environ.pop("QUANT_X_STANCE_DB", None); self.tmp.cleanup()

    def get(self):
        self.client.force_login(self.owner)
        r = self.client.get(reverse("x_stance_bear_json")); self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Cache-Control"], "private, no-store")
        return r.json()

    def test_owner_only(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("x_stance_bear_json")).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("x_stance_bear_json")).status_code, 302)

    def test_missing_sidecar_is_no_panel_and_a_new_one_is_read_on_the_next_request(self):
        self.assertEqual(self.get(), {"bear_history": None, "sidecar_sha256": None, "stage_sha256": None})
        side = Path(self.tmp.name) / "qqq_bear_history.json"
        payload = self.sidecar()
        side.write_text(json.dumps(payload), encoding="utf-8")
        first = self.get()
        self.assertEqual(first["bear_history"]["months"][-1]["bear"], 0)
        self.assertEqual(len(first["sidecar_sha256"]), 64)
        self.assertNotIn("daily", first)                                             # nothing of the full read model
        payload["months"][-1]["bear"] = 2                                            # a new release of the sidecar (10 votes, 10 authors)
        tmp = side.with_suffix(".tmp"); tmp.write_text(json.dumps(payload), encoding="utf-8"); os.replace(tmp, side)
        second = self.get()
        self.assertEqual(second["bear_history"]["months"][-1]["bear"], 2)
        self.assertNotEqual(second["sidecar_sha256"], first["sidecar_sha256"])
        side.write_text("{damaged", encoding="utf-8")
        self.assertIsNone(self.get()["bear_history"])
        os.replace(tmp, side) if tmp.exists() else side.write_text(json.dumps(payload), encoding="utf-8")
        page = self.client.get(reverse("dashboard")).content.decode()             # inline for the owner, the same version
        self.assertIn('id="x-bear-data"', page)
        self.assertIn(second["sidecar_sha256"], page)
        self.client.force_login(self.other)
        self.assertNotIn('id="x-bear-data"', self.client.get(reverse("dashboard")).content.decode())

    def test_staged_weeks_join_the_monthly_table_until_the_final_table_has_weeks(self):
        from scripts.x_stance_v1.bear_history import STAGE_METHOD, weeks
        def _stage():                                                                # made-up staged weeks
            rows = [dict(week=w, hours=6, authors=9, bull=4, bear=2, neutral=3, unknown=0, planned_days=1, planned_hours=6, incomplete_hours=0,
                         posts=20, posts_to_classify=20, posts_classified=15, classification_failed=1, filtered_posts=0, status="PARTIAL",
                         reason=None, priceDate=None, close=None) for w in weeks("2026-11-29")]
            return dict(asOf="2026-11-29", method=STAGE_METHOD, weeks=rows,
                        stage=dict(kind="STAGE", status="PARTIAL_NOT_FINAL", version="stage-x", snapshotAt="2026-12-01T00:00:00Z",
                                   chunksImported=7, chunksTotal=9, labelsSha256="0" * 64, identity="1" * 64, filter="noise-filter-v1"))
        def _with_weeks():                                                           # a final table with its own weeks
            d = self.sidecar(); d["method"] = "s1-bare-author-month-final-v1"
            d["weeks"] = [dict(week=w, hours=6, authors=9, bull=4, bear=2, neutral=3, unknown=0, priceDate=None, close=None) for w in weeks("2026-11-29")]
            return d
        side, stage = Path(self.tmp.name) / "qqq_bear_history.json", Path(self.tmp.name) / "qqq_bear_history_stage.json"
        main = self.sidecar(); main["asOf"] = "2026-11-29"
        side.write_text(json.dumps(main), encoding="utf-8")
        stage.write_text(json.dumps(_stage()), encoding="utf-8")
        got = self.get()
        self.assertEqual(got["bear_history"]["weeksSource"], "STAGE")
        self.assertEqual(len(got["bear_history"]["weeks"]), 104)
        self.assertEqual(got["bear_history"]["weeksStage"]["chunksImported"], 7)
        self.assertEqual(len(got["stage_sha256"]), 64)
        self.assertEqual([r["month"] for r in got["bear_history"]["months"]], [r["month"] for r in main["months"]])   # months untouched
        final = _with_weeks(); final["asOf"] = "2026-11-29"
        side.write_text(json.dumps(final), encoding="utf-8")
        got = self.get()
        self.assertEqual(got["bear_history"]["weeksSource"], "FINAL")                # the final weeks win once they pass
        self.assertIsNone(got["stage_sha256"])
        self.assertTrue(all("status" not in r for r in got["bear_history"]["weeks"]))
        stage.write_text("{damaged", encoding="utf-8")
        side.write_text(json.dumps(main), encoding="utf-8")
        got = self.get()                                                             # a damaged staged file: months only
        self.assertNotIn("weeks", got["bear_history"]); self.assertIsNone(got["stage_sha256"])
