"""Observer replay with no network, real accounts, or model downloads."""
import json
import unittest

from src.ingestion import monitor_evidence as evidence
from src.ingestion.monitor_history import SOURCES, reconcile
from src.ingestion.monitor_summary import history_summary

NOW = "2026-12-12T23:46:00Z"
REV = "a" * 40


def ci():
    return {
        "databaseId": "20", "attempt": 1, "headSha": REV, "event": "push",
        "status": "completed", "conclusion": "success", "createdAt": "2026-12-12T23:36:00Z",
        "jobs": [{"name": name, "conclusion": "success"} for name in ("public-replay", "offline-checks")]
                + [{"name": "publish", "conclusion": "success", "steps": [
                    {"name": "Verify production files", "conclusion": "success",
                     "completedAt": "2026-12-12T23:42:00Z"}]}],
    }


def attempt(name="sample", day="2026-12-12", number=1, *, revision=REV, collected_at=None, **fields):
    run = {"databaseId": name, "status": "completed", "conclusion": "success",
           "createdAt": day + "T23:30:30Z", "updatedAt": day + "T23:36:00Z",
           "attempt": number, "event": "schedule", **fields}
    key = evidence.history_key(name, number)
    tel = {"schema_version": 2, "collection_finished_at": collected_at or day + "T23:33:00Z",
           "totals": {"new_ids": 0, "classified_new": 0, "archive_ids": 220}, "anomalies": []}
    events = {
        "collection": evidence.result("passed", "collected"),
        "classification": evidence.result("skipped", "no_text_to_score"),
        "research": evidence.result("skipped", "no_session_due"),
        "snapshot": evidence.result("passed", "snapshot_pushed", revision=revision),
    }
    return evidence.merge_run_records([run], {key: tel}, [], {key: {"events": events, "detail": "PRIVATE"}})[0]


def check(now=NOW, **changes):
    return dict({"scheduler": {"state": "ENABLED", "schedule": "30 18 * * *",
                               "time_zone": "America/New_York", "observed_at": now,
                               "last_attempt_at": "2026-12-12T23:30:00Z", "invocation_failed": False},
                 "cloud": [attempt()], "github": [], "reports": True, "logs": True,
                 "ci": True, "ci_runs": [ci()]}, **changes)


class HistoryTests(unittest.TestCase):
    def test_k_duplicate_then_older_and_delayed_ci(self):
        queued = dict(ci(), status="queued", conclusion=None, jobs=[])
        history = reconcile(None, check(ci_runs=[queued]), NOW)
        self.assertEqual(history_summary(history, NOW)[0]["state"], "running")
        later = "2026-12-12T23:47:00Z"
        history = reconcile(history, check(later, cloud=[]), later)
        self.assertEqual(history_summary(history, later)[0]["state"], "operational")
        self.assertEqual(history["last_verified"]["revision"], REV)
        self.assertNotIn("PRIVATE", json.dumps(history))
        for clock in (later, NOW):
            self.assertEqual(reconcile(history, check(clock, ci_runs=[queued]), clock), history)
        again = "2026-12-12T23:48:00Z"
        history = reconcile(history, check(again, ci_runs=[queued]), again)
        self.assertEqual(len(history["attempts"]), 1)
        self.assertEqual(history_summary(history, again)[0]["state"], "operational")

    def test_each_missing_source_preserves_timestamp_and_cannot_be_green(self):
        first = reconcile(None, check(), NOW)
        later = "2026-12-12T23:47:00Z"
        for name in SOURCES:
            with self.subTest(name=name):
                current = reconcile(first, check(later, **{name: None}), later)
                self.assertEqual(current["sources"][name], first["sources"][name])
                self.assertEqual(history_summary(current, later)[0]["state"], "unknown")

    def test_missed_slot_and_manual_recovery_remain_separate(self):
        history = reconcile(None, check(cloud=[], github=[attempt(event="workflow_dispatch")]), NOW)
        slot, = history["slots"].values()
        self.assertEqual(slot["state"], "missed")
        self.assertEqual(history_summary(history, NOW)[0]["state"], "stale")
        self.assertTrue(history["last_verified"])
        unknown = reconcile(None, check(cloud=None), NOW)
        self.assertEqual(next(iter(unknown["slots"].values()))["state"], "unknown")

    def test_overdue_then_late_completion_and_independent_attempts(self):
        later = "2026-12-13T00:16:00Z"
        active = attempt(status="in_progress", conclusion=None, updatedAt=None)
        history = reconcile(None, check(later, cloud=[active]), later)
        self.assertEqual(next(iter(history["slots"].values()))["state"], "overdue")
        end = "2026-12-13T00:18:00Z"
        history = reconcile(history, check(end, cloud=[attempt(number=2, updatedAt=end),
                                                      attempt(conclusion="failure")],
                                           github=[attempt(event="workflow_dispatch")]), end)
        slot, = history["slots"].values()
        self.assertTrue(slot["overdue"])
        self.assertEqual(slot["state"], "passed")
        self.assertEqual(len(history["attempts"]), 3)

    def test_backfill_gaps_and_prior_verified_baseline(self):
        history = reconcile(None, check(cloud=[attempt(), attempt("early", "2026-09-01"),
                                                attempt("older", "2026-08-31")]), NOW)
        self.assertEqual(len(history["slots"]), 91)
        self.assertEqual(sum(s["state"] == "unknown" for s in history["slots"].values()), 90)
        self.assertEqual(set(history["attempts"]), {"cloud_run:sample:1", "cloud_run:early:1"})

    def test_invalid_history_and_timestamps_fail_closed(self):
        with self.assertRaises(ValueError):
            reconcile({"schema_version": 2}, check(), NOW)
        with self.assertRaises(ValueError):
            reconcile(None, check(cloud=[attempt(createdAt="2026-12-12T23:55:00Z")]), NOW)
