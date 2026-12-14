"""End-to-end scheduled observer tests using in-memory conditional object writes."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from src.ingestion.monitor_export import read_snapshot
from src.ingestion.monitor_observer import StatusObject, run_check
from src.ingestion.monitor_reader import STATUS_URL, fetch_status, status_text
from test_monitor_history import NOW, attempt, check, ci


class Object:
    def __init__(self):
        self.data, self.generation = None, 0

    def read(self):
        return deepcopy(self.data), self.generation

    def replace(self, payload, generation):
        if generation != self.generation:
            raise RuntimeError("generation conflict")
        self.data = json.loads(payload)
        self.generation += 1


class ObserverTests(TestCase):
    def setUp(self):
        self.private = Object()
        self.public = Object()

    def observe(self, now=NOW, **kwargs):
        return run_check(self.private, self.public, lambda previous: check(now, **kwargs),
                         lambda: now, publish=True)

    def test_i_j_k_miss_recovery_loss_expiry_and_retries(self):
        scheduled = [attempt(str(day), f"2026-12-{day:02}") for day in (9, 10, 11)]
        first = self.observe(cloud=scheduled, github=[attempt(event="workflow_dispatch")])
        self.assertEqual(first["health"], "stale")
        self.assertEqual(first["ranges"]["7"]["scheduled"]["missed"], 1)
        with self.assertRaises(ValueError):
            self.observe()
        self.assertEqual(self.public.generation, 1)
        later = "2026-12-13T23:46:00Z"
        second = self.observe(later, cloud=None)
        window = second["ranges"]["7"]["scheduled"]
        self.assertEqual((window["passed"], window["known"], window["elapsed"]), (3, 4, 5))
        self.assertEqual(len(second["history"]["attempts"]), 4)
        cached = read_snapshot(json.dumps(second), second["expires_at"])
        self.assertEqual(cached["health"], "unknown")
        self.assertIn("snapshot_expired", cached["reasons"])
        self.assertEqual(cached["observed_at"], second["observed_at"])

    def test_desktop_uses_public_counts_and_expires_while_open(self):
        snapshot = self.observe()
        payload = json.dumps(snapshot)
        live = status_text(payload, NOW)
        self.assertTrue(live.startswith("Operational"))
        self.assertIn("Scheduled success 1/1 · Observed 1/1", live)
        self.assertIn("Published 1/1", live)
        self.assertIn("No new articles", live)
        self.assertIn("median 720.0s", live)
        self.assertTrue(status_text(payload, NOW, failed=True).startswith("Unknown"))
        self.assertTrue(status_text(payload, snapshot["expires_at"]).startswith("Unknown · Expired"))
        self.assertTrue(status_text(None, NOW).startswith("Unknown"))

    @patch("src.ingestion.monitor_reader.urlopen")
    def test_desktop_identifies_itself_without_sending_observer_credentials(self, open_url):
        open_url.return_value.__enter__.return_value.read.return_value = b"{}"
        self.assertEqual(fetch_status(), b"{}")
        request = open_url.call_args.args[0]
        self.assertEqual(request.full_url, STATUS_URL)
        self.assertEqual(request.get_header("User-agent"), "NewsStatusDesktop/1")
        self.assertFalse(request.has_header("Authorization"))
        open_url.side_effect = OSError("unreachable")
        self.assertIsNone(fetch_status())

    def test_dry_run_and_identical_inputs(self):
        dry = run_check(self.private, self.public, lambda _: check(), lambda: NOW)
        self.assertEqual((self.private.generation, self.public.generation), (0, 0))
        self.assertEqual(self.observe(), dry)
        self.assertEqual(self.public.data, dry)
        self.assertNotIn("sample", json.dumps(dry["history"]))
        self.assertEqual(dry["health"], "operational")

    def test_l_invalid_export_preserves_previous_expiry(self):
        prior = self.observe()
        with patch("src.ingestion.monitor_observer.build_snapshot", return_value=dict(prior, private="secret")):
            with self.assertRaises(ValueError):
                self.observe("2026-12-12T23:47:00Z")
        self.assertEqual(self.public.data, prior)
        self.assertEqual(self.public.generation, 1)

    def test_concurrent_history_write_and_failed_publication(self):
        def overlapping(previous):
            self.observe("2026-12-12T23:47:00Z")
            return check()
        with self.assertRaisesRegex(RuntimeError, "conflict"):
            run_check(self.private, self.public, overlapping, lambda: NOW, publish=True)
        current = deepcopy(self.public.data)
        with patch.object(self.public, "replace", side_effect=RuntimeError("offline")):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                self.observe("2026-12-12T23:48:00Z")
        self.assertEqual(self.public.data, current)
        self.assertEqual(self.private.generation, 2)
        retried = self.observe("2026-12-12T23:49:00Z")
        self.assertEqual(len(retried["history"]["attempts"]), 1)

    @patch("src.ingestion.monitor_observer.HTTPSConnection")
    def test_r2_etag_guards_creation_and_replacement(self, connect):
        obj = StatusObject("history-v1.json", "test-token")
        client = connect.return_value
        response = client.getresponse.return_value
        response.status = 404
        self.assertEqual(obj.read(), (None, None))
        response.status = 204
        obj.replace(b"{}", None)
        self.assertEqual(client.request.call_args.kwargs["headers"]["If-None-Match"], "*")
        response.status = 200
        response.getheader.return_value = '"version"'
        response.read.return_value = b"{}"
        self.assertEqual(obj.read(), ({}, '"version"'))
        response.status = 412
        with self.assertRaisesRegex(RuntimeError, "fresh read"):
            obj.replace(b"{}", '"version"')
        headers = client.request.call_args.kwargs["headers"]
        self.assertEqual(headers["If-Match"], '"version"')
        self.assertEqual(headers["Authorization"], "Bearer test-token")
        self.assertEqual(client.close.call_count, 4)

    @patch("src.ingestion.monitor_observer.HTTPSConnection")
    def test_r2_errors_are_never_treated_as_an_empty_history(self, connect):
        obj = StatusObject("history-v1.json", "test-token")
        response = connect.return_value.getresponse.return_value
        response.getheader.return_value = None
        for status in (200, 302, 403, 500):
            response.status = status
            with self.assertRaises(RuntimeError):
                obj.read()

    def test_manual_recovery_during_active_overdue_and_unknown_slot(self):
        revision = "b" * 40
        collected = "2026-12-12T23:38:00Z"
        manual = attempt("manual", event="workflow_dispatch", revision=revision, collected_at=collected,
                         createdAt="2026-12-12T23:35:00Z", updatedAt="2026-12-12T23:40:00Z")
        manual_ci = dict(ci(), databaseId="21", headSha=revision, createdAt="2026-12-12T23:40:00Z")
        recovery = {"github": [manual], "ci_runs": [manual_ci]}
        active = attempt("sched", status="in_progress", conclusion=None, updatedAt=None)

        first = self.observe(NOW, cloud=[active], **recovery)
        self.assertEqual(first["last_verified"]["collection_finished_at"], collected)
        self.assertEqual(first["last_verified"]["published_at"], "2026-12-12T23:42:00Z")
        manual_row, scheduled_row = first["history"]["attempts"]
        self.assertEqual(manual_row["stages"]["publication"]["state"], "passed")
        self.assertEqual(scheduled_row["stages"]["publication"]["state"], "pending")
        self.assertEqual(first["health"], "running")
        self.assertIn("refresh_active", first["reasons"])
        self.assertEqual(read_snapshot(json.dumps(first), NOW)["health"], "running")

        overdue_now = "2026-12-13T00:20:00Z"
        second = self.observe(overdue_now, cloud=[active], **recovery)
        self.assertEqual(second["health"], "stale")
        self.assertIn("refresh_overdue", second["reasons"])
        self.assertEqual(read_snapshot(json.dumps(second), overdue_now)["health"], "stale")

        unknown_now = "2026-12-13T00:25:00Z"
        no_outcome = attempt("sched", status="completed", conclusion=None, updatedAt=unknown_now)
        third = self.observe(unknown_now, cloud=[no_outcome], **recovery)
        self.assertEqual(third["health"], "unknown")
        self.assertIn("execution_outcome_unavailable", third["reasons"])
        self.assertEqual(read_snapshot(json.dumps(third), unknown_now)["health"], "unknown")

        recovered_now = "2026-12-13T00:30:00Z"
        failed_sched = attempt("sched", status="completed", conclusion="failure", updatedAt=recovered_now)
        fourth = self.observe(recovered_now, cloud=[failed_sched], **recovery)
        self.assertEqual(fourth["last_verified"], first["last_verified"])
        self.assertEqual(fourth["history"]["slots"][0]["state"], "failed")
        self.assertEqual(fourth["health"], "operational")
        self.assertEqual(fourth["reasons"], [])
        self.assertEqual(read_snapshot(json.dumps(fourth), recovered_now)["health"], "operational")
