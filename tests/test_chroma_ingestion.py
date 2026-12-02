"""Offline tests for repeatable ChromaDB ingestion and aligned utilities."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import chromadb
from chromadb.api.client import SharedSystemClient


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.app import check_data_type, retrieve_database
from src.ingestion import chroma_ingestion


def deterministic_embedder(texts: list[str]) -> list[list[float]]:
    """Return fixed-size local embeddings without model downloads or network calls."""
    vectors: list[list[float]] = []
    for text in texts:
        length = float(len(text))
        checksum = float(sum(ord(ch) for ch in text) % 97)
        vectors.append([length, checksum, 1.0])
    return vectors


def make_sample_snapshot() -> dict[str, dict]:
    """Build a small multi-ticker fixture including substring traps and timestamp ties."""
    return {
        "1001": {
            "title": "Apple, Nvidia, and Visa announce payments partnership",
            "summary": "Initial multi-ticker coverage.",
            "pubDate": "2026-05-11 10:00:00",
            "publisher": "Reuters",
            "link": "https://example.com/1001",
            "affected_tickers": ["AAPL", "NVDA", "V"],
            "sentiment": "Positive",
            "sentiment_score": 0.91,
        },
        "1002": {
            "title": "Nvidia unveils next-generation accelerator",
            "summary": "Substring trap for ticker V.",
            "pubDate": "2026-05-11 08:00:00",
            "publisher": "Yahoo",
            "link": "https://example.com/1002",
            "affected_tickers": ["NVDA"],
            "sentiment": "Positive",
            "sentiment_score": 0.87,
        },
        "1003": {
            "title": "Amazon expands fulfillment centers",
            "summary": "Substring trap for ticker MA.",
            "pubDate": "2026-05-11 07:00:00",
            "publisher": "CNBC",
            "link": "https://example.com/1003",
            "affected_tickers": ["AMZN"],
            "sentiment": "Neutral",
            "sentiment_score": 0.55,
        },
        "1004": {
            "title": "Apple and Microsoft report services growth",
            "summary": "Shares timestamp with 1005.",
            "pubDate": "2026-05-10 09:00:00",
            "publisher": "MarketWatch",
            "link": "https://example.com/1004",
            "affected_tickers": ["AAPL", "MSFT"],
            "sentiment": "Positive",
            "sentiment_score": 0.78,
        },
        "1005": {
            "title": "Apple supply chain note",
            "summary": "Second article at 2026-05-10 09:00:00.",
            "pubDate": "2026-05-10 09:00:00",
            "publisher": "Bloomberg",
            "link": "https://example.com/1005",
            "affected_tickers": ["AAPL"],
            "sentiment": "Neutral",
            "sentiment_score": 0.62,
        },
    }


class ChromaIngestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._cleanup_temp_dir)
        self.root = Path(self.temp_dir.name)
        self.input_json = self.root / "news.json"
        self.chroma_dir = self.root / "chroma_db"

    def _cleanup_temp_dir(self) -> None:
        SharedSystemClient.clear_system_cache()
        self.temp_dir.cleanup()

    def test_default_paths_and_collection_aligned(self) -> None:
        expected_dir = REPO_ROOT / "data" / "chroma_db"
        expected_collection = "financial_news"

        self.assertEqual(chroma_ingestion.CHROMA_PERSIST_DIR, expected_dir)
        self.assertEqual(retrieve_database.CHROMA_PERSIST_DIR, expected_dir)
        self.assertEqual(check_data_type.CHROMA_PERSIST_DIR, expected_dir)

        self.assertEqual(chroma_ingestion.COLLECTION_NAME, expected_collection)
        self.assertEqual(retrieve_database.COLLECTION_NAME, expected_collection)
        self.assertEqual(check_data_type.COLLECTION_NAME, expected_collection)

    def test_double_import_is_repeatable_and_updates_metadata(self) -> None:
        snapshot = make_sample_snapshot()
        self.input_json.write_text(json.dumps(snapshot), encoding="utf-8")

        first = chroma_ingestion.ingest_news(
            input_path=self.input_json,
            persist_directory=self.chroma_dir,
            embedding_function=deterministic_embedder,
            batch_size=2,
        )
        self.assertEqual(first["processed"], 5)
        self.assertEqual(first["collection_count"], 5)

        client = chromadb.PersistentClient(path=str(self.chroma_dir))
        collection = client.get_collection(name=chroma_ingestion.COLLECTION_NAME)
        stored_ids = set(collection.get()["ids"])
        self.assertEqual(stored_ids, set(snapshot.keys()))

        # Update story 1001: change title, sentiment, score, and swap NVDA -> MA.
        snapshot["1001"]["title"] = "Apple, Visa, and Mastercard expand checkout network"
        snapshot["1001"]["affected_tickers"] = ["AAPL", "V", "MA"]
        snapshot["1001"]["sentiment"] = "Neutral"
        snapshot["1001"]["sentiment_score"] = 0.51
        self.input_json.write_text(json.dumps(snapshot), encoding="utf-8")

        second = chroma_ingestion.ingest_news(
            input_path=self.input_json,
            persist_directory=self.chroma_dir,
            embedding_function=deterministic_embedder,
            batch_size=2,
        )
        self.assertEqual(second["processed"], 5)
        self.assertEqual(second["collection_count"], 5)
        self.assertEqual(set(collection.get()["ids"]), set(snapshot.keys()))

        # Removed ticker NVDA must no longer return 1001.
        self.assertEqual(collection.get(where={"ticker_NVDA": True})["ids"], ["1002"])
        nvda_articles = retrieve_database.get_articles_for_ticker(
            "NVDA", persist_directory=self.chroma_dir
        )
        self.assertEqual([item["news_id"] for item in nvda_articles], ["1002"])

        # Exact ticker membership must not confuse V with NVDA or MA with AMZN.
        ma_articles = retrieve_database.get_articles_for_ticker(
            "MA", persist_directory=self.chroma_dir
        )
        self.assertEqual([item["news_id"] for item in ma_articles], ["1001"])

        v_articles = retrieve_database.get_articles_for_ticker(
            "V", persist_directory=self.chroma_dir
        )
        self.assertEqual([item["news_id"] for item in v_articles], ["1001"])

        # AAPL ordering: pubDate descending, news_id ascending on tie (1004 before 1005).
        aapl_articles = retrieve_database.get_articles_for_ticker(
            "AAPL", persist_directory=self.chroma_dir
        )
        self.assertEqual([item["news_id"] for item in aapl_articles], ["1001", "1004", "1005"])
        self.assertIn("Mastercard", aapl_articles[0]["document"])
        self.assertEqual(aapl_articles[0]["metadata"]["sentiment"], "Neutral")
        self.assertAlmostEqual(aapl_articles[0]["metadata"]["sentiment_score"], 0.51, places=5)
        self.assertEqual(aapl_articles[0]["affected_tickers"], ["AAPL", "V", "MA"])

        # Zero-coverage ticker must return empty list and empty-coverage message without fallback.
        brk_articles = retrieve_database.get_articles_for_ticker(
            "BRK-B", persist_directory=self.chroma_dir
        )
        self.assertEqual(brk_articles, [])
        brk_context = retrieve_database.get_context_from_db(
            "BRK-B", persist_directory=self.chroma_dir
        )
        self.assertIn("Không tìm thấy dữ liệu tin tức nào cho mã BRK-B", brk_context)

    def test_inspect_and_reset_rebuilds_legacy_generated_id_index(self) -> None:
        client = chromadb.PersistentClient(path=str(self.chroma_dir))
        legacy_col = client.get_or_create_collection(name=chroma_ingestion.COLLECTION_NAME)
        legacy_col.add(
            ids=["legacy-uuid-0001"],
            documents=["Legacy article\nLegacy summary"],
            metadatas=[
                {
                    "news_id": "1001",
                    "title": "Legacy article",
                    "pubDate": "2026-05-01 12:00:00",
                    "publisher": "Yahoo",
                    "link": "https://example.com/1001",
                    "affected_tickers": "AAPL",
                    "sentiment": "Neutral",
                    "sentiment_score": 0.5,
                }
            ],
            embeddings=[[1.0, 2.0, 3.0]],
        )

        before = check_data_type.inspect_chroma_db(path=self.chroma_dir)
        self.assertEqual(len(before["collections"]), 1)
        self.assertTrue(before["collections"][0]["has_legacy_ids"])

        snapshot = make_sample_snapshot()
        self.input_json.write_text(json.dumps(snapshot), encoding="utf-8")

        rebuilt = chroma_ingestion.ingest_news(
            input_path=self.input_json,
            persist_directory=self.chroma_dir,
            embedding_function=deterministic_embedder,
            reset=True,
        )
        self.assertEqual(rebuilt["collection_count"], 5)

        after = check_data_type.inspect_chroma_db(path=self.chroma_dir, sample_size=5)
        self.assertEqual(len(after["collections"]), 1)
        summary = after["collections"][0]
        self.assertEqual(summary["count"], 5)
        self.assertFalse(summary["has_legacy_ids"])
        self.assertEqual(set(summary["sample_ids"]), set(snapshot.keys()))
        self.assertIn("affected_tickers", summary["metadata_keys"])
        self.assertIn("ticker_AAPL", summary["metadata_keys"])


if __name__ == "__main__":
    unittest.main()
