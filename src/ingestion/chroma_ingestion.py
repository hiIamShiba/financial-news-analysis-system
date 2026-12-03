"""Repeatable ChromaDB ingestion for the processed financial-news snapshot."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any, Iterable, Sequence

import chromadb

if __package__:
    from .snapshot import read_snapshot
else:
    from snapshot import read_snapshot


BASE_DIR = Path(__file__).resolve().parents[2]
INPUT_JSON = BASE_DIR / "data" / "processed" / "news_with_sentiment.json"
CHROMA_PERSIST_DIR = BASE_DIR / "data" / "chroma_db"
COLLECTION_NAME = "financial_news"
DEFAULT_BATCH_SIZE = 5000
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def normalize_tickers(raw_tickers: Iterable[str] | str | None) -> list[str]:
    """Normalize ticker strings into a deduplicated, order-preserving list."""
    if raw_tickers is None:
        return []
    items = raw_tickers.split(",") if isinstance(raw_tickers, str) else raw_tickers
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in items:
        ticker = str(raw).strip().upper()
        if ticker and ticker not in seen:
            seen.add(ticker)
            normalized.append(ticker)
    return normalized


def ticker_metadata_key(ticker: str) -> str:
    """Return the exact-match boolean metadata key for a normalized ticker."""
    normalized = ticker.strip().upper()
    sanitized = re.sub(r"[^A-Z0-9]", "_", normalized)
    return f"ticker_{sanitized}"


def build_record(news_id: str, item: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    """Build a stable Chroma record tuple (id, document, metadata) for an article."""
    doc_id = str(news_id)
    title = str(item.get("title", ""))
    summary = str(item.get("summary", ""))
    document = f"{title}\n{summary}"

    tickers = normalize_tickers(item.get("affected_tickers", []))
    metadata: dict[str, Any] = {
        "news_id": doc_id,
        "title": title,
        "pubDate": str(item.get("pubDate", "")),
        "publisher": str(item.get("publisher", "")),
        "link": str(item.get("link", "")),
        "affected_tickers": ", ".join(tickers),
        "sentiment": str(item.get("sentiment", "")),
        "sentiment_score": float(item.get("sentiment_score", 0.0)),
    }
    for ticker in tickers:
        metadata[ticker_metadata_key(ticker)] = True

    return doc_id, document, metadata


def resolve_device(device: str = "auto") -> str:
    """Resolve the embedding inference device without forcing CUDA when unavailable."""
    if device != "auto":
        return device
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except ImportError:
        return "cpu"


def create_default_embedding_function(
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    device: str = "auto",
):
    """Lazily instantiate the SentenceTransformer embedding function for ChromaDB."""
    from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction

    return SentenceTransformerEmbeddingFunction(
        model_name=model_name,
        device=resolve_device(device),
    )


def _embed_batch(embedding_function: Any, texts: Sequence[str]) -> list[list[float]]:
    """Embed a batch of texts using either a LangChain-style or Chroma callable embedder."""
    if hasattr(embedding_function, "embed_documents"):
        vectors = embedding_function.embed_documents(list(texts))
    else:
        vectors = embedding_function(list(texts))
    return [[float(value) for value in vector] for vector in vectors]


def ingest_news(
    input_path: str | Path = INPUT_JSON,
    persist_directory: str | Path = CHROMA_PERSIST_DIR,
    collection_name: str = COLLECTION_NAME,
    embedding_function: Any = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    device: str = "auto",
    reset: bool = False,
) -> dict[str, Any]:
    """Upsert processed news articles into ChromaDB using stable source article IDs."""
    if batch_size <= 0:
        raise ValueError("batch_size must be greater than zero.")

    source_path = Path(input_path)
    data = read_snapshot(source_path)

    target_dir = Path(persist_directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(target_dir))

    if reset:
        existing_names = {col.name for col in client.list_collections()}
        if collection_name in existing_names:
            client.delete_collection(name=collection_name)

    collection = client.get_or_create_collection(name=collection_name)

    records = [
        build_record(str(news_id), item)
        for news_id, item in sorted(data.items(), key=lambda entry: str(entry[0]))
    ]

    if records:
        embedder = (
            embedding_function
            if embedding_function is not None
            else create_default_embedding_function(device=device)
        )
        for start in range(0, len(records), batch_size):
            batch = records[start : start + batch_size]
            batch_ids = [record[0] for record in batch]
            batch_docs = [record[1] for record in batch]
            batch_metas = [record[2] for record in batch]
            # Chroma upserts merge metadata. Explicitly clear memberships a revised story lost.
            previous = collection.get(ids=batch_ids, include=["metadatas"])
            old_metadata = dict(zip(previous["ids"], previous["metadatas"]))
            for news_id, metadata in zip(batch_ids, batch_metas):
                for key, value in (old_metadata.get(news_id) or {}).items():
                    if key.startswith("ticker_") and value is True and key not in metadata:
                        metadata[key] = False
            embeddings = _embed_batch(embedder, batch_docs)
            collection.upsert(
                ids=batch_ids,
                documents=batch_docs,
                metadatas=batch_metas,
                embeddings=embeddings,
            )

    return {
        "processed": len(records),
        "collection_count": collection.count(),
        "persist_directory": str(target_dir),
        "collection_name": collection_name,
    }


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for ChromaDB ingestion."""
    parser = argparse.ArgumentParser(
        description="Ingest processed financial news into ChromaDB with stable article IDs."
    )
    parser.add_argument("--input", type=Path, default=INPUT_JSON, help="Processed JSON snapshot path.")
    parser.add_argument(
        "--persist-dir",
        type=Path,
        default=CHROMA_PERSIST_DIR,
        help="Target ChromaDB persistence directory.",
    )
    parser.add_argument(
        "--collection",
        default=COLLECTION_NAME,
        help="Target ChromaDB collection name.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help="Number of records per ChromaDB upsert batch.",
    )
    parser.add_argument(
        "--device",
        default="auto",
        help="Embedding device ('auto', 'cpu', or 'cuda').",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Delete and recreate the target collection before ingesting (use for legacy generated-ID indexes).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> dict[str, Any]:
    """Run CLI ingestion and print a concise summary."""
    args = parse_args(argv)
    summary = ingest_news(
        input_path=args.input,
        persist_directory=args.persist_dir,
        collection_name=args.collection,
        batch_size=args.batch_size,
        device=args.device,
        reset=args.reset,
    )
    print(
        f"Ingested {summary['processed']} articles into collection "
        f"'{summary['collection_name']}' at {summary['persist_directory']} "
        f"(total records: {summary['collection_count']})."
    )
    return summary


if __name__ == "__main__":
    main()
