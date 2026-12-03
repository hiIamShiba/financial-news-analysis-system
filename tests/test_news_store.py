import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

from src.ingestion.snapshot import read_snapshot
from src.app import news_store
from src.app.sentiment_analyzer import run_sentiment_analysis_pipeline


def article(title, published, tickers):
    return {
        "title": title,
        "summary": "Article summary",
        "pubDate": published,
        "publisher": "Fixture publisher",
        "link": "https://example.com/story",
        "affected_tickers": tickers,
        "sentiment": "Neutral",
        "sentiment_score": 0.7,
    }


class NewsStoreSnapshotTests(unittest.TestCase):
    def test_matches_direct_snapshot_selection(self):
        snapshot_path = (
            Path(__file__).resolve().parents[1]
            / "data" / "processed" / "news_with_sentiment.json"
        )
        snapshot = read_snapshot(snapshot_path)
        cutoff = date(2026, 1, 8)
        for ticker in ("AAPL", "BRK-B"):
            with self.subTest(ticker=ticker):
                expected_ids = [
                    news_id
                    for news_id in sorted(snapshot)
                    if ticker in snapshot[news_id]["affected_tickers"]
                    and snapshot[news_id]["pubDate"][:10] <= cutoff.isoformat()
                ]
                expected_ids.sort(key=lambda news_id: snapshot[news_id]["pubDate"], reverse=True)
                expected_ids = expected_ids[:10]
                self.assertEqual(bool(expected_ids), ticker == "AAPL")
                self.assertEqual(
                    news_store.get_news(ticker, cutoff),
                    [{"news_id": news_id, **snapshot[news_id]} for news_id in expected_ids],
                )


class NewsStoreFixtureTests(unittest.TestCase):
    cutoff = date(2025, 1, 8)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        snapshot_path = Path(directory.name) / "news.json"
        snapshot = {
            "undated": article("Unknown publication date", "", ["AAPL"]),
            "next": article("After cutoff", "2025-01-09 00:00:00", ["AAPL"]),
            "2": article("Equal time", "2025-01-08 23:59:59", ["AAPL"]),
            "older": article("Prior day", "2025-01-07 23:59:59", ["AAPL"]),
            "10": article("Joint story", "2025-01-08 23:59:59", ["AAPL", "MSFT"]),
            "partial": article("Exact membership only", "2025-01-08 23:59:59", ["AAP", "AAPLA"]),
        }
        snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        snapshot_patch = patch.object(news_store, "SNAPSHOT_PATH", snapshot_path)
        snapshot_patch.start()
        self.addCleanup(snapshot_patch.stop)

    def test_cutoff_and_string_id_order(self):
        results = news_store.get_news(" aapl ", self.cutoff)
        self.assertEqual([row["news_id"] for row in results], ["10", "2", "older"])
        next_day_results = news_store.get_news("AAPL", date(2025, 1, 9), limit=1)
        self.assertEqual([row["news_id"] for row in next_day_results], ["next"])

    def test_exact_membership_and_multi_company_story(self):
        results = news_store.get_news("MSFT", self.cutoff)
        self.assertEqual([row["news_id"] for row in results], ["10"])
        self.assertEqual(results[0]["affected_tickers"], ["AAPL", "MSFT"])
        self.assertEqual(news_store.get_news("BRK-B", self.cutoff), [])

    def test_applies_limit_after_filtering_and_ordering(self):
        results = news_store.get_news("AAPL", self.cutoff, limit=2)
        self.assertEqual([row["news_id"] for row in results], ["10", "2"])
        self.assertEqual(news_store.get_news("AAPL", self.cutoff, limit=0), [])

    def test_live_pipeline_uses_selection_and_preserves_tuple(self):
        model = Mock()
        model.get_sentiment.return_value = [
            {"label": "positive", "score": 0.98765},
            {"label": "negative", "score": 0.76},
            {"label": "neutral", "score": 0.66},
        ]
        with (
            patch("src.app.sentiment_analyzer.date") as live_date,
            redirect_stdout(io.StringIO()),
        ):
            live_date.today.return_value = self.cutoff
            report, rows = run_sentiment_analysis_pipeline(" aapl ", model)

        expected_docs = [
            "Joint story\nArticle summary",
            "Equal time\nArticle summary",
            "Prior day\nArticle summary",
        ]
        model.get_sentiment.assert_called_once_with(expected_docs)
        self.assertIn("MARKET SENTIMENT REPORT: AAPL", report)
        self.assertIn("Total articles analyzed: 3", report)
        self.assertEqual([row["content"] for row in rows], expected_docs)
        self.assertEqual(
            rows[0],
            {"index": 1, "content": expected_docs[0], "sentiment": "POSITIVE", "confidence": 0.9877},
        )

    def test_live_pipeline_does_not_call_model_for_missing_coverage(self):
        model = Mock()
        with redirect_stdout(io.StringIO()):
            report, rows = run_sentiment_analysis_pipeline("BRK-B", model)

        self.assertIn("No news found for BRK-B", report)
        self.assertEqual(rows, [])
        model.get_sentiment.assert_not_called()

    def test_live_pipeline_preserves_error_tuple(self):
        model = Mock()
        model.get_sentiment.side_effect = RuntimeError("sentiment model unavailable")
        with (
            patch("src.app.sentiment_analyzer.date") as live_date,
            redirect_stdout(io.StringIO()),
        ):
            live_date.today.return_value = self.cutoff
            report, rows = run_sentiment_analysis_pipeline("AAPL", model)

        self.assertIn("sentiment model unavailable", report)
        self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()
