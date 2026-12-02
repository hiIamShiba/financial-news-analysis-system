import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from evaluation.reporting import build_report
from evaluation.reporting.markdown import render_markdown


def write_jsonl(path, rows):
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


class EvaluationMetricsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = Path(tmp.name)
        self.splits = directory / "splits.jsonl"
        self.predictions = directory / "predictions.jsonl"
        self.metadata = directory / "metadata.json"
        self.manifest = directory / "manifest.json"
        self.groups = {("tfidf", "en"), ("phobert", "vi")}
        self.manifest.write_text(json.dumps({
            "revision": "source-v1",
            "seed": 42,
            "data_origin": {
                "dataset": "fixture",
                "languages": {"en": "Source sentences.", "vi": "Translated sentences."},
            },
        }), encoding="utf-8")

        self.gold_rows = [
            {
                "pair_id": pair_id,
                "language": language,
                "label": label,
                "split": split,
                "text": text,
            }
            for pair_id, language, label, split, text in (
                ("1", "en", "negative", "test", "Shares dropped."),
                ("2", "en", "negative", "test", "Costs exceeded estimates."),
                ("3", "en", "neutral", "test", "Results are due on Tuesday."),
                ("4", "en", "positive", "test", "Shares rose."),
                ("4", "vi", "positive", "test", "Cổ phiếu tăng."),
                ("5", "en", "neutral", "train", "The deal was announced."),
            )
        ]
        self.prediction_rows = [
            {
                "pair_id": pair_id,
                "language": language,
                "model": model,
                "predicted_label": label,
                "latency_ms": latency,
            }
            for pair_id, language, model, label, latency in (
                ("4", "vi", "phobert", "neutral", 10),
                ("3", "en", "tfidf", "neutral", 3),
                ("2", "en", "tfidf", "neutral", 2),
                ("4", "en", "tfidf", "negative", 8),
                ("1", "en", "tfidf", "negative", 1),
            )
        ]
        self.metadata_rows = [
            {
                "model": model,
                "language": language,
                "revision": "model-v1",
                "hardware": "fixture CPU",
                "batch_size": 1,
                "timing_method": "Wall time",
                "held_out_eligible": True,
                "training_overlap_status": overlap,
            }
            for model, language, overlap in (
                ("tfidf", "en", "excluded_by_design"),
                ("phobert", "vi", "unknown"),
            )
        ]

    def report(self):
        write_jsonl(self.splits, self.gold_rows)
        write_jsonl(self.predictions, self.prediction_rows)
        self.metadata.write_text(json.dumps(self.metadata_rows), encoding="utf-8")
        return build_report(
            self.splits, self.manifest, [self.predictions], self.metadata, self.groups
        )

    def test_metrics_and_join_on_language(self):
        report = self.report()
        english, vietnamese = report["results"]
        self.assertEqual(english["sample_count"], 4)
        self.assertEqual(english["accuracy"], 0.5)
        self.assertAlmostEqual(english["macro_f1"], (0.5 + 2 / 3) / 3)
        self.assertEqual(english["per_class"]["negative"], {
            "precision": 0.5, "recall": 0.5, "f1": 0.5, "support": 2, "predicted_count": 2,
        })
        self.assertEqual(english["per_class"]["positive"]["precision"], 0.0)
        self.assertEqual(english["confusion"]["negative"]["neutral"], 1)
        self.assertEqual(english["latency_ms"], {"mean": 3.5, "median": 2.5, "p95": 8})
        self.assertEqual([error["pair_id"] for error in english["errors"]], ["2", "4"])
        self.assertEqual(vietnamese["sample_count"], 1)
        self.assertEqual(vietnamese["macro_f1"], 0.0)
        self.assertEqual(vietnamese["errors"][0]["text"], "Cổ phiếu tăng.")

    def test_unknown_overlap_forces_diagnostic_result(self):
        report = self.report()
        english, vietnamese = report["results"]
        self.assertTrue(english["held_out_eligible"])
        self.assertEqual(english["result_type"], "held-out")
        self.assertFalse(vietnamese["held_out_eligible"])
        self.assertEqual(vietnamese["result_type"], "diagnostic")
        markdown = render_markdown(report)
        self.assertIn("source-v1", markdown)
        self.assertIn("Translated sentences.", markdown)
        self.assertIn("Cổ phiếu tăng.", markdown)
        self.assertIn("## Diagnostic results", markdown)

    def test_missing_prediction_is_rejected(self):
        self.prediction_rows.pop()
        with self.assertRaisesRegex(ValueError, r"missing 1 predictions for tfidf/en: 1"):
            self.report()

    def test_missing_model_metadata_is_rejected(self):
        self.metadata_rows.pop()
        self.prediction_rows.pop(0)
        with self.assertRaisesRegex(ValueError, r"metadata mismatch.*phobert"):
            self.report()

    def test_duplicate_prediction_is_rejected(self):
        self.prediction_rows.append(self.prediction_rows[0].copy())
        with self.assertRaisesRegex(ValueError, "duplicate prediction"):
            self.report()

    def test_prediction_for_training_row_is_rejected(self):
        self.prediction_rows.append({**self.prediction_rows[-1], "pair_id": "5"})
        with self.assertRaisesRegex(ValueError, "unexpected prediction for non-test key"):
            self.report()

    def test_nonfinite_latency_is_rejected(self):
        self.prediction_rows[0]["latency_ms"] = float("nan")
        with self.assertRaisesRegex(ValueError, "invalid or missing latency_ms"):
            self.report()
