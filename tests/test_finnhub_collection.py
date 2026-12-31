from collections import Counter
from copy import deepcopy
import json
import tempfile
import unittest
from pathlib import Path
from datetime import date, datetime, timezone
from unittest.mock import patch

from src.app.securities import load_securities
from src.ingestion.capped_news import PROFILES, matches_company
from src.ingestion.collect_news import collect_day, TICKERS
from src.ingestion.sentiment_inference import update
from src.ingestion.snapshot import read_snapshot, write_json, write_snapshot


class FinnhubCollectionTests(unittest.TestCase):
    def test_collector_queries_catalog_feeds_and_keeps_canonical_tickers(self):
        catalog = load_securities()
        feeds = []
        articles = {}
        day = date(2026, 6, 1)

        def fetch(symbol, first, last):
            feeds.append(symbol)
            if symbol != "BRK.B":
                return []
            return [dict(id=12, datetime=int(datetime(2026, 6, 1, tzinfo=timezone.utc).timestamp()),
                         headline="Berkshire Hathaway", source="Wire", url="https://example.com/12")]

        stats = collect_day(articles, day, fetch)
        self.assertEqual(feeds, [entry["provider_symbols"]["finnhub"] for entry in catalog])
        self.assertEqual(list(stats["fetched"]), [entry["ticker"] for entry in catalog])
        self.assertEqual(stats["fetched"]["BRK-B"], 1)
        self.assertEqual(articles["12"]["affected_tickers"], ["BRK-B"])
        self.assertEqual(articles["12"]["first_direct"]["tickers"], ["BRK-B"])

    def test_first_direct_capture_is_immutable_across_overlaps_and_legacy_rows(self):
        from hashlib import sha256
        day = date(2026, 6, 1)
        stamp = "2026-06-01T15:00:00+00:00"
        row = dict(id=42, datetime=1780272000, headline="First café", summary="Original",
                   source="Wire", url="https://example.org/42")
        articles = {}
        collect_day(articles, day, lambda *_: [row], ["MSFT", "AAPL"], observed_at=stamp)
        capture = articles["42"]["first_direct"]
        self.assertEqual(capture, {"tickers": ["AAPL", "MSFT"],
                                  "text_sha256": sha256('["First café", "Original"]'.encode()).hexdigest()})
        articles["43"] = dict(articles["42"], affected_tickers=["AAPL"])
        del articles["43"]["first_direct"]
        collect_day(articles, day, lambda *_: [dict(row, headline="Updated"), dict(row, id=43)], ["NVDA"])
        self.assertEqual(articles["42"]["affected_tickers"], ["MSFT", "AAPL", "NVDA"])
        self.assertEqual(articles["42"]["first_observed_at"], stamp)
        self.assertEqual(articles["42"]["title"], "First café")
        self.assertEqual(articles["42"]["first_direct"]["tickers"], ["AAPL", "MSFT"])
        self.assertNotIn("first_direct", articles["43"])

    def test_failed_snapshot_writes_preserve_original_and_remove_temporary_files(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "snapshot.json")
            path.write_text('{"old": true}', encoding="utf-8")
            with self.assertRaises(TypeError):
                write_json(path, {"invalid": object()})
            self.assertEqual(list(path.parent.iterdir()), [path])
            with patch.object(Path, "replace", side_effect=PermissionError("locked")):
                with self.assertRaises(PermissionError):
                    write_json(path, {"new": True})
            self.assertEqual(list(path.parent.iterdir()), [path])
            self.assertEqual(read_snapshot(path), {"old": True})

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
        for day in (12, 13, 14, 14):
            collect_day(articles, date(2026, 5, day), capped_fetch, ["AAPL", "NVDA"])
        self.assertEqual(set(articles), {"1", "2", "3", "4"})
        self.assertEqual(articles["4"]["pubDate"], "2026-05-15 03:00:00")
        self.assertTrue(all(row["affected_tickers"] == ["AAPL", "NVDA"] for row in articles.values()))

    def test_all_tracked_companies_have_distinct_peer_feeds_and_unambiguous_identifiers(self):
        self.assertEqual(set(PROFILES), set(TICKERS))
        for symbol, (_, peers) in PROFILES.items():
            with self.subTest(symbol=symbol):
                self.assertTrue(peers.split())
                self.assertNotIn(symbol, peers.split())
                self.assertTrue(matches_company(symbol, f"Shares of ${symbol} rise"))
        self.assertFalse(matches_company("V", "New visa rules for travel"))
        self.assertFalse(matches_company("MA", "MA residents vote on taxes"))
        self.assertFalse(matches_company("NVDA", "Forget Nvidia. Buy this bank."))
        self.assertTrue(matches_company("BRK-B", "Berkshire Hathaway buys shares"))

    def test_recovery_shares_peer_queries_preserves_evidence_and_is_idempotent(self):
        day = date(2026, 6, 1)
        timestamp = int(datetime(2026, 6, 1, 23, tzinfo=timezone.utc).timestamp())

        def row(key, headline, **fields):
            return dict(dict(id=key, datetime=timestamp, headline=headline, summary="",
                             source="Wire", url=f"https://news.example/{key}"), **fields)

        feeds = {
            "V": [row(n, f"Payment report {n}") for n in range(1, 251)],
            "MA": [row(n, f"Other report {n}") for n in range(251, 501)],
            "AXP": [row(501, "Mastercard and Visa shares rise"),
                    row(502, "Mastercard and Visa shares rise!"),
                    row(503, "Visa shares reach a record", url="https://news.example/501"),
                    row(504, "Visa shares rose yesterday", datetime=timestamp-86400),
                    row(505, "Travel visa wait times drop")],
            "COF": [row(501, "Mastercard and Visa shares rise")],
        }
        feeds["MA"][0]["headline"] = "Visa stock rises on new lending agreement"
        calls = Counter()

        def fetch(symbol, first, last):
            self.assertEqual((first, last), (day, day))
            calls[symbol] += 1
            return feeds.get(symbol, [])

        articles = {}
        collect_day(articles, day, fetch, ["V", "MA"])
        self.assertEqual(len(articles), 501)
        self.assertEqual(articles["501"]["affected_tickers"], ["V", "MA"])
        self.assertEqual(articles["251"]["affected_tickers"], ["MA", "V"])
        self.assertEqual(articles["251"]["first_direct"]["tickers"], ["MA"])
        self.assertNotIn("first_direct", articles["501"])
        for symbol in ("V", "MA"):
            self.assertEqual(articles["501"]["ticker_evidence"][symbol]["finnhub_source_symbols"],
                             ["AXP", "COF"])
        self.assertEqual(set(calls.values()), {1})
        saved = deepcopy(articles)
        collect_day(articles, day, fetch, ["V", "MA"])
        self.assertEqual(articles, saved)
        # The recovered story later appears directly under an alternate ID.
        feeds["V"] = [row(506, "Mastercard and Visa shares rise")]
        calls.clear()
        collect_day(articles, day, fetch, ["V"])
        self.assertEqual(articles, saved)
        self.assertEqual(calls, {"V": 1})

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
