from datetime import datetime
import unittest

from src.ingestion.monitor_metrics import metrics


def clock(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def attempt(day, revision="a", state="passed", *, invocation=True, verified_at=None):
    invoked = f"2026-12-{day:02}T23:30:00Z"
    collected = f"2026-12-{day:02}T23:35:00Z"
    recorded = f"2026-12-{day:02}T23:39:00Z"
    return {
        "source": "cloud_run", "invoked_at": invoked if invocation else None, "sequence": day,
        "health": "ok",
        "run": {"createdAt": invoked, "updatedAt": recorded, "status": "completed", "event": "schedule"},
        "stages": {
            "collection": {"state": "passed", "started_at": invoked, "finished_at": collected},
            "classification": {"state": "passed", "started_at": collected, "finished_at": recorded},
            "research": {"state": "skipped", "reason": "no_session_due"},
            "snapshot": {"state": "passed", "revision": revision * 40},
            "checks": {"state": "passed"},
            "publication": {"state": state, "finished_at": verified_at or f"2026-12-{day:02}T23:40:00Z"},
        },
        "telemetry": {
            "schema_version": 2, "collection_finished_at": collected,
            "totals": {"new_ids": 3, "linked_articles": 1, "linked_existing": 2, "edited_ids": 2,
                       "classified_new": 3, "classified": 5, "recovered_new": 1},
            "by_ticker": {
                "AAPL": {"queried": True, "fetched_rows": 250, "new_articles": 3, "capped_days": ["fixture"]},
                "MSFT": {"queried": True, "fetched_rows": 0, "new_articles": 0, "capped_days": []},
            },
        },
    }


class MonitorMetricsTests(unittest.TestCase):
    def test_case_i_known_miss_survives_manual_recovery(self):
        slots = {f"2026-12-{index:02}T23:30:00Z": {"state": state}
                 for index, state in enumerate(["passed", "passed", "passed", "missed", "unknown"], 1)}
        recovery = attempt(4)
        recovery["run"]["event"] = "workflow_dispatch"
        result = metrics({"slots": slots, "attempts": {"manual": recovery}}, clock("2026-12-05T23:59:00Z"))
        window = result["ranges"]["7"]
        self.assertEqual(window["scheduled"], {"elapsed": 5, "known": 4, "passed": 3, "failed": 0,
                                               "missed": 1, "overdue": 0, "deadline_missed": 0,
                                               "unknown": 1, "pending": 0, "rate": 0.75})
        self.assertEqual((window["coverage_start_date"], window["coverage_end_date"]),
                         ("2026-12-01", "2026-12-04"))
        self.assertEqual(window["publication"]["passed"], 1)

    def test_new_york_dates_keep_internal_gaps_and_ignore_a_future_slot(self):
        slots = {
            "2026-10-31T22:30:00+00:00": {"state": "passed"},
            "2026-11-02T23:30:00Z": {"state": "passed", "overdue": True},
            "2026-11-03T23:30:00Z": {"state": "overdue", "overdue": True},
            "2026-11-04T23:30:00Z": {"state": "failed"},
        }
        result = metrics({"slots": slots}, clock("2026-11-04T23:00:00Z"))
        self.assertEqual(len(result["daily"]), 90)
        window = result["ranges"]["7"]
        self.assertEqual(window["end_date"], "2026-11-04")
        self.assertEqual(window["scheduled"], {"elapsed": 4, "known": 3, "passed": 2, "failed": 0,
                                               "missed": 0, "overdue": 1, "deadline_missed": 2,
                                               "unknown": 1, "pending": 0, "rate": 2 / 3})
        self.assertIsNone(result["daily"][-1]["new_articles"])

    def test_revision_dedup_and_new_york_daily_archive_volume(self):
        origin = attempt(12, state="pending")
        # The collection runs through UTC midnight on December 13, still December 12 in New York.
        origin["telemetry"]["collection_finished_at"] = "2026-12-13T00:02:00Z"
        origin["stages"]["collection"]["finished_at"] = "2026-12-13T00:02:00Z"
        duplicate = attempt(13, state="passed")
        uncommitted = attempt(14, revision="b", state="unknown")
        uncommitted["stages"]["snapshot"] = {"state": "failed"}
        result = metrics({"attempts": {"duplicate": duplicate, "origin": origin, "failed": uncommitted}},
                         clock("2026-12-15T13:00:00Z"))
        days = {day["date"]: day for day in result["daily"]}
        self.assertEqual(days["2026-12-12"]["new_articles"], 3)
        self.assertEqual(days["2026-12-12"]["linked_articles"], 1)
        self.assertEqual(days["2026-12-12"]["edited_articles"], 2)
        self.assertIsNone(days["2026-12-13"]["new_articles"])
        self.assertIsNone(days["2026-12-14"]["new_articles"])
        window = result["ranges"]["30"]
        self.assertEqual(window["classification"], {"new_articles": 3, "scored_articles": 3, "rate": 1})
        self.assertEqual(window["publication"], {"passed": 1, "failed": 0, "pending": 0, "unknown": 0,
                                                  "skipped": 0, "terminal": 1, "rate": 1})

    def test_pending_unknown_and_skipped_stay_out_of_publication_rate(self):
        passed = attempt(9)
        failed = attempt(10, revision="b", state="skipped")
        failed["stages"]["checks"] = {"state": "failed"}
        pending = attempt(11, revision="c", state="running")
        unknown = attempt(12, revision="d", state="unknown")
        unchanged = attempt(13, state="skipped")
        unchanged["stages"]["snapshot"] = {"state": "skipped", "reason": "snapshot_unchanged"}
        unchanged["telemetry"]["totals"] = {"new_ids": 0, "linked_existing": 0, "edited_ids": 0}
        preview = attempt(14, revision="e")
        preview["run"]["preview"] = True
        runs = dict(enumerate((passed, failed, pending, unknown, unchanged, preview)))
        result = metrics({"attempts": runs}, clock("2026-12-15T12:00:00Z"))
        self.assertEqual(result["ranges"]["7"]["publication"], {
            "passed": 1, "failed": 1, "pending": 1, "unknown": 1, "skipped": 1, "terminal": 2, "rate": 0.5,
        })
        self.assertEqual(result["daily"][-3]["new_articles"], 0)
        self.assertIsNone(result["daily"][-2]["new_articles"])

    def test_durations_ticker_queries_and_freshness_have_separate_samples(self):
        items = {"complete": attempt(11), "slow": attempt(12, revision="b", verified_at="2026-12-12T23:50:00Z"),
                 "missing_invocation": attempt(13, revision="c", invocation=False)}
        items["slow"]["stages"]["research"] = {"state": "passed", "started_at": "2026-12-12T23:39:00Z",
                                              "finished_at": "2026-12-12T23:40:00Z"}
        baseline = {"revision": "c" * 40, "collection_finished_at": "2026-12-13T23:35:00Z",
                    "published_at": "2026-12-13T23:40:00Z", "unchanged_checked_at": "2026-12-14T23:55:00Z",
                    "latest_article_at": "2026-12-14T06:05:00+07:00"}
        result = metrics({"attempts": items, "last_verified": baseline}, clock("2026-12-15T00:00:00Z"))
        window = result["ranges"]["7"]
        self.assertEqual(window["ticker"], {"configured": 6, "queried": 6, "zero_fetched": 3,
                                           "zero_new": 3, "capped": 3, "recovered_articles": 3})
        self.assertEqual(window["durations"], {
            "collection": {"samples": 3, "median_s": 300, "p95_s": 300},
            "inference": {"samples": 3, "median_s": 240, "p95_s": 240},
            "research": {"samples": 1, "median_s": 60, "p95_s": 60},
            "execution": {"samples": 3, "median_s": 540, "p95_s": 540},
            "end_to_end": {"samples": 2, "median_s": 900, "p95_s": 1200},
        })
        self.assertEqual(window["freshness"], {"age_s": 300, "latest_article_at": "2026-12-13T23:05:00Z"})

    def test_legacy_volume_preserves_unobserved_edit_and_classification_metrics(self):
        item = attempt(12)
        item["stages"]["collection"] = {"state": "passed"}
        item["telemetry"] = {"schema_version": 1, "started_at": "2026-12-13T06:31:00+07:00",
                             "finished_at": "2026-12-13T06:35:00+07:00", "durations_s": {"collect": 60},
                             "totals": {"new_ids": 2, "linked_existing": 3, "classified": 5}}
        result = metrics({"attempts": {"legacy": item}}, clock("2026-12-13T12:00:00Z"))
        self.assertEqual(result["daily"][-2]["new_articles"], 2)
        self.assertIsNone(result["daily"][-2]["linked_articles"])
        self.assertIsNone(result["daily"][-2]["edited_articles"])
        self.assertEqual(result["ranges"]["7"]["classification"], {
            "new_articles": 2, "scored_articles": None, "rate": None,
        })

    def test_no_eligible_observations_and_a_pending_slot(self):
        result = metrics({"slots": {"2026-12-12T23:30:00Z": {"state": "pending"}}},
                         clock("2026-12-12T23:33:00Z"))
        seven = result["ranges"]["7"]
        self.assertEqual(seven["scheduled"]["pending"], 1)
        self.assertIsNone(seven["scheduled"]["rate"])
        self.assertIsNone(seven["publication"]["rate"])
        self.assertIsNone(seven["classification"]["new_articles"])
        self.assertEqual(result["daily"][-1]["latency"], {"samples": 0, "median_s": None, "p95_s": None})


if __name__ == "__main__":
    unittest.main()
