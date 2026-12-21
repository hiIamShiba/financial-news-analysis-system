from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.ingestion.monitor_evidence import merge_run_records, result
from src.ingestion.monitor_export import build_snapshot, encode_snapshot, read_snapshot
from src.ingestion.monitor_history import reconcile
from src.ingestion.monitor_metrics import metrics
from src.ingestion.monitor_summary import history_summary


NOW = datetime(2026, 12, 5, 23, tzinfo=timezone.utc)
DAY = date(2026, 12, 5)
STARTED = "2026-12-04T23:31:00Z"
FINISHED = "2026-12-04T23:36:00Z"
PRIVATE_REVISION = "a" * 40
PRIVATE_LINK = "https://private.example.com/runs/private-execution"
PRIVATE_SECRET = "ghp_123456789012345678901234567890123456"


def metrics_fixture():
    distribution = {"samples": 0, "median_s": None, "p95_s": None}
    empty = {
        "coverage_start_date": None, "coverage_end_date": None,
        "scheduled": dict.fromkeys(("elapsed", "known", "passed", "failed", "missed", "overdue",
                                    "deadline_missed", "pending", "unknown"), 0) | {"rate": None},
        "publication": dict.fromkeys(("terminal", "passed", "failed", "pending", "unknown", "skipped"), 0)
        | {"rate": None},
        "classification": dict.fromkeys(("new_articles", "scored_articles", "rate")),
        "ticker": dict.fromkeys(("configured", "queried", "zero_fetched", "zero_new", "capped", "recovered_articles")),
        "durations": dict.fromkeys(("collection", "inference", "research", "execution", "end_to_end"), distribution),
        "freshness": {"age_s": None, "latest_article_at": None},
    }
    return {"daily": [], "ranges": {str(days): dict(deepcopy(empty), end_date=DAY.isoformat(),
            start_date=(DAY - timedelta(days=days - 1)).isoformat()) for days in (7, 30, 90)}}


def build_fixture(summary=None, *, now=NOW, empty_retries=0):
    run = {"databaseId": "private-execution", "status": "completed", "conclusion": "success", "event": "schedule",
           "createdAt": STARTED, "updatedAt": FINISHED, "url": PRIVATE_LINK}
    telemetry = {"schema_version": 2, "started_at": STARTED, "collection_finished_at": FINISHED,
                 "totals": {"archive_ids": 50, "new_ids": 0, "linked_existing": 6},
                 "api": {"retries": 0, "empty_retries": empty_retries},
                 "by_ticker": {"AAPL": {"fetched_rows": 25}, "AMZN": {"fetched_rows": 0}},
                 "anomalies": [{"kind": "zero_new", "severity": "info", "detail": PRIVATE_SECRET}],
                 "top_publishers": [["Private publisher", 1]], "private_research": {"prompt": PRIVATE_SECRET}}
    events = {
        "collection": {"state": "passed", "reason": "collected", "started_at": STARTED, "finished_at": FINISHED},
        "classification": {"state": "skipped", "reason": "no_text_to_score"},
        "research": {"state": "skipped", "reason": "no_session_due"},
        "snapshot": {"state": "passed", "reason": "snapshot_pushed", "revision": PRIVATE_REVISION},
    }
    published = "2026-12-04T23:40:00Z"
    jobs = [dict(name=name, conclusion="success") for name in ("offline-checks", "public-replay")]
    jobs.append(dict(name="publish", conclusion="success", steps=[
        dict(name="Verify production files", conclusion="success", completedAt=published)]))
    ci = dict(headSha=PRIVATE_REVISION, event="push", status="completed", conclusion="success", jobs=jobs)
    item, = merge_run_records([run], {"private-execution": telemetry}, [ci],
                              {"private-execution": {"events": events, "log_tail": PRIVATE_SECRET}})
    item.update(sequence=12, source="cloud_run", invoked_at="2026-12-04T23:30:00Z")
    history = {"observed_at": NOW, "slots": {"2026-12-04T23:30:00Z": {"state": "passed", "overdue": False}},
               "attempts": {"cloud:private-execution:1": item}}
    summary = summary or {"state": "operational", "reasons": []}
    scheduler = {"state": "passed", "reason": "Scheduled invocation succeeded", "account": PRIVATE_SECRET}
    verified = {"collection_finished_at": "2026-12-05T06:36:00+07:00", "published_at": published,
                "revision": PRIVATE_REVISION, "totals": {"archive_ids": 50}}
    return build_snapshot(history, now, summary, scheduler, verified, metrics_fixture())


