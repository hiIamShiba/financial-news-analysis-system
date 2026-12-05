import csv
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from evaluation import news_compare
from evaluation.news_sample import DATA, FIELDS


class NewsComparisonTests(unittest.TestCase):
    def test_offline_comparison_with_target_specific_annotations(self):
        manifest = json.loads((DATA / "manifest.json").read_text())
        rows = news_compare.load_sample(DATA / "labels.csv", manifest)
        self.assertEqual(len({row["pair_id"] for row in rows}), 200)
        self.assertEqual(len({row["article_id"] for row in rows}), 160)
        # Synthetic annotations on a temporary copy exercise both exclusions
        # and opposite implications for two tickers in the same article.
        for row in rows:
            row.update(relevance="irrelevant", sentiment="")
        multi = [r for r in rows if int(r["ticker_count"]) > 1]
        pair = [r for r in multi if r["article_id"] == multi[0]["article_id"]]
        self.assertEqual(len(pair), 2)
        for row, label in zip(pair, ("positive", "negative")):
            row.update(relevance="relevant", sentiment=label)
        single = next(r for r in rows if r["ticker_count"] == "1")
        single.update(relevance="relevant", sentiment="unclear")

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "copy.csv"
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(reversed(rows))
            predictions = {r["article_id"]: {"latency_ms": 1, "predicted_label": "negative"}
                           for r in rows}
            with patch.object(sys, "argv", ["compare", "--labels", str(path), "--output", tmp]), \
                    patch.object(news_compare, "infer", return_value=(predictions, {})):
                news_compare.main()
            report = json.loads((Path(tmp) / "report.json").read_text())
            self.assertEqual(report["annotation_coverage"]["irrelevant"]["count"], 197)
            self.assertEqual(report["annotation_coverage"]["unclear"]["share"], 1 / 200)
            for model in report["models"].values():
                metrics = model["metrics"]
                self.assertEqual(metrics["multi_company"]["accuracy"], 0.5)
                self.assertEqual(metrics["overall"]["negative_recall"], 1)
                self.assertAlmostEqual(metrics["overall"]["macro_f1"], 2 / 9)
                self.assertIsNone(metrics["single_company"]["macro_f1"])
            with path.open("a", encoding="utf-8") as stream:
                csv.DictWriter(stream, fieldnames=FIELDS).writerow(rows[0])
            with self.assertRaisesRegex(ValueError, "Sample changed"):
                news_compare.load_sample(path, manifest)

    def test_rejects_unfinished_or_contradictory_labels(self):
        for relevance, sentiment in [("", ""), ("relevant", ""), ("irrelevant", "neutral")]:
            with self.subTest(relevance=relevance, sentiment=sentiment), self.assertRaises(ValueError):
                news_compare.annotations([dict(pair_id="42/A", relevance=relevance, sentiment=sentiment)])
