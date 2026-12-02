"""ChromaDB retrieval utility aligned with the repeatable financial_news index."""

from __future__ import annotations

import argparse
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

import chromadb


BASE_DIR = Path(__file__).resolve().parents[2]
CHROMA_PERSIST_DIR = BASE_DIR / "data" / "chroma_db"
COLLECTION_NAME = "financial_news"

TICKERS_LIST = [
    "AAPL",
    "MSFT",
    "NVDA",
    "GOOGL",
    "AMZN",
    "META",
    "TSLA",
    "BRK-B",
    "LLY",
    "V",
    "JPM",
    "WMT",
    "JNJ",
    "MA",
    "PG",
]


def ticker_metadata_key(ticker: str) -> str:
    """Return the exact-match boolean metadata key for a normalized ticker."""
    normalized = ticker.strip().upper()
    sanitized = re.sub(r"[^A-Z0-9]", "_", normalized)
    return f"ticker_{sanitized}"


def parse_affected_tickers(value: Any) -> list[str]:
    """Parse stored affected_tickers metadata into normalized uppercase symbols."""
    if value is None:
        return []
    items = value.split(",") if isinstance(value, str) else value
    parsed: list[str] = []
    for item in items:
        symbol = str(item).strip().upper()
        if symbol and symbol not in parsed:
            parsed.append(symbol)
    return parsed


def _pubdate_sort_key(pub_date: str) -> datetime:
    """Parse an ISO-like timestamp string for descending sort, falling back cleanly."""
    try:
        return datetime.fromisoformat(pub_date.strip())
    except (AttributeError, ValueError):
        return datetime.min


def get_articles_for_ticker(
    ticker: str,
    limit: int = 10,
    persist_directory: str | Path = CHROMA_PERSIST_DIR,
    collection_name: str = COLLECTION_NAME,
) -> list[dict[str, Any]]:
    """Return exact-ticker articles from ChromaDB ordered newest-first, then news_id ascending."""
    if limit <= 0:
        return []

    normalized_ticker = ticker.strip().upper()
    if not normalized_ticker:
        return []

    client = chromadb.PersistentClient(path=str(persist_directory))
    collection = client.get_collection(name=collection_name)
    results = collection.get(
        where={ticker_metadata_key(normalized_ticker): True},
        include=["documents", "metadatas"],
    )

    ids = results.get("ids") or []
    documents = results.get("documents") or []
    metadatas = results.get("metadatas") or []

    entries: list[dict[str, Any]] = []
    for doc_id, document, raw_meta in zip(ids, documents, metadatas):
        meta = raw_meta or {}
        affected = parse_affected_tickers(meta.get("affected_tickers", ""))
        if "affected_tickers" in meta and normalized_ticker not in affected:
            continue
        news_id = str(meta.get("news_id") or doc_id)
        pub_date = str(meta.get("pubDate", ""))
        entries.append(
            {
                "news_id": news_id,
                "document": document,
                "metadata": meta,
                "affected_tickers": affected,
                "pubDate": pub_date,
            }
        )

    # Stable sort: news_id ascending as tie-breaker, then pubDate descending.
    entries.sort(key=lambda entry: entry["news_id"])
    entries.sort(key=lambda entry: _pubdate_sort_key(entry["pubDate"]), reverse=True)
    return entries[:limit]


def get_context_from_db(
    user_input: str,
    limit: int = 10,
    persist_directory: str | Path = CHROMA_PERSIST_DIR,
    collection_name: str = COLLECTION_NAME,
) -> str:
    """Format exact-ticker ChromaDB news context without falling back to unrelated articles."""
    ticker = user_input.strip().upper()
    if ticker not in TICKERS_LIST:
        return f"Lỗi: Mã '{ticker}' không nằm trong danh sách hỗ trợ"

    try:
        articles = get_articles_for_ticker(
            ticker=ticker,
            limit=limit,
            persist_directory=persist_directory,
            collection_name=collection_name,
        )
    except Exception as exc:
        return f"Đã xảy ra lỗi khi truy cập Database: {exc}"

    if not articles:
        return f"Không tìm thấy dữ liệu tin tức nào cho mã {ticker} trong database."

    lines = [
        f"### THÔNG TIN CẬP NHẬT CHO MÃ: {ticker} ###",
        "Dưới đây là các tin tức và tóm tắt tài chính liên quan được truy xuất từ hệ thống:",
        "",
    ]
    for index, article in enumerate(articles, start=1):
        lines.append(
            f"Tin {index} (ID: {article['news_id']} | {article['pubDate']}): {article['document']}"
        )
        lines.append("-" * 30)

    return "\n".join(lines)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for ChromaDB retrieval testing."""
    parser = argparse.ArgumentParser(description="Retrieve exact-ticker news from ChromaDB.")
    parser.add_argument("--ticker", help="Ticker symbol (if omitted, prompts interactively).")
    parser.add_argument("--limit", type=int, default=10, help="Maximum number of articles to return.")
    parser.add_argument(
        "--persist-dir",
        type=Path,
        default=CHROMA_PERSIST_DIR,
        help="ChromaDB persistence directory.",
    )
    parser.add_argument(
        "--collection",
        default=COLLECTION_NAME,
        help="ChromaDB collection name.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """Run CLI retrieval utility."""
    args = parse_args(argv)
    ticker_choice = args.ticker
    if not ticker_choice:
        print(f"Danh sách mã hỗ trợ: {', '.join(TICKERS_LIST)}")
        ticker_choice = input("Nhập mã cổ phiếu bạn muốn phân tích: ")

    print("\n--- Đang truy xuất dữ liệu... ---")
    final_context = get_context_from_db(
        ticker_choice,
        limit=args.limit,
        persist_directory=args.persist_dir,
        collection_name=args.collection,
    )
    print("\n--- CONTEXT ĐỂ GỬI CHO AI ---\n")
    print(final_context)


if __name__ == "__main__":
    main()
