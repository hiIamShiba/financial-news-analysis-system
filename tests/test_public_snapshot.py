import json
import re
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit


SNAPSHOT = Path(__file__).resolve().parents[1] / "data/demo/company_announcements.json"


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


class PublicSnapshotTests(unittest.TestCase):
    def test_each_record_can_be_filtered_cited_and_opened(self):
        articles = json.loads(SNAPSHOT.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
        coverage = {}
        self.assertTrue(articles)
        for article_id, row in articles.items():
            with self.subTest(article_id=article_id):
                self.assertRegex(article_id, r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
                self.assertEqual(date.fromisoformat(row["pubDate"]).isoformat(), row["pubDate"])
                for field in ("publisher", "title", "summary"):
                    self.assertIsInstance(row[field], str)
                    self.assertTrue(row[field].strip(), field)
                url = urlsplit(row["link"])
                self.assertEqual(url.scheme, "https")
                self.assertTrue(url.hostname)
                self.assertIsNone(url.username)
                self.assertFalse(re.search(r"\s", row["link"]))
                symbols = row["affected_tickers"]
                self.assertIsInstance(symbols, list)
                self.assertTrue(symbols)
                self.assertEqual(len(symbols), len(set(symbols)))
                for symbol in symbols:
                    self.assertRegex(symbol, r"^[A-Z]+(?:[.-][A-Z]+)*$")
                    coverage.setdefault(symbol, set()).add(row["link"])
        for ticker in ("AAPL", "MSFT", "NVDA", "AMZN", "GOOGL"):
            with self.subTest(ticker=ticker):
                self.assertGreaterEqual(len(coverage.get(ticker, set())), 3)
