"""Offline fixtures for the independent collector evidence reader."""
from datetime import datetime, timedelta
import json
import unittest
from unittest.mock import patch

from src.ingestion import monitor_sources as sources
from src.ingestion.monitor_history import reconcile
from src.ingestion.monitor_metrics import metrics


NOW = datetime.fromisoformat("2026-12-14T00:00:00+00:00")
STARTED = "2026-12-13T23:30:31Z"
FINISHED = "2026-12-13T23:40:00Z"
RETRY = "2026-12-13T23:37:00Z"
REVISION = "a" * 40


def cloud_run(name, conclusion="True", preview=False, started=STARTED):
    return {
        "metadata": {"name": name, "creationTimestamp": started, "annotations": {
            "run.googleapis.com/creator": f"news-scheduler@{sources.PROJECT}.iam.gserviceaccount.com",
        }},
        "status": {"startTime": started, "completionTime": FINISHED,
                   "conditions": [{"type": "Completed", "status": conclusion, "message": "internal log text"}]},
        "spec": {"template": {"spec": {"containers": [{"env": [{"name": "PUBLISH_MODE",
                                                                "value": "preview" if preview else "production"}]}]}}},
    }


def workflow(run_id, attempt=1, **fields):
    return dict({"databaseId": run_id, "attempt": attempt, "event": "workflow_dispatch",
                 "status": "completed", "conclusion": "success", "createdAt": STARTED,
                 "updatedAt": FINISHED}, **fields)


def stage(run_id, attempt, name, state, reason, **fields):
    return "MONITOR_STAGE " + json.dumps(dict(execution_id=run_id, attempt=attempt, stage=name,
                                              state=state, reason=reason, **fields))


