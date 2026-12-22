"""Checks for the snapshot and collection history used by the research publisher."""

import json
import tempfile
import unittest
from pathlib import Path

from src.app.news_store import load_articles, read_collection_runs


class NewsStoreTests(unittest.TestCase):
    def test_month_cutoff_preserves_article_ids_and_ticker_membership(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder, "news.json")
            shared = {"affected_tickers": ["AAPL", "MSFT"], "pubDate": "2026-06-30 23:59:59"}
            base.write_text('{"10": {"affected_tickers": ["AAPL"]}}', encoding="utf-8")
            base.with_name("news.2026-06.json").write_text(json.dumps({"2": shared}), encoding="utf-8")
            base.with_name("news.2026-07.json").write_text('{"3": {}}', encoding="utf-8")

            rows = load_articles(base, through_month="2026-06")
            self.assertEqual(set(rows), {"10", "2"})
            self.assertEqual(rows["2"], shared)
            self.assertEqual(set(load_articles(base)), {"10", "2", "3"})

    def test_missing_and_multiline_collection_history(self):
        with tempfile.TemporaryDirectory() as folder:
            history = Path(folder, "runs.jsonl")
            self.assertEqual(read_collection_runs(history), [])
            history.write_text('{"run_id": 1}\n\n{"run_id": 2}\n', encoding="utf-8")
            self.assertEqual(read_collection_runs(history), [{"run_id": 1}, {"run_id": 2}])
