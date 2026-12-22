"""Sanitized provider fixtures for the Phase 1 evidence and desktop contract."""
import json
from pathlib import Path
import queue
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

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

    def test_historical_counts_preserve_unknown_values(self):
        self.assertIsNone(evidence.ticker_queried({"fetched_rows": 0}))
        self.assertIs(evidence.ticker_queried({"fetched_rows": 3}), True)
        self.assertIs(evidence.ticker_queried({"queried": False, "fetched_rows": 0}), False)
        self.assertIsNone(evidence.linked_article_count({"linked_existing": 5}, {}))
        self.assertEqual(evidence.linked_article_count({}, {"linked_existing": 0}), 0)
        self.assertEqual(evidence.linked_article_count({"linked_articles": 2}, {"linked_existing": 5}), 2)

    def test_partial_history_skips_invalid_lines_and_retains_both_schemas(self):
        text = '\n'.join(['', '{', '[]', 'null', '{"run_id": 8}', json.dumps(self.record)])
        records = evidence.parse_history_jsonl(text, include_unidentified=True)
        self.assertEqual(records, {"8": {"run_id": 8}, "sample": self.record})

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
        self.assertEqual(evidence.stage_events(log, "sample", "1")["snapshot"]["attempt"], 1)
        for bad_attempt in ("bad", True, 0, -1):
            self.assertEqual(evidence.stage_events(log, "sample", bad_attempt), {})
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
            logs, [],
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

    def test_latest_execution_failure_is_not_a_previous_failure(self):
        self.run["conclusion"] = "failure"
        item = evidence.merge_run_records([self.run], {}, [])[0]
        data = {"checked": NOW, "merged": [item]}
        summary = DESKTOP["summarize"](data, DESKTOP["GITHUB"], NOW)[0]
        self.assertEqual(summary["state"], "failed")
        self.assertIn("Collector execution failed", summary["reasons"])
        self.assertFalse(any("previous refresh" in reason for reason in summary["reasons"]))
        data["merged"].append(dict(item, run_id="older"))
        summary = DESKTOP["summarize"](data, DESKTOP["GITHUB"], NOW)[0]
        self.assertTrue(any("previous refresh" in reason for reason in summary["reasons"]))

    def test_cloud_retry_uses_latest_attempt_from_logs_or_history(self):
        fn = DESKTOP["collect_cloud"]
        execution = {"metadata": {"name": "sample", "creationTimestamp": NOW},
                     "status": {"conditions": [{"type": "Completed", "status": "False"}]}}
        logs = [{"labels": {"run.googleapis.com/execution_name": "sample"},
                 "textPayload": "MONITOR_STAGE " + json.dumps(dict(
                     execution_id=rid, attempt=n, stage=stage, state="failed", reason=stage))}
                for rid, n, stage in [("sample", 1, "collection"), ("sample", 2, "research"),
                                      ("other", 4, "snapshot"), ("sample", -1, "classification")]]
        for history, expected in [({}, 2), ({"sample": self.record}, 2),
                                  ({"sample:3": dict(self.record, attempt=3)}, 3)]:
            responses = iter([{}, [execution], logs, []])
            with patch.dict(fn.__globals__, {
                "gcloud": lambda *args: json.dumps(next(responses)),
                "_fetch_remote_history": lambda _: history,
                "gh": lambda *args: "[]",
            }):
                item = fn({})["merged"][0]
            self.assertEqual(item["run"]["attempt"], expected)
            self.assertEqual(set(item["extra"]["events"]), {"research"} if expected == 2 else set())
            self.assertEqual(item["telemetry"], history.get("sample:3"))

    def test_cached_baseline_preserves_latest_unchanged_chain(self):
        base = evidence.last_verified([self.merge([workflow()])])
        newer = dict(base, unchanged_checked_at="2026-12-13T23:33:00Z", equivalent_revision="b" * 40)
        for bad in [{"revision": REVISION}, dict(base, published_at="bad"), "broken"]:
            self.assertEqual(evidence.newest_verified(bad, newer, base), newer)
            self.assertEqual(evidence.newest_verified(base, newer, bad), newer)
        self.run["createdAt"] = "bad"
        self.assertEqual(evidence.last_verified([self.merge([workflow()])], newer), newer)
        self.assertEqual(evidence.last_verified([], dict(base, unchanged_checked_at="bad")), base)

    def test_cloud_unchanged_uses_legacy_finish_and_classification_counts(self):
        base = evidence.last_verified([self.merge([workflow()])])
        self.events["snapshot"] = evidence.result("skipped", "snapshot_unchanged", base_revision=REVISION)
        del self.events["classification"]
        del self.record["collection_finished_at"]
        self.record.update(finished_at=NOW, classification=dict(state="passed", new_scored=3))
        item = self.merge([])
        self.assertEqual(item["stages"]["classification"]["counts"]["new_scored"], 3)
        self.assertEqual(item["deploy_label"], "Skipped")
        data = {"checked": NOW, "merged": [item], "last_verified": base}
        summary, _, verified = DESKTOP["summarize"](data, DESKTOP["GITHUB"], NOW)
        self.assertEqual(summary["state"], "operational")
        self.assertEqual(verified["unchanged_checked_at"], NOW)

    @unittest.skipUnless("Monitor" in DESKTOP, "Tk unavailable")
    def test_manual_refresh_saves_cloud_snapshot_and_releases_button_on_error(self):
        monitor = DESKTOP["Monitor"]
        ui = Mock(busy=False, timer=None, data={"last_verified": {"published_at": "bad"}},
                  cloud_data={"checked": NOW}, messages=queue.Queue())
        ui.source.get.return_value = DESKTOP["GITHUB"]
        cloud = Mock(return_value={"merged": [], "checked": NOW})
        manual = Mock(return_value={"merged": []})
        with TemporaryDirectory() as directory, patch.dict(monitor.refresh.__globals__, {
            "CACHE": Path(directory) / "desktop-status.json", "collect_cloud": cloud, "collect": manual,
        }), patch("threading.Thread") as thread:
            monitor.refresh(ui)
            ui.cloud_data["checked"] = "changed"
            thread.call_args.kwargs["target"]()
            monitor.poll(ui)
            cloud.assert_called_once_with({"checked": NOW})
            self.assertEqual(DESKTOP["load_cache"](DESKTOP["CLOUD"])["checked"], NOW)
            manual.side_effect = TypeError("bad payload")
            monitor.refresh(ui)
            thread.call_args.kwargs["target"]()
            monitor.poll(ui)
            self.assertFalse(ui.busy)
            self.assertTrue(ui.request_failed)
            ui.refresh_btn.state.assert_called_with(["!disabled"])

    def test_preview_uses_log_counts_and_never_changes_production(self):
        production = self.merge([workflow()])
        self.events["snapshot"] = evidence.result("skipped", "preview")
        self.events["collection"].update(window={"from": "2026-12-12"},
                                         counts={"new_ids": 165, "linked_existing": 4})
        self.events["classification"] = evidence.result("passed", "classification_complete",
                                                       counts={"new_scored": 165, "edited_scored": 0})
        run = dict(self.run, databaseId="preview", event="Cloud Run")
        preview = evidence.merge_run_records([run], {}, [], {"preview": {"events": self.events}})[0]
        self.assertTrue(evidence.is_preview(preview))
        self.assertEqual((preview["new_count"], preview["classified_count"], preview["linked_count"]),
                         (165, 165, 4))
        self.assertEqual(preview["health"], "ok")
        self.assertEqual(preview["deploy_label"], "Skipped")
        self.assertEqual(preview["stages"]["checks"]["state"], "skipped")
        self.assertFalse(evidence.last_verified([preview]))
        data = {"merged": [preview, production], "checked": NOW}
        summary, _, verified = DESKTOP["summarize"](data, DESKTOP["GITHUB"], NOW)
        self.assertEqual(summary["state"], "operational")
        self.assertEqual(verified["revision"], REVISION)

    def test_legacy_commit_and_exact_attempt_duration(self):
        patch_text = REVISION + '\n+{"schema_version":1,"run_id":42}\n'
        revisions = evidence.legacy_revisions(patch_text)
        self.assertEqual(revisions, {"42": REVISION})
        self.assertEqual(evidence.legacy_revisions(patch_text + patch_text.replace(REVISION, "b" * 40)), {})
        steps = [{"name": name, "conclusion": "success"} for name in (
            "Collect company news", "Update sentiment snapshot", "Publish idempotent research bundles")]
        extra = {"events": evidence.legacy_steps(steps, revisions["42"]),
                 "started_at": "2026-12-10T15:24:35Z", "finished_at": "2026-12-10T15:37:24Z"}
        row = evidence.merge_run_records([dict(self.run, databaseId=42)],
                                         {"42": {"durations_s": {"total": 130}, "schema_version": 1}},
                                         [workflow()], {"42": extra})[0]
        self.assertEqual(row["duration_s"], 769)
        self.assertEqual(row["deploy_label"], "Verified")
        self.assertEqual(row["stages"]["research"]["reason"], "Workflow step succeeded")
        self.assertNotIn("snapshot", evidence.legacy_steps(steps))

    def test_missing_legacy_steps_remain_unverified(self):
        run = dict(self.run, event="workflow_dispatch")
        item = evidence.merge_run_records([run], {}, [], {})[0]
        self.assertEqual(item["health"], "unknown")
        self.assertEqual(item["run"]["conclusion"], "success")
        self.assertEqual(item["deploy_label"], "Unknown")
        self.assertIsNone(item["new_count"])
