from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from src.ingestion.monitor_model import build_model, validate_model
from src.ingestion.run_report import PUBLISHED_MODEL, finalize_report
from src.ingestion.sentiment_inference import update


CLOCK = datetime(2026, 12, 21, 1, tzinfo=timezone.utc)
REVISION = "1" * 40
NEW_REVISION = "2" * 40


def checkpoint(revision):
    return f"{PUBLISHED_MODEL}@{revision}"


def evidence(day_offset, positive, scored, *, revision=REVISION):
    return {"run": {}, "telemetry": {
        "classification": {"state": "passed", "finished_at": (CLOCK - timedelta(days=day_offset)).isoformat()},
        "model_output": {
            "checkpoint": checkpoint(revision), "scored": scored, "missing_scores": 0, "edited_scored": 0,
            "classes": {"Positive": positive, "Neutral": scored - positive, "Negative": 0},
            "score_sum": scored * 0.75, "score_buckets": [0] * 7 + [scored, 0, 0], "below_060": 0,
            "ticker_counts": {"AAPL": scored},
        },
    }}


def summarize(*rows):
    return build_model({"attempts": dict(enumerate(rows))}, CLOCK)


class ModelMonitoringTests(TestCase):
    def test_new_work_and_bucket_boundaries_are_recorded(self):
        scores = [0, 0.099, 0.1, 0.599, 0.6, 0.9, 1.0]
        new = {f"new{i}": {"title": "New", "summary": "", "affected_tickers": ["AAPL", "AAPL", "private"]}
               for i in range(len(scores))}
        article = {"title": "New", "summary": "", "affected_tickers": ["AAPL"]}
        previous = {"edited": dict(article, title="Old"),
                    "reused": dict(article, sentiment="Positive", sentiment_score=0.8)}
        articles = new | {"edited": dict(article), "reused": dict(article)}
        pending, edited = [], []
        model_id = checkpoint(REVISION)
        update(articles, previous, lambda texts: [{"label": "neutral", "score": score} for score in scores + [0.8]],
               model_id, pending_out=pending, edited_out=edited)
        report = {"schema_version": 2, "_new_ids": [*new, "reused"], "by_ticker": {"AAPL": {}}}
        final = finalize_report(report, articles, pending, raw_ids=set(articles), processed_ids=set(articles),
                                edited_ids=edited, inference_duration_s=1, model_checkpoint=model_id)
        output = final["model_output"]
        self.assertEqual(output["checkpoint"], model_id)
        self.assertEqual(output["scored"], 7)
        self.assertEqual(output["edited_scored"], 1)
        self.assertEqual(output["missing_scores"], 0)
        self.assertEqual(output["classes"], {"Positive": 0, "Neutral": 7, "Negative": 0})
        self.assertEqual(output["score_buckets"], [2, 1, 0, 0, 0, 1, 1, 0, 0, 2])
        self.assertEqual(output["below_060"], 4)
        self.assertEqual(output["ticker_counts"], {"AAPL": 7})
        self.assertAlmostEqual(output["score_sum"], sum(scores))

    def test_case_n_uses_pooled_same_revision_prior_days(self):
        baseline = [evidence(i, 20, 50) for i in range(1, 14)] + [evidence(28, 100, 550)]
        excluded = [evidence(29, 100, 100), evidence(1, 500, 500, revision=NEW_REVISION), evidence(-1, 100, 100)]
        model = summarize(*baseline, *excluded, evidence(0, 46, 100), evidence(0, 46, 100, revision=NEW_REVISION))
        self.assertEqual(model["day"], "2026-12-20")
        old, new = model["revisions"]
        self.assertEqual(old["state"], "review")
        self.assertEqual(old["baseline"], {"days": 14, "scored": 1200,
                                           "classes": {"Positive": 360, "Neutral": 840, "Negative": 0}})
        self.assertEqual(new["state"], "building_baseline")
        self.assertEqual(new["baseline"]["days"], 1)

    def test_inclusive_threshold_and_all_sample_minima(self):
        baseline = [evidence(i, 21, 70) for i in range(1, 14)] + [evidence(14, 27, 90)]
        cases = (
            (baseline, 45, 100, "review"),
            (baseline, 44, 100, "stable"),
            (baseline, 50, 99, "building_baseline"),
            (baseline[:-1] + [evidence(14, 26, 89)], 46, 100, "building_baseline"),
            (baseline[:-1] + [evidence(13, 27, 90)], 46, 100, "building_baseline"),
        )
        for prior, positive, scored, state in cases:
            with self.subTest(state=state, positive=positive, scored=scored):
                result = summarize(*prior, evidence(0, positive, scored))
                self.assertEqual(result["revisions"][0]["state"], state)

    def test_failed_attempt_missing_scores_do_not_enter_the_baseline(self):
        report = {"schema_version": 2, "_new_ids": ["1", "2"], "by_ticker": {"AAPL": {}}}
        final = finalize_report(report, {}, ["1", "2"], failure_reason="invalid_predictions",
                                finished_at=CLOCK.isoformat(), inference_duration_s=1,
                                model_checkpoint=checkpoint(REVISION))
        failed = {"run": {}, "stages": {"classification": {
            **final["classification"], "model_output": final["model_output"],
        }}}
        result = summarize(failed, evidence(1, 30, 100))["revisions"][0]
        self.assertEqual(result["state"], "building_baseline")
        self.assertEqual(result["missing_scores"], 2)
        self.assertEqual(result["scored"], 0)
        self.assertIsNone(result["mean_score"])
        self.assertEqual(result["baseline"]["scored"], 100)

    def test_legacy_local_preview_and_private_payloads(self):
        local = evidence(0, 30, 100)
        local["telemetry"]["model_output"]["checkpoint"] = "local-checkpoint"
        preview = evidence(0, 30, 100)
        preview["run"]["preview"] = True
        legacy = {"run": {}, "telemetry": {"sentiment_new": {"Positive": 30}}}
        self.assertIsNone(summarize(local, preview, legacy))

        valid = summarize(evidence(0, 30, 100))
        for field, value in (("revision", "my/private/checkpoint"), ("headline", "Private text"),
                             ("ticker_counts", {"secret": 1}), ("mean_score", True), ("below_060", 1)):
            with self.subTest(field=field):
                malformed = deepcopy(valid)
                malformed["revisions"][0][field] = value
                with self.assertRaises(ValueError):
                    validate_model(malformed)

    def test_same_day_recovery_and_repeated_failures_do_not_sum_missing_scores(self):
        def failed_row(minutes_ago, sequence, missing):
            finished = (CLOCK - timedelta(minutes=minutes_ago)).isoformat()
            return {"sequence": sequence, "run": {}, "stages": {"classification": {
                "state": "failed", "reason": "invalid_predictions", "finished_at": finished,
                "model_output": {
                    "checkpoint": checkpoint(REVISION), "scored": 0, "missing_scores": missing, "edited_scored": 0,
                    "classes": {"Positive": 0, "Neutral": 0, "Negative": 0}, "score_sum": 0,
                    "score_buckets": [0] * 10, "below_060": 0, "ticker_counts": {},
                },
            }}}

        def passed_row(minutes_ago, sequence, scored):
            row = evidence(0, scored // 2, scored)
            row["sequence"] = sequence
            row["telemetry"]["classification"]["finished_at"] = (CLOCK - timedelta(minutes=minutes_ago)).isoformat()
            return row

        # Failed batch followed later same day by recovery -> missing_scores == 0.
        recovered = summarize(failed_row(120, 1, 50), passed_row(30, 2, 50))["revisions"][0]
        self.assertEqual((recovered["scored"], recovered["missing_scores"]), (50, 0))

        # Multiple failed batches without recovery -> keep latest failed missing_scores.
        repeated = summarize(failed_row(120, 1, 50), failed_row(60, 2, 40), failed_row(30, 3, 55))["revisions"][0]
        self.assertEqual((repeated["scored"], repeated["missing_scores"]), (0, 55))

        # Passed batch followed later same day by a newer failed batch -> keep both.
        regressed = summarize(passed_row(120, 1, 50), failed_row(30, 2, 12))["revisions"][0]
        self.assertEqual((regressed["scored"], regressed["missing_scores"]), (50, 12))

    def test_edit_only_success_does_not_clear_missing_new_predictions(self):
        model_id = checkpoint(REVISION)
        failed = finalize_report(
            {"schema_version": 2, "_new_ids": ["a", "b"]}, {}, ["a", "b"],
            failure_reason="inference_failed", finished_at=(CLOCK - timedelta(hours=1)).isoformat(),
            inference_duration_s=1, model_checkpoint=model_id,
        )
        failure = {"run": {}, "stages": {"classification": {
            **failed["classification"], "model_output": failed["model_output"],
        }}}
        articles = {"edit": {"sentiment": "Neutral", "sentiment_score": 0.8, "sentiment_model": model_id}}
        edits = finalize_report(
            {"schema_version": 2, "_new_ids": []}, articles, ["edit"], edited_ids=["edit"],
            raw_ids=set(articles), processed_ids=set(articles), finished_at=(CLOCK - timedelta(minutes=30)).isoformat(),
            inference_duration_s=1, model_checkpoint=model_id,
        )
        edit_only = {"run": {}, "telemetry": edits}
        pending = summarize(failure, edit_only)["revisions"][0]
        self.assertEqual((pending["scored"], pending["edited_scored"], pending["missing_scores"]), (0, 1, 2))

        recovered = summarize(failure, edit_only, evidence(0, 1, 2))["revisions"][0]
        self.assertEqual((recovered["scored"], recovered["edited_scored"], recovered["missing_scores"]), (2, 1, 0))

    def test_failed_inference_with_only_edits_omits_model_output(self):
        report = {"schema_version": 2, "_new_ids": [], "by_ticker": {"AAPL": {}}}
        final = finalize_report(report, {}, ["edit1"], edited_ids=["edit1"], failure_reason="inference_failed",
                                finished_at=CLOCK.isoformat(), inference_duration_s=1,
                                model_checkpoint=checkpoint(REVISION))
        self.assertNotIn("model_output", final)
