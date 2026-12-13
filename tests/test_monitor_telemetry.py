import json
import sys
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from src.ingestion import sentiment_inference
from src.ingestion.run_report import (
    append_history,
    build_collection_report,
    execution_identity,
    finalize_report,
    format_markdown_summary,
    read_history,
    snapshot_baseline,
)
from src.ingestion.snapshot import write_json, write_snapshot


STARTED = "2026-12-12T23:31:00+00:00"
COLLECTED = "2026-12-12T23:33:00+00:00"
FINISHED = "2026-12-12T23:35:00+00:00"


def article(title, *, pub_date="2026-12-12", **fields):
    return {"title": title, "summary": "", "pubDate": pub_date, "affected_tickers": ["AAPL"], **fields}


def collection_report(before, articles, *, env=None, fetched=0):
    return build_collection_report(
        *snapshot_baseline(before),
        articles,
        tickers=["AAPL"],
        window_from=date(2026, 12, 12),
        window_to=date(2026, 12, 12),
        day_stats=[{"fetched": {"AAPL": fetched}}],
        api_stats={},
        started_at=STARTED,
        collection_finished_at=COLLECTED,
        duration_s=120,
        identity=execution_identity(env or {}),
    )


class MonitorTelemetryTests(TestCase):
    def test_separate_new_coverage_from_edited_inference_workload(self):
        before = {
            key: article("Original", sentiment="Neutral", sentiment_score=0.8)
            for key in ("edit1", "edit2")
        }
        articles = {key: article("Updated") for key in before}
        articles.update({key: article("New") for key in ("new1", "new2", "new3")})
        report = collection_report(before, articles, fetched=5)
        pending = []
        edited = []

        def classify(texts):
            self.assertEqual(texts, ["Updated. ", "Updated. ", "New. ", "New. ", "New. "])
            return [{"label": "positive", "score": 0.9} for _ in texts]

        sentiment_inference.update(articles, before, classify, "fixture", pending_out=pending, edited_out=edited)
        result = finalize_report(
            report, articles, pending, edited_ids=edited, inference_duration_s=120,
            inference_started_at=COLLECTED, finished_at=FINISHED,
            raw_ids=set(articles), processed_ids=set(articles),
        )

        self.assertEqual(result["schema_version"], 2)
        self.assertEqual(result["collection_finished_at"], COLLECTED)
        self.assertEqual(result["finished_at"], FINISHED)
        self.assertEqual(result["classification"]["state"], "passed")
        self.assertEqual(result["classification"]["new_scored"], 3)
        self.assertEqual(result["classification"]["edited_scored"], 2)
        self.assertTrue(result["classification"]["ids_match"])
        self.assertEqual(result["totals"]["classified"], 5)
        self.assertEqual(result["totals"]["edited_ids"], 2)
        self.assertEqual(result["sentiment_new"]["Positive"], 3)
        self.assertIn("valid predictions:** 3/3", format_markdown_summary(result))

    def test_weekend_with_successful_empty_response_skips_inference(self):
        report = collection_report({}, {})
        result = finalize_report(
            report, {}, [], inference_duration_s=0,
            raw_ids=set(), processed_ids=set(), finished_at=FINISHED,
        )
        self.assertTrue(result["by_ticker"]["AAPL"]["queried"])
        self.assertEqual(result["by_ticker"]["AAPL"]["fetched_rows"], 0)
        self.assertEqual(result["classification"]["state"], "skipped")
        self.assertEqual(result["classification"]["reason"], "no_text_to_score")
        self.assertEqual(result["classification"]["new_scored"], 0)
        self.assertEqual(result["sentiment_new"]["avg_score"], None)
        self.assertIn("No new articles", format_markdown_summary(result))
        self.assertEqual(result["anomalies"][0]["severity"], "info")

    def test_missing_invalid_and_nonfinite_scores_cannot_pass(self):
        for label, score in (
            ("invalid", 0.8), ("Neutral", None), ("Neutral", True),
            ("Neutral", -0.1), ("Neutral", 1.1), ("Neutral", float("nan")),
            ("Neutral", float("inf")),
        ):
            with self.subTest(label=label, score=score):
                articles = {"new": article("Headline", sentiment=label, sentiment_score=score)}
                result = finalize_report(
                    collection_report({}, articles, fetched=1), articles, ["new"],
                    inference_duration_s=1, raw_ids={"new"}, processed_ids={"new"}, finished_at=FINISHED,
                )
                self.assertEqual(result["classification"]["reason"], "invalid_predictions")
                self.assertEqual(result["classification"]["invalid_predictions"], 1)
                self.assertEqual(result["classification"]["new_scored"], 0)
                self.assertEqual(result["notable_headlines"], [])

    def test_unchanged_article_with_invalid_old_score_is_repaired_without_counting_edit(self):
        old = {"same": article("Same", sentiment="Neutral", sentiment_score=True)}
        articles = {"same": article("Same")}
        edited = []
        self.assertEqual(
            sentiment_inference.update(
                articles, old, lambda _: [{"label": "neutral", "score": 1}], "fixture", edited_out=edited,
            ),
            1,
        )
        self.assertEqual(edited, [])
        self.assertIs(type(articles["same"]["sentiment_score"]), int)

    def test_model_batch_is_validated_before_applying_predictions(self):
        articles = {"1": article("First"), "2": article("Second")}
        predictions = [{"label": "positive", "score": 0.9}, {"label": "neutral", "score": True}]
        with self.assertRaisesRegex(sentiment_inference.InvalidPredictions, "invalid sentiment label or score"):
            sentiment_inference.update(articles, {}, lambda _: predictions, "fixture")
        self.assertNotIn("sentiment", articles["1"])

    def test_legacy_history_and_exact_v2_attempts_are_retained(self):
        github = {"GITHUB_RUN_ID": "007", "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ATTEMPT": "1"}
        cloud = {"CLOUD_RUN_EXECUTION": "007", "CLOUD_RUN_TASK_ATTEMPT": "0",
                 "MONITOR_TRIGGER": "scheduled", "MONITOR_SCHEDULED_AT": "2026-12-12T23:30:00Z"}
        first = collection_report({}, {}, env=github)
        retry = collection_report({}, {}, env=dict(github, GITHUB_RUN_ATTEMPT="2"))
        other_source = collection_report({}, {}, env=cloud)
        with TemporaryDirectory() as directory:
            history = Path(directory) / "collection_runs.jsonl"
            append_history(history, {"schema_version": 1, "run_id": 7})
            append_history(history, first)
            append_history(history, retry)
            append_history(history, other_source)
            append_history(history, dict(retry, finished_at=FINISHED))
            records = read_history(history)

        self.assertEqual(len(records), 4)
        self.assertEqual(records[0], {"schema_version": 1, "run_id": 7})
        self.assertEqual((records[1]["source"], records[1]["execution_id"], records[1]["attempt"]),
                         ("github", "007", 1))
        self.assertEqual(records[1]["trigger"], "manual")
        self.assertEqual((records[2]["source"], records[2]["execution_id"], records[2]["attempt"]),
                         ("cloud_run", "007", 1))
        self.assertEqual(records[2]["scheduled_at"], "2026-12-12T23:30:00+00:00")
        self.assertEqual(records[3]["attempt"], 2)
        self.assertEqual(records[3]["finished_at"], FINISHED)
        self.assertIsNone(execution_identity({"CLOUD_RUN_EXECUTION": "provider"})["trigger"])

    def test_interrupted_inference_never_appends_unknown_history(self):
        with TemporaryDirectory() as directory:
            report = Path(directory) / "report.json"
            history = Path(directory) / "runs.jsonl"
            for interruption in (KeyboardInterrupt, SystemExit):
                write_json(report, collection_report({}, {}))
                with (
                    patch.object(sentiment_inference, "read_snapshot", side_effect=interruption),
                    patch.object(sys, "argv", ["inference", "--report", str(report), "--history", str(history)]),
                    self.assertRaises(interruption),
                ):
                    sentiment_inference.main()
                result = json.loads(report.read_text(encoding="utf-8"))
                self.assertEqual(result["classification"]["state"], "unknown")
                self.assertFalse(history.exists())

    def test_inference_entry_point_records_persisted_snapshot_mismatch(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            raw, processed = root / "raw.json", root / "processed.json"
            report, history = root / "report.json", root / "runs.jsonl"
            existing = {"1": article("Headline", pub_date="2026-05-01")}
            labeled = {"1": dict(existing["1"], sentiment="Neutral", sentiment_score=0.8)}
            stale = {"2": article("Older processed file", pub_date="2026-06-01")}
            write_snapshot(raw, existing)
            write_snapshot(processed, labeled | stale)
            write_json(report, collection_report(existing, existing))
            with (
                patch.object(sentiment_inference, "RAW", raw),
                patch.object(sentiment_inference, "OUTPUT", processed),
                patch.object(sys, "argv", ["sentiment_inference.py", "--report", str(report), "--history", str(history)]),
            ):
                with self.assertRaisesRegex(ValueError, "Raw and processed article IDs differ"):
                    sentiment_inference.main()

            result = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(result["classification"]["state"], "failed")
            self.assertEqual(result["classification"]["reason"], "snapshot_id_mismatch")
            self.assertFalse(result["classification"]["ids_match"])
            self.assertFalse(history.exists())
