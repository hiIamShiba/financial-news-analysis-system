import json
import tempfile
import unittest
from pathlib import Path
from datetime import date, datetime, timezone

from src.ingestion.collect_news import collect_range, merge
from src.ingestion.sentiment_inference import update
from src.ingestion.snapshot import read_snapshot, write_snapshot


class FinnhubCollectionTests(unittest.TestCase):
    def test_recovers_truncated_day_and_preserves_shared_articles_on_retry(self):
        def row(key, day, hour):
            published = datetime(2026, 5, day, hour, tzinfo=timezone.utc)
            return dict(id=key, datetime=int(published.timestamp()), headline=str(key),
                        source="Publisher", summary="", url=f"https://example.com/{key}")

        rows = [row(1, 12, 10), row(2, 13, 10), row(3, 13, 13), row(4, 14, 20)]

        def capped_fetch(_, first, last):
            return [r for r in reversed(rows) if first <=
                    datetime.fromtimestamp(r["datetime"], timezone.utc).date() <= last][:2]

        articles = {}
        for ticker in ("AAPL", "NVDA", "AAPL"):
            merge(articles, ticker, collect_range(ticker, date(2026, 5, 12),
                                                 date(2026, 5, 14), capped_fetch))
        self.assertEqual(set(articles), {"1", "2", "3", "4"})
        self.assertEqual(articles["4"]["pubDate"], "2026-05-15 03:00:00")
        self.assertTrue(all(row["affected_tickers"] == ["AAPL", "NVDA"] for row in articles.values()))

    def test_month_boundaries_round_trip_and_duplicate_ids_are_rejected(self):
        rows = {"1": {"pubDate": "2026-05-31"}, "2": {"pubDate": "2026-06-01"}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "news.json"
            write_snapshot(path, rows)
            self.assertEqual(read_snapshot(path), rows)
            june = path.with_name("news.2026-06.json")
            self.assertEqual(json.loads(june.read_text()), {"2": rows["2"]})
            june.write_text(json.dumps(rows))
            with self.assertRaisesRegex(ValueError, "Duplicate article IDs"):
                read_snapshot(path)

    def test_new_and_edited_text_is_scored_and_ticker_changes_keep_predictions(self):
        previous = {key: dict(title="Old", summary="", affected_tickers=["AAPL"],
                              sentiment="Neutral", sentiment_score=.8) for key in ("1", "2")}
        raw = {key: dict(title=title, summary="", affected_tickers=["AAPL", "NVDA"])
               for key, title in [("1", "Old"), ("2", "Edited"), ("3", "New")]}

        def classify(texts):
            self.assertEqual(texts, ["Edited. ", "New. "])
            return [dict(label="positive", score=.9)] * len(texts)

        self.assertEqual(update(raw, previous, classify, "model"), 2)
        self.assertEqual(raw["1"]["sentiment_score"], .8)
        self.assertEqual(raw["1"]["affected_tickers"], ["AAPL", "NVDA"])
        self.assertEqual(raw["3"]["sentiment_model"], "model")
        self.assertEqual(update(raw, raw, self.fail, "model"), 0)
