import unittest
from unittest.mock import patch

from src.ingestion.monitor_health import (
    PIPELINE_STAGES,
    evaluate_health,
    evaluate_scheduler,
    expected_slots,
    observation_expires_at,
)


def stages(**overrides):
    result = {name: {"state": "passed", "reason": f"{name} verified"} for name in PIPELINE_STAGES}
    result.update(overrides)
    return result


def scheduler_observation(observed_at, **overrides):
    return {
        "state": "ENABLED",
        "schedule": "30 18 * * *",
        "time_zone": "America/New_York",
        "observed_at": observed_at,
        **overrides,
    }


class MonitorScheduleTests(unittest.TestCase):
    def test_invocation_success_requires_current_execution_evidence(self):
        now = "2026-12-05T23:41:00Z"
        observation = scheduler_observation(now, last_attempt_at="2026-12-05T23:30:00Z", invocation_failed=False)
        for executions, checked in [(None, now), ([], "2026-12-04T23:31:00Z")]:
            scheduler = evaluate_scheduler(now, observation, executions, executions_observed_at=checked)
            self.assertFalse(scheduler["evidence_available"])
            self.assertEqual(scheduler["state"], "unknown")

    def test_next_expected_slot_in_vietnam_in_winter_and_summer(self):
        for now, expected in (
            ("2026-01-10T21:00:00Z", "2026-01-11T06:30:00+07:00"),
            ("2026-07-04T21:00:00Z", "2026-07-05T05:30:00+07:00"),
        ):
            with self.subTest(now=now):
                next_slot = expected_slots(now)["next_due_vietnam"]
                self.assertEqual(next_slot.isoformat(), expected)
                self.assertEqual(next_slot.tzname(), "ICT")

    def test_windows_without_tzdata_handles_both_dst_transitions(self):
        with patch("zoneinfo.ZoneInfo", side_effect=RuntimeError("no tzdata")):
            spring = expected_slots("2026-03-08T12:00:00Z")
            fall = expected_slots("2026-11-01T12:00:00Z")
        self.assertEqual(spring["latest_due_at"].isoformat(), "2026-03-07T23:30:00+00:00")
        self.assertEqual(spring["next_due_vietnam"].isoformat(), "2026-03-09T05:30:00+07:00")
        self.assertEqual(fall["latest_due_at"].isoformat(), "2026-10-31T22:30:00+00:00")
        self.assertEqual(fall["next_due_vietnam"].isoformat(), "2026-11-02T06:30:00+07:00")

    def test_paused_scheduler_fails_immediately_and_preserves_next_expected_slot(self):
        now = "2026-12-05T20:00:00Z"
        observed = scheduler_observation(now, state="PAUSED")
        yesterday = [{"trigger": "scheduled", "started_at": "2026-12-04T23:31:00Z"}]
        scheduler = evaluate_scheduler(now, observed, yesterday, executions_observed_at=now)
        baseline = {"collection_finished_at": "2026-12-04T23:35:00Z"}
        result = evaluate_health(now, stages(), scheduler=scheduler, observed_at=now, last_verified=baseline)

        self.assertEqual(scheduler["next_due_at"].isoformat(), "2026-12-05T23:30:00+00:00")
        self.assertEqual(baseline["collection_finished_at"], "2026-12-04T23:35:00Z")
        self.assertEqual(result, {"state": "failed", "reasons": ["Scheduler is paused"]})

    def test_grace_period_and_confirmed_invocation_error(self):
        now = "2026-12-05T23:35:00Z"
        baseline = {"collection_finished_at": "2026-12-04T23:35:00Z"}
        awaiting = evaluate_scheduler(now, scheduler_observation(now), [], executions_observed_at=now)
        result = evaluate_health(now, stages(), scheduler=awaiting, observed_at=now, last_verified=baseline)
        self.assertEqual(result, {"state": "running", "reasons": ["Awaiting scheduled start"]})

        observation = scheduler_observation(now, last_attempt_at="2026-12-05T23:30:00Z", invocation_failed=True)
        failed = evaluate_scheduler(now, observation)
        result = evaluate_health(now, stages(), scheduler=failed, observed_at=now, last_verified=baseline)
        self.assertEqual(result["state"], "failed")
        self.assertIn("Scheduler invocation failed", result["reasons"])

    def test_failed_scheduler_read_keeps_previous_successful_check_time(self):
        now = "2026-12-05T23:40:00Z"
        checked = "2026-12-05T23:35:00Z"
        scheduler = evaluate_scheduler(now, scheduler_observation(checked, read_failed=True),
                                       [], executions_observed_at=now)
        self.assertEqual(scheduler["observed_at"].isoformat(), "2026-12-05T23:35:00+00:00")
        self.assertEqual(scheduler["state"], "unknown")
        self.assertFalse(scheduler["evidence_available"])

    def test_only_a_current_listing_after_grace_establishes_miss(self):
        now = "2026-12-05T23:45:00Z"
        observation = scheduler_observation(now)
        older = evaluate_scheduler(now, observation, [], executions_observed_at="2026-12-05T23:44:00Z")
        missing = evaluate_scheduler(now, observation)
        invalid = evaluate_scheduler(now, observation, [{"trigger": "scheduled"}], executions_observed_at=now)
        for result in (older, missing, invalid):
            self.assertFalse(result["missed"])
            self.assertFalse(result["evidence_available"])

        manual_runs = [{"trigger": "manual", "started_at": "2026-12-05T23:33:00Z"}]
        missed = evaluate_scheduler(now, observation, manual_runs, executions_observed_at=now)
        health = evaluate_health(now, stages(), scheduler=missed, observed_at=now,
                                 last_verified={"collection_finished_at": "2026-12-05T23:38:00Z"})
        self.assertTrue(missed["missed"])
        self.assertEqual(health, {"state": "stale", "reasons": ["Scheduled start was missed"]})

    def test_late_start_and_mismatched_schedule_survive_verification(self):
        now = "2026-12-05T23:55:00Z"
        runs = [{"trigger": "scheduled", "started_at": "2026-12-05T23:47:00Z"}]
        scheduler = evaluate_scheduler(now, scheduler_observation(now, schedule="32 18 * * *"),
                                       runs, executions_observed_at=now)
        baseline = {"collection_finished_at": "2026-12-05T23:49:00Z"}
        self.assertTrue(scheduler["late"])
        self.assertFalse(scheduler["missed"])
        self.assertEqual(scheduler["slot_state"], "running")
        result = evaluate_health(now, stages(), scheduler=scheduler, observed_at=now, last_verified=baseline)
        self.assertEqual(result, {"state": "degraded", "reasons": [
            "Scheduler schedule or time zone differs from the expected cadence",
            "Scheduled refresh started late",
        ]})


