"""Sanitized provider fixtures for the Phase 1 evidence and desktop contract."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

from src.ingestion import monitor_evidence as evidence

DESKTOP = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/finnhub_monitor.pyw"))
NOW = "2026-12-12T23:42:00Z"
REVISION = "a" * 40


def workflow():
    return {
        "databaseId": 23, "attempt": 1, "headSha": REVISION, "event": "push",
        "status": "completed", "conclusion": "success",
        "jobs": [
            {"name": "public-replay", "conclusion": "success"},
            {"name": "offline-checks", "conclusion": "success"},
            {"name": "publish", "conclusion": "success", "steps": [
                {"name": "Verify production files", "conclusion": "success", "completedAt": NOW}
            ]},
        ],
    }


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.run = {"databaseId": "sample", "status": "completed", "conclusion": "success",
                    "createdAt": "2026-12-12T23:30:30Z", "updatedAt": "2026-12-12T23:36:00Z",
                    "event": "schedule"}
        self.record = {"schema_version": 2, "run_id": None, "source": "cloud_run", "attempt": 1,
                       "execution_id": "sample", "collection_finished_at": "2026-12-12T23:33:00Z",
                       "totals": {"new_ids": 0, "archive_ids": 220}, "anomalies": []}
        self.events = {
            "collection": evidence.result("passed", "collected"),
            "classification": evidence.result("skipped", "no_text_to_score"),
            "research": evidence.result("skipped", "no_session_due"),
            "snapshot": evidence.result("passed", "snapshot_pushed", revision=REVISION),
        }

    def merge(self, ci):
        return evidence.merge_run_records([self.run], {"sample": self.record}, ci,
                                          {"sample": {"events": self.events}})[0]

    def summary(self, item, failed=False):
        data = {"checked": NOW, "merged": [item], "runs": [self.run], "executions_observed_at": NOW,
                "scheduler": {"observed_at": NOW, "state": "ENABLED", "schedule": "30 18 * * *",
                              "time_zone": "America/New_York", "invocation_failed": False,
                              "last_attempt_at": "2026-12-12T23:30:00Z"}}
        return DESKTOP["summarize"](data, DESKTOP["CLOUD"], NOW, failed)[0]["state"]

    def test_weekend_verified_and_cached_refresh_failure(self):
        item = self.merge([workflow()])
        self.assertEqual(self.summary(item), "operational")
        self.assertEqual(self.summary(item, failed=True), "unknown")
        self.assertEqual(evidence.last_verified([item])["published_at"], NOW)

    def test_queued_then_failed_verification(self):
        ci = workflow()
        ci.update(status="queued", conclusion=None, jobs=[])
        self.assertEqual(self.summary(self.merge([ci])), "running")
        ci = workflow()
        ci["jobs"][-1]["steps"][0]["conclusion"] = "failure"
        self.assertEqual(self.summary(self.merge([ci])), "failed")

    def test_wrong_revision_or_missing_verification_never_confirms_publication(self):
        for revision in ["b" * 40, REVISION[:7]]:
            self.assertEqual(self.summary(self.merge([dict(workflow(), headSha=revision)])), "unknown")
        ci = workflow()
        ci["jobs"][-1]["steps"] = []
        self.assertEqual(self.summary(self.merge([ci])), "unknown")
        self.assertEqual(evidence.last_verified([self.merge([ci])]), {})

    def test_manual_history_only_and_dispatch_failure(self):
        self.run["event"] = "workflow_dispatch"
        self.events["snapshot"] = evidence.result("skipped", "snapshot_unchanged", base_revision=REVISION)
        item = self.merge([])
        self.assertEqual(item["deploy_label"], "Skipped")
        self.assertFalse(evidence.last_verified([item]))
        self.events["snapshot"] = evidence.result("passed", "snapshot_pushed", revision=REVISION)
        self.events["checks"] = evidence.result("failed", "ci_dispatch_failed")
        self.assertEqual(self.merge([])["stages"]["checks"]["state"], "failed")

    def test_manual_rerun_identity_and_log_filter(self):
        rows = [dict(self.record, source="github", attempt=i) for i in [1, 2]]
        records = evidence.parse_history_jsonl("\n".join(map(json.dumps, [self.record, *rows])))
        self.assertEqual(set(records), {"sample", "sample:2"})
        log = "\n".join("job\tMONITOR_STAGE " + json.dumps(dict(row, stage="snapshot",
                         state="passed", reason="snapshot_pushed")) for row in rows)
        self.assertEqual(evidence.stage_events(log, "sample", 1)["snapshot"]["attempt"], 1)
        self.assertFalse(evidence.stage_events(log, "unrelated", 1))

    def test_v2_cloud_identity_does_not_depend_on_legacy_run_id(self):
        records = evidence.parse_history_jsonl(json.dumps(self.record), True)
        raw = {"metadata": {"name": "sample", "creationTimestamp": self.run["createdAt"]},
               "status": {"conditions": [{"type": "Completed", "status": "True"}],
                          "completionTime": self.run["updatedAt"]}}
        _, matched, details = DESKTOP["cloud_runs"]([raw], records)
        self.assertEqual(matched["sample"], self.record)
        self.assertNotIn("inferred", details["sample"])

    def test_cloud_adapter_joins_logs_history_and_ci(self):
        ci = workflow()
        logs = [{"labels": {"run.googleapis.com/execution_name": "sample"},
                 "textPayload": "MONITOR_STAGE " + json.dumps(dict(fields, stage=name,
                     execution_id="sample", attempt=1))} for name, fields in self.events.items()]
        responses = [
            {"state": "ENABLED", "schedule": "30 18 * * *", "timeZone": "America/New_York"},
            [{"metadata": {"name": "sample", "creationTimestamp": self.run["createdAt"]},
              "status": {"completionTime": self.run["updatedAt"],
                         "conditions": [{"type": "Completed", "status": "True"}]}}],
            logs,
        ]
        fn = DESKTOP["collect_cloud"]
        with patch.dict(fn.__globals__, {
            "gcloud": lambda *args: json.dumps(responses.pop(0)),
            "_fetch_remote_history": lambda _: {"sample": self.record},
            "gh": lambda *args: json.dumps([ci] if args[1] == "list" else ci),
        }):
            data = fn({})
        self.assertEqual(data["merged"][0]["health"], "ok")
        self.assertEqual(json.loads(json.dumps(data))["merged"][0]["deploy_label"], "Verified")