def cloud_log(run_id, *args, **kwargs):
    return {"labels": {"run.googleapis.com/execution_name": run_id},
            "textPayload": stage(run_id, *args, **kwargs)}


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.cloud = []
        self.github = []
        self.ci = []
        self.exact_ci = []
        self.logs = []
        self.raw = ""
        self.run_views = {}
        self.failed_sources = set()
        self.reads = []

    def call_cloud(self, *args):
        source = args[0]
        self.reads.append(args)
        if source in self.failed_sources:
            raise RuntimeError("provider unavailable")
        if source == "scheduler":
            return json.dumps(dict(state="ENABLED", schedule="30 18 * * *", timeZone="America/New_York"))
        if source == "run":
            return json.dumps(self.cloud)
        if source == "logging":
            return json.dumps(self.logs)
        self.fail_unexpected(args)

    def call_gh(self, *args):
        self.reads.append(args)
        if args[0] == "api" and args[1].endswith(sources.HISTORY_PATH):
            if "reports" in self.failed_sources:
                raise RuntimeError("provider unavailable")
            return self.raw
        if args[:2] == ("run", "list"):
            is_ci = sources.CI_WORKFLOW in args
            if ("ci" if is_ci else "github") in self.failed_sources:
                raise RuntimeError("provider unavailable")
            if not is_ci:
                return json.dumps(self.github)
            return json.dumps(self.exact_ci if "--commit" in args else self.ci)
        if args[:2] == ("run", "view"):
            result = self.run_views[str(args[2]), args[args.index("--attempt") + 1]]
            if "--log" in args:
                log = result.get("log")
                if log is None:
                    raise RuntimeError("logs unavailable")
                return log
            return json.dumps(result["metadata"])
        self.fail_unexpected(args)

    @staticmethod
    def fail_unexpected(args):
        raise AssertionError(f"Unexpected provider read {args}")

    def observe(self, previous=None):
        with (patch.object(sources, "gh", side_effect=self.call_gh),
              patch.object(sources, "gcloud", side_effect=self.call_cloud),
              patch.object(sources, "_legacy_revisions", return_value={}),
              patch.object(sources, "datetime", wraps=datetime) as time):
            time.now.return_value = NOW
            return sources.observe(previous or {})

    def test_empty_and_unavailable_reads_are_independent(self):
        observation = self.observe()
        self.assertEqual(observation["cloud"], [])
        self.assertEqual(observation["github"], [])
        self.assertEqual(observation["executions_observed_at"], NOW.isoformat())
        self.assertTrue(all(observation[name] for name in ("scheduler", "logs", "reports", "ci")))
        for command, source in (("scheduler", "scheduler"), ("run", "cloud"), ("github", "github"),
                                ("logging", "logs"), ("reports", "reports"), ("ci", "ci")):
            with self.subTest(source=source):
                self.failed_sources = {command}
                observation = self.observe()
                self.assertIs(observation[source], None if source in ("scheduler", "cloud", "github") else False)
                for name in ("cloud", "github"):
                    if name != source:
                        self.assertEqual(observation[name], [])
                for name in ("scheduler", "logs", "reports", "ci"):
                    if name != source:
                        self.assertTrue(observation[name])

    def test_malformed_reports_leave_successful_provider_evidence_available(self):
        self.raw = "{}\nunexpected response\n"
        self.cloud = [cloud_run("failed", "False")]
        observation = self.observe()
        self.assertFalse(observation["reports"])
        self.assertEqual(observation["cloud"][0]["health"], "failed")

    def test_cloud_backfill_keeps_retries_and_scopes_logs(self):
        self.cloud = [cloud_run("collection-run"), cloud_run("preview", preview=True)]
        report = dict(schema_version=2, source="cloud_run", execution_id="collection-run", attempt=2,
                      started_at=RETRY, collection_finished_at=FINISHED, totals={"new_ids": 0})
        self.raw = json.dumps(report)
        self.logs = [cloud_log("collection-run", 2, "snapshot", "skipped", "snapshot_unchanged",
                               started_at=RETRY, finished_at=FINISHED),
                     cloud_log("collection-run", 1, "collection", "failed", "collection_failed",
                               started_at=STARTED, finished_at=RETRY),
                     cloud_log("unknown", 8, "snapshot", "passed", "snapshot_pushed", revision=REVISION)]
        observation = self.observe({"sources": {"cloud": "2026-12-13T23:00:00Z", "logs": "2026-12-13T23:00:00Z"}})
        retry, collector = observation["cloud"]
        self.assertEqual([item["run"]["attempt"] for item in (collector, retry)], [1, 2])
        self.assertEqual(collector["run"]["conclusion"], "failure")
        self.assertEqual(collector["run"]["updatedAt"], RETRY)
        self.assertIsNone(collector["telemetry"])
        self.assertEqual(retry["run"]["createdAt"], RETRY)
        self.assertEqual(retry["run"]["executionStartedAt"], STARTED)
        self.assertEqual(retry["telemetry"], report)
        self.assertNotIn("internal log text", json.dumps(observation))
        self.assertEqual(sum(args[0] == "logging" for args in self.reads), 1)
        self.assertTrue(any("--freshness=4h" in args for args in self.reads))

    def test_github_failed_first_attempt_and_cached_rerun(self):
        latest = workflow(42, 2, startedAt=RETRY)
        self.github = [latest]
        self.run_views["42", "1"] = {
            "metadata": workflow(42, conclusion="failure", updatedAt=RETRY, jobs=[]),
            "log": stage(42, 1, "collection", "failed", "failed_api") + "\nprivate log text",
        }
        self.run_views["42", "2"] = {
            "metadata": {"jobs": []},
            "log": stage(42, 2, "snapshot", "skipped", "snapshot_unchanged"),
        }
        report = dict(schema_version=2, source="github", execution_id="42", attempt=2,
                      started_at=RETRY, collection_finished_at=FINISHED)
        self.raw = json.dumps(report)
        result = self.observe()
        second, first = result["github"]
        self.assertTrue(result["logs"])
        self.assertEqual(first["health"], "failed")
        self.assertEqual(second["run"]["createdAt"], RETRY)
        self.assertEqual(second["stages"]["snapshot"]["reason"], "snapshot_unchanged")
        self.assertNotIn("private log text", json.dumps(result))
        self.reads.clear()
        result = self.observe({"attempts": {"github:42:1": first, "github:42:2": second}})
        self.assertEqual(result["github"], [second, first])
        self.assertFalse(any(args[:2] == ("run", "view") for args in self.reads))

    def test_expired_github_logs_preserve_attempt_without_renewing_its_evidence(self):
        started = "2026-08-01T23:30:00Z"
        self.github = [workflow(42, createdAt=started, updatedAt=started, conclusion="failure")]
        self.run_views["42", "1"] = {"metadata": {"jobs": []}}
        result = self.observe()
        item = result["github"][0]
        self.assertTrue(result["logs"])
        self.assertEqual(item["health"], "failed")
        self.assertFalse(item["extra"].get("completed_fetched"))
        self.reads.clear()
        self.assertTrue(self.observe({"attempts": {"github:42:1": item}})["logs"])
        self.assertFalse(any(args[:2] == ("run", "view") for args in self.reads))

    def test_delayed_ci_is_refreshed_for_a_revision_outside_execution_list(self):
        self.cloud = [cloud_run("old")]
        self.logs = [cloud_log("old", 1, "snapshot", "passed", "snapshot_pushed", revision=REVISION)]
        ci = workflow(99, event="push", headSha=REVISION, status="queued", conclusion=None)
        self.exact_ci = [ci]
        observation = self.observe()
        old = observation["cloud"][0]
        self.assertEqual(old["stages"]["publication"]["state"], "pending")
        self.assertEqual(observation["ci_runs"], [ci])
        self.assertTrue(any("--commit" in args and REVISION in args for args in self.reads))
        self.cloud = self.logs = []
        self.exact_ci = [dict(ci, status="completed", conclusion="success")]
        jobs = [dict(name=name, conclusion="success", steps=[]) for name in ("offline-checks", "public-replay")]
        jobs.append(dict(name="publish", conclusion="success", steps=[
            dict(name="Verify production files", conclusion="success", completedAt=FINISHED),
        ]))
        self.run_views["99", "1"] = {"metadata": dict(headSha=REVISION, attempt=1, jobs=jobs)}
        observation = self.observe({"sources": {"ci": STARTED}, "attempts": {"cloud_run:old:1": old}})
        self.assertEqual(observation["cloud"], [])
        self.assertTrue(observation["ci"])
        self.assertEqual(observation["ci_runs"][0]["jobs"], jobs)

    def test_failed_checks_recover_by_revision_after_both_runs_leave_recent_lists(self):
        self.cloud = [cloud_run("old")]
        self.logs = [cloud_log("old", 1, "snapshot", "passed", "snapshot_pushed", revision=REVISION)]
        self.ci = [workflow(99, event="push", headSha=REVISION, conclusion="failure")]
        self.run_views["99", "1"] = {"metadata": dict(headSha=REVISION, attempt=1, jobs=[
            dict(name="offline-checks", conclusion="failure")])}
        history = reconcile(None, self.observe(), NOW)
        item = history["attempts"]["cloud_run:old:1"]
        self.assertEqual(item["stages"]["publication"]["state"], "skipped")
        self.assertEqual(metrics(history, NOW)["ranges"]["7"]["publication"]["failed"], 1)

        self.cloud = self.logs = self.ci = []
        self.exact_ci = [workflow(99, attempt=2, event="push", headSha=REVISION)]
        jobs = [dict(name=name, conclusion="success") for name in ("offline-checks", "public-replay")]
        jobs.append(dict(name="publish", conclusion="success", steps=[
            dict(name="Verify production files", conclusion="success", completedAt=FINISHED)]))
        self.run_views["99", "2"] = {"metadata": dict(headSha=REVISION, attempt=2, jobs=jobs)}
        later = NOW + timedelta(minutes=15)
        history = reconcile(history, self.observe(history), later)
        publication = metrics(history, later)["ranges"]["7"]["publication"]
        self.assertEqual((publication["passed"], publication["failed"], publication["terminal"]), (1, 0, 1))

    def test_first_ci_run_can_appear_after_revision_leaves_recent_list(self):
        self.cloud = [cloud_run("old")]
        self.logs = [cloud_log("old", 1, "snapshot", "passed", "snapshot_pushed", revision=REVISION)]
        old = self.observe()["cloud"][0]
        self.assertIsNone(old["deploy_run"])
        self.cloud = self.logs = []
        self.exact_ci = [workflow(99, event="push", headSha=REVISION, status="queued", conclusion=None)]
        result = self.observe({"sources": {"ci": STARTED}, "attempts": {"cloud_run:old:1": old}})
        self.assertEqual(result["ci_runs"], self.exact_ci)


if __name__ == "__main__":
    unittest.main()