class MonitorExportTests(unittest.TestCase):
    def test_empty_feed_retries_visible_on_recovered_attempt(self):
        snapshot = build_fixture(empty_retries=2)
        self.assertEqual(snapshot["latest_attempt"]["counts"]["retries"], 2)
        self.assertEqual(snapshot["history"]["attempts"][0]["counts"]["retries"], 2)

    def test_cached_success_expires_at_the_pre_start_cutoff(self):
        payload = encode_snapshot(build_fixture())
        before_expiry = read_snapshot(payload, NOW + timedelta(minutes=44, seconds=59))
        self.assertEqual(before_expiry["health"], "operational")
        expired = read_snapshot(payload, NOW + timedelta(minutes=45))
        self.assertEqual(expired["health"], "unknown")
        self.assertEqual(expired["reasons"], ["snapshot_expired"])
        self.assertEqual(expired["observed_at"], "2026-12-05T23:00:00Z")
        self.assertEqual(expired["expires_at"], "2026-12-05T23:45:00Z")
        self.assertEqual(expired["last_verified"]["archive_count"], 50)
        self.assertEqual(encode_snapshot(build_fixture(now=NOW + timedelta(minutes=45))), payload)

    def test_public_projection_includes_zero_and_drops_private_evidence(self):
        snapshot = build_fixture()
        payload = encode_snapshot(snapshot).decode("utf-8")
        for private in (PRIVATE_SECRET, PRIVATE_LINK, PRIVATE_REVISION, "private-execution",
                        "private_research", "Private publisher", "cloud_run", "log_tail"):
            self.assertNotIn(private, payload)
        latest = snapshot["latest_attempt"]
        self.assertEqual(latest["sequence"], 12)
        self.assertEqual(latest["trigger"], "scheduled")
        self.assertEqual(latest["counts"]["new_articles"], 0)
        self.assertIsNone(latest["counts"]["scored_articles"])
        self.assertIsNone(latest["counts"]["linked_articles"])
        self.assertEqual(latest["alerts"], [{"code": "zero_new", "severity": "info"}])
        self.assertEqual(snapshot["last_verified"]["collection_finished_at"], FINISHED)
        self.assertEqual(snapshot["stages"]["collection"]["duration_s"], 300)
        self.assertEqual(snapshot["stages"]["collection"]["counts"]["linked_existing"], 6)
        self.assertEqual(snapshot["stages"]["collection"]["counts"]["configured_tickers"], 2)
        self.assertIsNone(snapshot["stages"]["collection"]["counts"]["queried_tickers"])

    def test_operational_requires_current_verified_evidence_on_write_and_read(self):
        for name, mutate in {
            "missing publication": lambda s: s["last_verified"].update(published_at=None),
            "missing collection": lambda s: s["last_verified"].update(collection_finished_at=None),
            "stale": lambda s: s["last_verified"].update(collection_finished_at="2026-12-02T23:36:00Z"),
            "missed": lambda s: s["history"]["slots"][0].update(state="missed"),
            "failed slot": lambda s: s["history"]["slots"][0].update(state="failed"),
            "failed": lambda s: s["stages"]["checks"].update(state="failed"),
            "missing source": lambda s: s.update(reasons=["monitor_source_unavailable"]),
            "unknown": lambda s: s["stages"]["scheduler"].update(state="unknown"),
            "unverified skip": lambda s: s["stages"]["publication"].update(state="skipped"),
        }.items():
            with self.subTest(name=name):
                candidate = build_fixture()
                mutate(candidate)
                with self.assertRaises(ValueError):
                    encode_snapshot(candidate)
                self.assertEqual(read_snapshot(json.dumps(candidate), NOW)["reasons"], ["snapshot_invalid"])

    def test_verified_unchanged_check_can_refresh_an_old_publication(self):
        candidate = build_fixture()
        candidate["last_verified"].update(collection_finished_at="2026-12-02T23:36:00Z",
                                          published_at="2026-12-02T23:40:00Z", unchanged_checked_at=FINISHED)
        for stages in (candidate["stages"], candidate["history"]["attempts"][0]["stages"]):
            for name in ("snapshot", "checks", "publication"):
                stages[name].update(state="skipped", reason="snapshot_unchanged",
                                    started_at=None, finished_at=None, duration_s=None)
        self.assertEqual(read_snapshot(encode_snapshot(candidate), NOW)["health"], "operational")
        candidate["last_verified"]["unchanged_checked_at"] = STARTED
        with self.assertRaises(ValueError):
            encode_snapshot(candidate)

    def test_rejected_export_leaves_previous_bytes_and_expiry_intact(self):
        original = encode_snapshot(build_fixture())
        with TemporaryDirectory() as directory:
            target = Path(directory) / "status.json"
            target.write_bytes(original)
            for mutate in (
                lambda row: row["history"]["attempts"][0].update(private_log="a private diagnostic"),
                lambda row: row["stages"]["research"].update(reason=PRIVATE_SECRET),
                lambda row: row["ranges"]["7"]["publication"].update(rate=1.5),
                lambda row: row["last_verified"].update(archive_count=-1),
            ):
                with self.subTest(mutate=mutate):
                    candidate = build_fixture()
                    mutate(candidate)
                    with self.assertRaises(ValueError):
                        target.write_bytes(encode_snapshot(candidate))
                    self.assertEqual(target.read_bytes(), original)
                    snapshot = read_snapshot(target.read_bytes(), NOW + timedelta(minutes=45))
                    self.assertEqual(snapshot["reasons"], ["snapshot_expired"])

    def test_serialized_scan_rejects_a_secret_even_if_schema_allows_it(self):
        candidate = build_fixture({"state": "unknown", "reasons": []})
        candidate["reasons"] = [PRIVATE_SECRET]
        with patch("src.ingestion.monitor_export.APPROVED_REASONS", {PRIVATE_SECRET, *(
            row["reason"] for row in candidate["stages"].values()
        )}):
            with self.assertRaisesRegex(ValueError, "serialized content"):
                encode_snapshot(candidate)

    def test_invalid_schema_and_invalid_ordering_are_unknown(self):
        original = encode_snapshot(build_fixture()).decode("utf-8")
        for payload in (None, b"", original.replace('"schema_version":1', '"schema_version":2'),
                        original.replace('"schema_version":1', '"schema_version":1,"schema_version":1'),
                        original.replace('"expires_at":"2026-12-05T23:45:00Z"',
                                         '"expires_at":"2026-12-05T22:59:00Z"'),
                        original.replace('"expires_at":"2026-12-05T23:45:00Z"',
                                         '"expires_at":"2026-12-05T23:45:00+07:00"')):
            with self.subTest(payload_type=type(payload).__name__):
                self.assertEqual(read_snapshot(payload, NOW), {
                    "health": "unknown", "reasons": ["snapshot_invalid"], "observed_at": None,
                })
        self.assertEqual(read_snapshot(original, NOW - timedelta(seconds=1))["reasons"], ["snapshot_invalid"])

    def test_legacy_and_unrecognized_summary_reasons_are_sanitized(self):
        snapshot = build_fixture({"state": "legacy", "reasons": ["Historical run · Partial stage records",
                                                                 PRIVATE_SECRET, "3 collection warnings",
                                                                 "Monitoring source unavailable"]})
        result = json.loads(encode_snapshot(snapshot))
        self.assertEqual(result["health"], "unknown")
        self.assertEqual(result["reasons"], ["legacy_evidence_partial", "reason_unavailable", "collection_warnings",
                                             "monitor_source_unavailable"])

    def test_legacy_v1_unchanged_check_uses_collection_time_across_stages_and_verified(self):
        base_now = "2026-12-11T23:46:00Z"
        base_run = {"databaseId": "base", "status": "completed", "conclusion": "success",
                    "createdAt": "2026-12-11T23:30:30Z", "updatedAt": "2026-12-11T23:36:00Z",
                    "attempt": 1, "event": "schedule"}
        base_tel = {"schema_version": 2, "started_at": "2026-12-11T23:31:00Z",
                    "collection_finished_at": "2026-12-11T23:33:00Z",
                    "totals": {"new_ids": 0, "classified_new": 0, "archive_ids": 50}, "anomalies": []}
        base_events = {
            "collection": result("passed", "collected", started_at=None, finished_at=None),
            "classification": result("skipped", "no_text_to_score"),
            "research": result("skipped", "no_session_due"),
            "snapshot": result("passed", "snapshot_pushed", revision=PRIVATE_REVISION),
        }
        base_item, = merge_run_records([base_run], {"base": base_tel}, [], {"base": {"events": base_events}})
        base_ci = {
            "databaseId": "20", "attempt": 1, "headSha": PRIVATE_REVISION, "event": "push",
            "status": "completed", "conclusion": "success", "createdAt": "2026-12-11T23:36:00Z",
            "jobs": [{"name": name, "conclusion": "success"} for name in ("public-replay", "offline-checks")]
                    + [{"name": "publish", "conclusion": "success", "steps": [
                        {"name": "Verify production files", "conclusion": "success",
                         "completedAt": "2026-12-11T23:42:00Z"}]}],
        }
        history = reconcile(None, {
            "scheduler": {"state": "ENABLED", "schedule": "30 18 * * *", "time_zone": "America/New_York",
                          "observed_at": base_now, "last_attempt_at": "2026-12-11T23:30:00Z",
                          "invocation_failed": False},
            "cloud": [base_item], "github": [], "reports": True, "logs": True, "ci": True, "ci_runs": [base_ci],
        }, base_now)

        for timestamps in ({}, {"started_at": None, "finished_at": None}):
            with self.subTest(timestamps=timestamps):
                self._check_legacy_unchanged(history, timestamps)

    def _check_legacy_unchanged(self, history, timestamps):
        check_now = "2026-12-12T23:46:00Z"
        v1_run = {"databaseId": "v1-unchanged", "status": "completed", "conclusion": "success",
                  "createdAt": "2026-12-12T23:30:30Z", "updatedAt": "2026-12-12T23:40:00Z",
                  "attempt": 1, "event": "schedule"}
        v1_tel = {"schema_version": 1, "started_at": "2026-12-12T23:31:00Z",
                  "finished_at": "2026-12-12T23:35:00Z",
                  "totals": {"new_ids": 0, "archive_ids": 50}, "anomalies": []}
        v1_events = {
            "collection": result("passed", "collected", **timestamps),
            "classification": result("skipped", "no_text_to_score"),
            "research": result("skipped", "no_session_due"),
            "snapshot": result("skipped", "snapshot_unchanged", base_revision=PRIVATE_REVISION),
        }
        v1_item, = merge_run_records([v1_run], {"v1-unchanged": v1_tel}, [],
                                     {"v1-unchanged": {"events": v1_events}})
        history = reconcile(history, {
            "scheduler": {"state": "ENABLED", "schedule": "30 18 * * *", "time_zone": "America/New_York",
                          "observed_at": check_now, "last_attempt_at": "2026-12-12T23:30:00Z",
                          "invocation_failed": False},
            "cloud": [v1_item], "github": [], "reports": True, "logs": True, "ci": True, "ci_runs": [],
        }, check_now)
        summary, scheduler, verified = history_summary(history, check_now)
        snapshot = build_snapshot(history, check_now, summary, scheduler, verified, metrics(history, check_now))
        payload = encode_snapshot(snapshot)
        loaded = read_snapshot(payload, check_now)
        self.assertEqual(loaded["health"], "operational")
        self.assertEqual(loaded["last_verified"]["unchanged_checked_at"], "2026-12-12T23:35:00Z")
        self.assertEqual(loaded["stages"]["collection"]["started_at"], "2026-12-12T23:31:00Z")
        self.assertEqual(loaded["stages"]["collection"]["finished_at"], "2026-12-12T23:35:00Z")
        baseline = loaded["history"]["attempts"][1]["stages"]["collection"]
        self.assertEqual(baseline["started_at"], "2026-12-11T23:31:00Z")
        self.assertEqual(baseline["finished_at"], "2026-12-11T23:33:00Z")


if __name__ == "__main__":
    unittest.main()
