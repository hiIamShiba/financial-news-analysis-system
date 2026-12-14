"""End-to-end scheduled observer tests using in-memory conditional object writes."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from src.ingestion.monitor_export import read_snapshot
from src.ingestion.monitor_observer import StatusObject, run_check
from src.ingestion.monitor_reader import status_text
from test_monitor_history import NOW, attempt, check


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

    def test_storage_generation_guards_both_reads_and_writes(self):
        bucket = Mock()
        obj = StatusObject(bucket, "fixture.json")
        bucket.get_blob.return_value = None
        self.assertEqual(obj.read(), (None, 0))
        blob = Mock(generation=8)
        bucket.get_blob.return_value = blob
        blob.download_as_bytes.return_value = b'{}'
        self.assertEqual(obj.read(), ({}, 8))
        blob.download_as_bytes.assert_called_once_with(if_generation_match=8)
        obj.replace(b'{}', 8)
        bucket.blob.return_value.upload_from_string.assert_called_once_with(
            b'{}', content_type="application/json", if_generation_match=8)
