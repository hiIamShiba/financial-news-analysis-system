from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from src.ingestion import recover_collection as recovery


class DelayedRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.failed = datetime(2026, 12, 20, 23, 42, tzinfo=timezone.utc)
        self.now = self.failed + timedelta(minutes=40)
        due = "2026-12-20T23:30:00Z"
        self.row = dict(trigger="scheduled", state="failed", scheduled_at=due,
                        finished_at=self.failed.isoformat(),
                        stages={"collection": dict(state="failed", reason="collection_failed")})
        self.snapshot = dict(health="failed", reasons=["collection_failed"],
                             observed_at=self.now.isoformat(),
                             history=dict(attempts=[self.row], slots=[dict(state="failed", due_at=due)]))

    def test_only_current_failed_collection_is_eligible(self):
        self.assertEqual(recovery.failure_time(self.snapshot, self.now), self.failed)
        for state in ("unknown", "degraded", "operational", "running"):
            self.assertIsNone(recovery.failure_time(dict(self.snapshot, health=state), self.now))
        self.assertIsNone(recovery.failure_time(self.snapshot, self.now + timedelta(days=1)))
        self.assertIsNone(recovery.failure_time(self.snapshot, self.now + timedelta(hours=21)))
        newer = dict(deepcopy(self.row), trigger="manual", scheduled_at=None)
        self.snapshot["history"]["attempts"].insert(0, newer)
        self.assertEqual(recovery.failure_time(self.snapshot, self.now), self.failed)
        newer["stages"]["collection"]["state"] = "passed"
        self.assertIsNone(recovery.failure_time(self.snapshot, self.now))
        newer["stages"]["collection"] = dict(state="failed", reason="setup_failed")
        self.assertIsNone(recovery.failure_time(self.snapshot, self.now))

    def test_rechecks_never_repeat_a_tier_or_overlap_active_collection(self):
        runs = []
        def tier(minutes):
            return recovery.due_tier(self.failed, self.failed + timedelta(minutes=minutes), runs)
        for threshold in (30, 120, 360):
            self.assertIsNone(tier(threshold - 1))
            self.assertEqual(tier(threshold), threshold)
            runs.append(dict(createdAt=(self.failed + timedelta(minutes=threshold)).isoformat(),
                             status="completed", conclusion="failure"))
            self.assertIsNone(tier(threshold + 40))
        runs.pop()
        runs[-1]["status"] = "queued"
        self.assertIsNone(tier(360))
        runs[-1].update(status="completed", conclusion="success")
        self.assertIsNone(tier(360))

    def test_dispatch_uses_only_main_and_no_untrusted_arguments(self):
        with patch.object(recovery, "fetch_status", return_value=b"{}"), \
             patch.object(recovery, "datetime") as clock, \
             patch.object(recovery, "read_snapshot", return_value=self.snapshot), \
             patch.object(recovery.subprocess, "check_output", return_value="[]"), \
             patch.object(recovery.subprocess, "run") as dispatch:
            clock.now.return_value = self.now
            recovery.main()
            dispatch.assert_called_once_with(
                ["gh", "workflow", "run", "collect-news.yml", "--repo", recovery.REPO, "--ref", "main"],
                check=True,
                timeout=30,
            )
