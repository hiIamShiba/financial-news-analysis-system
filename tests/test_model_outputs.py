import json
import math
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from evaluation.models import MODEL_LANGUAGES, run_predictions, write_parallel_example
from evaluation.models.runners import (
    LABELS,
    _held_out_eligibility,
    _predict_test,
    _sentiment_labels,
    decode_jsonl,
)


def _write_jsonl(path, rows):
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _parallel_rows():
    pairs = [
        ("loss", "The company recorded a loss", "Công ty ghi nhận khoản lỗ", "negative", "train"),
        ("office", "The company opened an office", "Công ty mở văn phòng", "neutral", "train"),
        ("profit", "The company reported a profit", "Công ty báo lãi", "positive", "train"),
        (
            "validation", "The company elected a director", "Công ty bầu giám đốc",
            "neutral", "validation",
        ),
        ("test", "Quarterly sales increased", "Doanh số quý tăng", "positive", "test"),
    ]
    return [
        {"pair_id": pair_id, "language": language, "text": text, "label": label, "split": split}
        for pair_id, english, vietnamese, label, split in pairs
        for language, text in (("en", english), ("vi", vietnamese))
    ]


class ModelOutputTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.split = self.directory / "splits.jsonl"
        self.rows = _parallel_rows()
        _write_jsonl(self.split, self.rows)
        self.output = self.directory / "predictions"

    @unittest.skipUnless(find_spec("sklearn"), "baseline fitting requires the evaluation environment")
    def test_tfidf_result_and_training_revision_depend_only_on_training_rows(self):
        paths, metadata_path = run_predictions(
            self.split, self.output, models=["tfidf"], batch_size=1
        )
        self.assertEqual(paths, [self.output / "tfidf.jsonl"])
        results = decode_jsonl(paths[0].read_bytes())
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        self.assertEqual({(row["pair_id"], row["language"]) for row in results},
                         {("test", "en"), ("test", "vi")})
        for row in results:
            self.assertEqual(row["model"], "tfidf")
            self.assertIn(row["predicted_label"], LABELS)
            self.assertTrue(math.isfinite(row["latency_ms"]))
            self.assertGreaterEqual(row["latency_ms"], 0)
        self.assertEqual({row["language"] for row in metadata}, {"en", "vi"})
        for row in metadata:
            self.assertTrue(row["held_out_eligible"])
            self.assertEqual(row["training_overlap_status"], "excluded_by_design")
            self.assertEqual(row["training_count"], 3)
            self.assertEqual(row["batch_size"], 1)

        for row in self.rows:
            if row["split"] != "train":
                row["label"] = "negative"
        _write_jsonl(self.split, self.rows)
        run_predictions(self.split, self.output, models=["tfidf"], batch_size=1)
        updated = json.loads(metadata_path.read_text(encoding="utf-8"))
        self.assertEqual([row["revision"] for row in updated],
                         [row["revision"] for row in metadata])
        self.assertEqual(
            [row["predicted_label"] for row in decode_jsonl(paths[0].read_bytes())],
            [row["predicted_label"] for row in results],
        )

    def test_detects_training_and_test_text_overlap(self):
        self.rows[-2]["text"] = "  THE company recorded a loss "
        _write_jsonl(self.split, self.rows)
        with self.assertRaisesRegex(ValueError, "train/test text overlap for en"):
            run_predictions(self.split, self.output, models=["tfidf"])
        self.assertFalse(self.output.exists())

    def test_rejects_split_pair_straddling_training_and_test(self):
        self.rows[-1]["split"] = "train"
        _write_jsonl(self.split, self.rows)
        with self.assertRaisesRegex(ValueError, "Pair test crosses splits"):
            run_predictions(self.split, self.output, models=["tfidf"])

    def test_frozen_classifier_outputs_and_parallel_export(self):
        predictions = {"finbert": "positive", "roberta": "neutral", "phobert": "negative"}

        def load_checkpoint(name, device, local_files_only, path):
            def predict(texts):
                return [predictions[name]] * len(texts)

            self.assertEqual(device, "cpu")
            self.assertTrue(local_files_only)
            self.assertIsNone(path)
            return predict, {
                "revision": f"{name}-fixture",
                "hardware": "CPU",
                "held_out_eligible": False,
                "training_overlap_status": "unknown",
            }, None

        with patch("evaluation.models.runners._load_transformer", side_effect=load_checkpoint):
            paths, metadata_path = run_predictions(
                self.split,
                self.output,
                models=list(predictions),
                local_files_only=True,
            )
        for path in paths:
            [result] = decode_jsonl(path.read_bytes())
            self.assertEqual(result["pair_id"], "test")
            self.assertEqual((result["language"],), MODEL_LANGUAGES[result["model"]])
            self.assertEqual(result["predicted_label"], predictions[result["model"]])
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        self.assertTrue(all(not row["held_out_eligible"] for row in metadata))
        self.assertTrue(all(row["training_overlap_status"] == "unknown" for row in metadata))

        example = self.directory / "examples" / "parallel.json"
        write_parallel_example(self.split, self.output, example)
        self.assertEqual(json.loads(example.read_text(encoding="utf-8")), [
            {
                "language": "en", "text": "Quarterly sales increased",
                "model": "finbert", "revision": "finbert-fixture", "predicted_label": "positive",
            },
            {
                "language": "vi", "text": "Doanh số quý tăng",
                "model": "phobert", "revision": "phobert-fixture", "predicted_label": "negative",
            },
        ])
        with self.assertRaisesRegex(ValueError, "not a parallel test pair"):
            write_parallel_example(self.split, self.output, example, pair_id="validation")

        original_split = self.split.read_bytes()
        self.rows[-1]["text"] = "Doanh số tăng"
        _write_jsonl(self.split, self.rows)
        with self.assertRaisesRegex(ValueError, "Split contents differ"):
            write_parallel_example(self.split, self.output, example)
        self.split.write_bytes(original_split)

        prediction_file = self.output / "phobert.jsonl"
        prediction_file.write_bytes(prediction_file.read_bytes().replace(b"negative", b"positive"))
        with self.assertRaisesRegex(ValueError, "Prediction file differs"):
            write_parallel_example(self.split, self.output, example)

    def test_batch_time_is_divided_by_the_actual_batch_size(self):
        test_rows = [
            {"pair_id": str(i), "language": "en", "text": f"Example {i}"} for i in range(3)
        ]
        batch_lengths = []

        def predict(texts):
            batch_lengths.append(len(texts))
            return ["neutral"] * len(texts)

        with patch("evaluation.models.runners.perf_counter", side_effect=[0., 2., 2., 5.]):
            rows = _predict_test("finbert", test_rows, 2, predict)
        self.assertEqual(batch_lengths, [2, 2, 1])
        self.assertEqual([row["latency_ms"] for row in rows], [1000., 1000., 3000.])

    def test_checkpoint_label_mapping_requires_sentiment_names(self):
        self.assertEqual(
            _sentiment_labels({"0": "Positive", "1": "Negative", "2": "Neutral"}),
            {0: "positive", 1: "negative", 2: "neutral"},
        )
        with self.assertRaisesRegex(ValueError, "explicit three-class sentiment mapping"):
            _sentiment_labels({0: "LABEL_0", 1: "LABEL_1", 2: "LABEL_2"})

    def test_training_manifest_verifies_held_out_eligibility_only_for_matching_split(self):
        manifest = {
            "model": "finbert",
            "language": "en",
            "base_model": "yiyanghkust/finbert-pretrain",
            "split_sha256": "abc123def456",
            "trained_splits": ["train"],
            "selection_splits": ["validation"],
            "held_out_splits": ["test"],
            "train_count": 3842,
            "validation_count": 479,
        }
        verified = _held_out_eligibility(manifest, "finbert", "en", "abc123def456")
        self.assertTrue(verified["held_out_eligible"])
        self.assertEqual(verified["training_overlap_status"], "excluded_by_design")
        self.assertEqual(verified["base_model"], "yiyanghkust/finbert-pretrain")

        mismatched = _held_out_eligibility(manifest, "finbert", "en", "different_hash")
        self.assertFalse(mismatched["held_out_eligible"])
        self.assertEqual(mismatched["training_overlap_status"], "unknown")

        leaked = _held_out_eligibility({**manifest, "trained_splits": ["train", "test"]}, "finbert", "en", "abc123def456")
        self.assertFalse(leaked["held_out_eligible"])
        self.assertEqual(leaked["training_overlap_status"], "unknown")


if __name__ == "__main__":
    unittest.main()