class MonitorHealthTests(unittest.TestCase):
    def test_queued_checks_then_failed_verification(self):
        now = "2026-12-05T23:55:00Z"
        attempt = {"trigger": "scheduled", "started_at": "2026-12-05T23:31:00Z"}
        baseline = {"collection_finished_at": "2026-12-04T23:35:00Z"}
        active = stages(checks={"state": "pending", "reason": "Checks are queued"},
                        publication={"state": "pending", "reason": "Waiting for checks"})
        failed = stages(publication={"state": "failed", "reason": "Production file verification failed"})
        self.assertEqual(evaluate_health(now, active, latest_attempt=attempt, observed_at=now,
                                         last_verified=baseline)["state"], "running")
        self.assertEqual(evaluate_health(now, failed, latest_attempt=attempt, observed_at=now,
                                         last_verified=baseline), {"state": "failed", "reasons": [
                                             "Production file verification failed",
                                         ]})

    def test_weekend_verified_skips_with_explicit_unchanged_check(self):
        now = "2026-12-06T23:40:00Z"
        sunday = stages(classification={"state": "skipped", "reason": "No text to score"},
                        research={"state": "skipped", "reason": "No exchange session was due"},
                        snapshot={"state": "skipped", "reason": "No publishable data changed"},
                        checks={"state": "skipped", "reason": "Verified unchanged"},
                        publication={"state": "skipped", "reason": "Verified unchanged"})
        baseline = {"collection_finished_at": "2026-12-04T23:35:00Z",
                    "unchanged_checked_at": "2026-12-06T23:37:00Z"}
        result = evaluate_health(now, sunday, observed_at=now, last_verified=baseline)
        self.assertEqual(result, {"state": "operational", "reasons": []})

        sunday["publication"].pop("reason")
        self.assertEqual(evaluate_health(now, sunday, observed_at=now, last_verified=baseline)["state"], "unknown")

    def test_overdue_attempt_and_old_data_keep_the_active_stage_visible(self):
        now = "2026-12-06T00:15:00Z"
        attempt = {"trigger": "scheduled", "started_at": "2026-12-05T23:47:00Z"}
        active = stages(checks={"state": "pending", "reason": "Checks are queued"})
        baseline = {"collection_finished_at": "2026-12-04T22:14:00Z"}
        result = evaluate_health(now, active, latest_attempt=attempt, observed_at=now, last_verified=baseline)
        self.assertEqual(result, {"state": "stale", "reasons": [
            "Refresh exceeded its 45-minute deadline",
            "Verified data is more than 26 hours old",
            "Checks are queued",
        ]})

    def test_unresolved_failure_takes_priority_during_recovery(self):
        now = "2026-12-05T23:40:00Z"
        active = stages(publication={"state": "pending", "reason": "Waiting for production verification"})
        result = evaluate_health(now, active, observed_at=now, unresolved_failure=True)
        self.assertEqual(result["state"], "failed")
        self.assertIn("Waiting for production verification", result["reasons"])
        self.assertEqual(evaluate_health(now, active, observed_at=now)["state"], "running")
        self.assertEqual(evaluate_health(now, stages(), observed_at=now)["state"], "unknown")

    def test_expiry_follows_the_interval_after_the_evening_check(self):
        for local, expiry in (("19:45:30", "01:15:30"), ("20:00:00", "03:00:00"),
                              ("20:00:30", "03:00:30"), ("20:01:00", "03:01:00")):
            with self.subTest(local=local):
                observed = f"2026-12-12T{local}-05:00"
                self.assertEqual(observation_expires_at(observed).isoformat(), f"2026-12-13T{expiry}+00:00")

    def test_expiry_and_failed_request_override_prior_health(self):
        observed_at = "2026-12-05T23:00:00Z"
        self.assertEqual(observation_expires_at(observed_at).isoformat(), "2026-12-05T23:45:00+00:00")
        failed = stages(publication={"state": "failed", "reason": "Production file verification failed"})
        now = "2026-12-05T23:45:00Z"
        result = evaluate_health(now, failed, observed_at=observed_at, request_failed=True)
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(result["reasons"][:2], ["Latest monitoring request failed", "Monitoring snapshot has expired"])
        self.assertIn("Production file verification failed", result["reasons"])

    def test_scheduled_slot_state_reconciles_with_verified_manual_recovery(self):
        now = "2026-12-05T23:40:00Z"
        baseline = {"collection_finished_at": "2026-12-05T23:38:00Z"}
        started = evaluate_scheduler(
            now, scheduler_observation(now, last_attempt_at="2026-12-05T23:30:00Z", invocation_failed=False),
            [{"trigger": "scheduled", "started_at": "2026-12-05T23:30:30Z"}], executions_observed_at=now,
        )
        awaiting = evaluate_scheduler(now, scheduler_observation(now), [], executions_observed_at=now)
        for slot_state, scheduler, expected_state, expected_reason in (
            ("pending", awaiting, "running", "Awaiting scheduled start"),
            ("pending", started, "running", "Refresh is active"),
            ("overdue", started, "stale", "Refresh exceeded its 45-minute deadline"),
            ("unknown", started, "unknown", "Execution outcome unavailable"),
            ("missed", started, "stale", "Scheduled start was missed"),
        ):
            with self.subTest(slot_state=slot_state, awaiting=scheduler["awaiting_start"]):
                result = evaluate_health(now, stages(), scheduler=scheduler, observed_at=now,
                                         last_verified=baseline, scheduled_slot_state=slot_state)
                self.assertEqual(result, {"state": expected_state, "reasons": [expected_reason]})

    def test_summarize_keeps_collection_and_research_warnings_together(self):
        from src.ingestion.monitor_summary import CLOUD, summarize

        now = "2026-12-29T00:00:00Z"
        latest = {
            "run": {
                "event": "scheduled",
                "createdAt": "2026-12-28T23:30:30Z",
                "status": "completed",
                "conclusion": "success",
            },
            "scheduled_at": "2026-12-28T23:30:00Z",
            "health": "warn",
            "warn_count": 1,
            "stages": stages(
                research={"state": "passed", "reason": "research_provider_warning"},
                publication={"state": "passed", "reason": "Production files verified"},
            ),
            "telemetry": {
                "schema_version": 2,
                "collection_finished_at": "2026-12-28T23:33:28Z",
            },
        }
        data = {
            "merged": [latest],
            "checked": now,
            "scheduler": scheduler_observation(now, last_attempt_at="2026-12-28T23:30:00Z", invocation_failed=False),
            "executions_observed_at": now,
            "last_verified": {
                "revision": "c" * 40,
                "collection_finished_at": "2026-12-28T23:33:28Z",
                "published_at": "2026-12-28T23:48:47Z",
            },
            "runs": [{"event": "scheduled", "createdAt": "2026-12-28T23:30:30Z", "scheduled_at": "2026-12-28T23:30:00Z"}],
        }
        summary, _, _ = summarize(data, CLOUD, now)
        self.assertEqual(summary["state"], "degraded")
        self.assertIn("1 collection warnings", summary["reasons"])
        self.assertIn("Research completed with warnings", summary["reasons"])


if __name__ == "__main__":
    unittest.main()
