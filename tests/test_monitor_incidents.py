"""Replay incident evidence and desktop notification transitions without sending toasts."""

import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from src.ingestion.monitor_export import encode_snapshot
from src.ingestion.monitor_incidents import validate_incidents
from src.ingestion.monitor_observer import run_check
from test_monitor_history import NOW, attempt, check, ci
from test_monitor_observer import Object


DESKTOP = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/finnhub_monitor.pyw"))


def publication_failure():
    failed = dict(ci(), conclusion="failure")
    failed["jobs"][-1]["steps"][0]["conclusion"] = "failure"
    return failed


def publication_retry(completed="2026-12-12T23:49:50Z"):
    retry = dict(ci(), attempt=2)
    retry["jobs"][-1]["steps"][0]["completedAt"] = completed
    return retry


class IncidentTests(TestCase):
    def setUp(self):
        self.private, self.public = Object(), Object()

    def observe(self, now=NOW, **kwargs):
        return run_check(self.private, self.public, lambda _: check(now, **kwargs), lambda: now, publish=True)

    def test_o_publication_failure_repeated_then_verified_retry_and_restart(self):
        pending = dict(ci(), status="queued", conclusion=None, jobs=[])
        baseline = self.observe(ci_runs=[pending])
        self.assertEqual(baseline["health"], "running")
        self.assertEqual(baseline["incidents"], [])
        self.assertEqual(DESKTOP["collection_completion"](
            {"run": {"event": "schedule"}, "stages": baseline["stages"]}, {}), "Awaiting publication")
        snapshots = [baseline]
        for minute in (47, 48, 49):
            failed = self.observe(f"2026-12-12T23:{minute}:00Z", ci_runs=[publication_failure()])
            snapshots.append(failed)
            self.assertEqual(failed["health"], "failed")
            self.assertIsNone(failed["last_verified"]["published_at"])
            incident, = failed["incidents"]
            self.assertEqual((incident["stage"], incident["reason"]), ("publication", "publication_failed"))
            self.assertEqual(incident["detected_at"], "2026-12-12T23:47:00Z")
            self.assertEqual(incident["last_observed_at"], failed["observed_at"])
            self.assertIsNone(incident["recovered_at"])
        recovered = self.observe("2026-12-12T23:50:00Z", ci_runs=[publication_retry()])
        self.assertEqual(recovered["health"], "operational")
        incident, = recovered["incidents"]
        self.assertEqual(incident["recovered_at"], recovered["observed_at"])
        self.assertEqual(incident["last_observed_at"], snapshots[-1]["observed_at"])
        review, = self.private.data["incident_monitor"]["review"].values()
        self.assertEqual((review["checks"], review["opened"], review["recovered"]), (5, 1, 1))

        with TemporaryDirectory() as folder:
            path = Path(folder) / "incident-transitions.json"
            send = Mock()
            observe = DESKTOP["observe_incident_transitions"]
            for snapshot in [*snapshots, recovered]:
                observe(encode_snapshot(snapshot), snapshot["observed_at"], path=path, enabled=True, notify=send)
                # Re-import the desktop monitor between checks. The ledger belongs to disk.
                observe = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                             "tools/finnhub_monitor.pyw"))["observe_incident_transitions"]
            observe(encode_snapshot(recovered), recovered["observed_at"], path=path, enabled=True, notify=send)
            self.assertEqual([call.args[0] for call in send.call_args_list],
                             ["Finnhub incident opened", "Finnhub incident recovered"])
            entries = json.loads(path.read_text(encoding="utf-8"))["transitions"].values()
            self.assertEqual([entry["disposition"] for entry in entries], ["delivery_attempted"] * 2)

    def test_source_loss_and_gap_are_independent_of_downstream_failure(self):
        failed = self.observe(ci_runs=[publication_failure()])
        missing = self.observe("2026-12-12T23:47:00Z", ci=None, ci_runs=[])
        self.assertEqual({row["reason"] for row in missing["incidents"]},
                         {"publication_failed", "monitor_source_unavailable"})
        resumed = self.observe("2026-12-13T00:19:00Z", ci_runs=[publication_failure()])
        by_reason = {row["reason"]: row for row in resumed["incidents"]}
        self.assertEqual(by_reason["observer_observation_gap"]["detected_at"], missing["expires_at"])
        self.assertEqual(by_reason["observer_observation_gap"]["recovered_at"], resumed["observed_at"])
        self.assertEqual(by_reason["monitor_source_unavailable"]["recovered_at"], resumed["observed_at"])
        self.assertEqual(by_reason["publication_failed"]["detected_at"], failed["observed_at"])
        self.assertIsNone(by_reason["publication_failed"]["recovered_at"])

    def test_operational_bootstrap_does_not_open_a_historical_failed_stage(self):
        earlier = attempt("prior", day="2026-12-11", conclusion="failure", revision="b" * 40)
        earlier["extra"]["events"]["classification"] = {"state": "failed", "reason": "inference_failed"}
        baseline = self.observe(cloud=[earlier, attempt()])
        self.assertEqual(baseline["health"], "operational")
        self.assertEqual(baseline["incidents"], [])

    def test_overdue_scheduled_execution_is_attributed_to_its_slot(self):
        manual_revision = "b" * 40
        manual = attempt("manual", event="workflow_dispatch", revision=manual_revision,
                         collected_at="2026-12-12T23:38:00Z", createdAt="2026-12-12T23:35:00Z",
                         updatedAt="2026-12-12T23:40:00Z")
        current = attempt("scheduled", status="in_progress", conclusion=None, updatedAt=None)
        manual_ci = dict(ci(), databaseId="21", headSha=manual_revision, createdAt="2026-12-12T23:40:00Z")
        overdue = self.observe("2026-12-13T00:16:00Z", cloud=[current], github=[manual], ci_runs=[manual_ci])
        incident, = overdue["incidents"]
        self.assertEqual(incident["reason"], "refresh_overdue")
        self.assertEqual(incident["scheduled_at"], "2026-12-12T23:30:00Z")
        self.assertIsNone(incident["recovered_at"])
        finished = attempt("scheduled", updatedAt="2026-12-13T00:17:00Z",
                           collected_at="2026-12-13T00:16:30Z")
        latest_ci = publication_retry(completed="2026-12-13T00:20:00Z")
        recovered = self.observe("2026-12-13T00:21:00Z", cloud=[finished], github=[manual],
                                 ci_runs=[latest_ci, manual_ci])
        incident, = recovered["incidents"]
        self.assertEqual(incident["recovered_at"], recovered["observed_at"])
        self.assertTrue(recovered["history"]["slots"][0]["overdue"])

    def test_desktop_observation_mode_and_disabled_preference(self):
        starting = self.observe()
        next_check = "2026-12-12T23:47:00Z"
        paused_scheduler = dict(check(next_check)["scheduler"], state="PAUSED")
        incident = self.observe(next_check, scheduler=paused_scheduler)
        last_check = "2026-12-12T23:48:00Z"
        recovery = self.observe(last_check)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "incident-transitions.json"
            observe = DESKTOP["observe_incident_transitions"]
            observe(encode_snapshot(starting), NOW, path=path, enabled=True)
            observe(encode_snapshot(incident), next_check, path=path, enabled=True)
            send = Mock()
            observe(encode_snapshot(recovery), last_check, path=path, enabled=False, notify=send)
            send.assert_not_called()
            entries = json.loads(path.read_text(encoding="utf-8"))["transitions"].values()
            self.assertEqual([entry["disposition"] for entry in entries], ["observed", "preference_disabled"])

    def test_public_validator_parses_fractional_timestamps_and_rejects_private_fields(self):
        row = {"stage": "monitoring", "reason": "monitor_source_unavailable", "scheduled_at": None,
               "detected_at": "2026-12-12T23:47:00Z", "last_observed_at": "2026-12-12T23:47:00Z",
               "recovered_at": "2026-12-12T23:47:00.100000Z"}
        later = dict(row, detected_at="2026-12-12T23:47:00.500000Z",
                     last_observed_at="2026-12-12T23:47:00.500000Z", recovered_at=None)
        validate_incidents([later, row], "2026-12-12T23:47:00.600000Z")
        for bad in ([row, later], [dict(row, raw="private error")],
                    [dict(row, reason="private error")], [dict(row, recovered_at=NOW)]):
            with self.assertRaises(ValueError):
                validate_incidents(bad)

    def test_verified_healthy_skips_recover_stage_incidents_while_unverified_or_no_session_do_not(self):
        failed = attempt("failed-stages", day="2026-12-12", conclusion="failure", revision="b" * 40)
        failed["extra"]["events"].update({
            "classification": {"state": "failed", "reason": "inference_failed"},
            "research": {"state": "failed", "reason": "missing_research_coverage"},
            "snapshot": {"state": "failed", "reason": "snapshot_failed"},
        })
        opened = self.observe(cloud=[failed])
        self.assertEqual({(row["stage"], row["reason"]) for row in opened["incidents"]}, {
            ("classification", "inference_failed"),
            ("research", "missing_research_coverage"),
            ("snapshot", "snapshot_failed"),
        })

        # Unverified snapshot_unchanged (no baseline) must not clear open incidents.
        unverified_skip = attempt("unverified-skip", day="2026-12-12", createdAt="2026-12-12T23:46:10Z",
                                  updatedAt="2026-12-12T23:46:50Z", collected_at="2026-12-12T23:46:40Z",
                                  revision="b" * 40)
        unverified_skip["extra"]["events"].update({
            "classification": {"state": "skipped", "reason": "no_text_to_score"},
            "research": {"state": "skipped", "reason": "research_current"},
            "snapshot": {"state": "skipped", "reason": "snapshot_unchanged", "base_revision": "c" * 40},
        })
        still_open = self.observe("2026-12-12T23:47:00Z", cloud=[failed, unverified_skip])
        self.assertTrue(all(row["recovered_at"] is None for row in still_open["incidents"]))

        # A verified run with no_session_due recovers classification/snapshot but not research.
        baseline_rev = "d" * 40
        verified_base = attempt("verified-base", day="2026-12-11", createdAt="2026-12-11T23:31:00Z",
                                updatedAt="2026-12-11T23:35:00Z", collected_at="2026-12-11T23:34:00Z",
                                revision=baseline_rev)
        base_ci = dict(ci(), databaseId="22", headSha=baseline_rev, createdAt="2026-12-11T23:35:00Z")
        base_ci["jobs"][-1]["steps"][0]["completedAt"] = "2026-12-11T23:40:00Z"
        no_session_skip = attempt("no-session-skip", day="2026-12-12", createdAt="2026-12-12T23:47:10Z",
                                  updatedAt="2026-12-12T23:47:50Z", collected_at="2026-12-12T23:47:40Z",
                                  revision=baseline_rev)
        no_session_skip["extra"]["events"].update({
            "classification": {"state": "skipped", "reason": "no_text_to_score"},
            "research": {"state": "skipped", "reason": "no_session_due"},
            "snapshot": {"state": "skipped", "reason": "snapshot_unchanged", "base_revision": baseline_rev},
        })
        partial = self.observe("2026-12-12T23:48:00Z", cloud=[failed, verified_base, no_session_skip],
                               ci_runs=[base_ci])
        by_stage = {row["stage"]: row for row in partial["incidents"]}
        self.assertEqual(by_stage["classification"]["recovered_at"], partial["observed_at"])
        self.assertEqual(by_stage["snapshot"]["recovered_at"], partial["observed_at"])
        self.assertIsNone(by_stage["research"]["recovered_at"])

        # Verified research_current clears the remaining research incident.
        current_skip = dict(no_session_skip)
        current_skip["run"] = dict(no_session_skip["run"], databaseId="current-skip",
                                   createdAt="2026-12-12T23:48:10Z", updatedAt="2026-12-12T23:48:50Z")
        current_skip["extra"] = dict(
            no_session_skip["extra"],
            started_at="2026-12-12T23:48:10Z",
            finished_at="2026-12-12T23:48:50Z",
            collected_at="2026-12-12T23:48:40Z",
            events={
                **no_session_skip["extra"]["events"],
                "research": {"state": "skipped", "reason": "research_current"},
            },
        )
        recovered = self.observe("2026-12-12T23:49:00Z", cloud=[failed, verified_base, no_session_skip, current_skip],
                                 ci_runs=[base_ci])
        by_stage = {row["stage"]: row for row in recovered["incidents"]}
        self.assertEqual(by_stage["classification"]["recovered_at"], partial["observed_at"])
        self.assertEqual(by_stage["snapshot"]["recovered_at"], partial["observed_at"])
        self.assertEqual(by_stage["research"]["recovered_at"], recovered["observed_at"])
