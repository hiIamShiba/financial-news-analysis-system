"""Inspect ChromaDB collections, metadata schema, and record ID stability."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Sequence

import chromadb


BASE_DIR = Path(__file__).resolve().parents[2]
CHROMA_PERSIST_DIR = BASE_DIR / "data" / "chroma_db"
COLLECTION_NAME = "financial_news"


def inspect_chroma_db(
    path: str | Path = CHROMA_PERSIST_DIR,
    collection_name: str | None = COLLECTION_NAME,
    sample_size: int = 3,
) -> dict[str, Any]:
    """Inspect ChromaDB collections and report counts, metadata keys, and ID stability."""
    persist_path = Path(path)
    client = chromadb.PersistentClient(path=str(persist_path))
    collections = client.list_collections()

    if not collections:
        print(f"Không tìm thấy collection nào trong database tại {persist_path}.")
        return {"path": str(persist_path), "collections": []}

    available_names = [col.name for col in collections]
    if collection_name is not None:
        if collection_name not in available_names:
            print(
                f"Không tìm thấy collection '{collection_name}' tại {persist_path}. "
                f"Collections hiện có: {', '.join(available_names)}"
            )
            return {"path": str(persist_path), "collections": []}
        target_names = [collection_name]
    else:
        target_names = available_names

    print(f"--- Kiểm tra {len(target_names)} collection(s) tại {persist_path} ---")
    summaries: list[dict[str, Any]] = []

    for name in target_names:
        collection = client.get_collection(name=name)
        count = collection.count()
        print(f"\n[Collection Name]: {name}")
        print(f" - Số lượng bản ghi: {count}")

        metadata_keys: list[str] = []
        sample_ids: list[str] = []
        has_legacy_ids = False

        if count > 0 and sample_size > 0:
            sample = collection.get(limit=sample_size, include=["documents", "metadatas"])
            sample_ids = [str(doc_id) for doc_id in (sample.get("ids") or [])]
            metadatas = sample.get("metadatas") or []
            documents = sample.get("documents") or []

            if metadatas and metadatas[0]:
                metadata_keys = sorted(metadatas[0].keys())
                print(f" - Metadata keys (Dùng để lọc): {metadata_keys}")
            else:
                print(" - Metadata keys: Không có metadata")

            print(" - Nội dung mẫu (Document):")
            for index, (doc_id, doc, raw_meta) in enumerate(zip(sample_ids, documents, metadatas), start=1):
                meta = raw_meta or {}
                expected_news_id = meta.get("news_id")
                if expected_news_id is None or str(doc_id) != str(expected_news_id):
                    has_legacy_ids = True

                tickers_display = meta.get("affected_tickers") or meta.get("ticker", "N/A")
                pub_date = meta.get("pubDate", "N/A")
                preview = (doc or "")[:100].replace("\n", " ")
                print(
                    f" {index}. [id={doc_id} | news_id={expected_news_id} | {pub_date} | "
                    f"tickers={tickers_display}] {preview}..."
                )

            if has_legacy_ids:
                print(
                    " - ⚠️ Phát hiện bản ghi có Chroma ID khác news_id (legacy generated ID). "
                    "Hãy chạy `python src/ingestion/chroma_ingestion.py --reset` để dựng lại index."
                )
        elif count == 0:
            print(" - Collection này đang trống.")

        summaries.append(
            {
                "name": name,
                "count": count,
                "metadata_keys": metadata_keys,
                "sample_ids": sample_ids,
                "has_legacy_ids": has_legacy_ids,
            }
        )

    return {"path": str(persist_path), "collections": summaries}


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for inspecting ChromaDB."""
    parser = argparse.ArgumentParser(description="Inspect ChromaDB collection schema and sample records.")
    parser.add_argument(
        "--persist-dir",
        type=Path,
        default=CHROMA_PERSIST_DIR,
        help="ChromaDB persistence directory.",
    )
    parser.add_argument(
        "--collection",
        default=COLLECTION_NAME,
        help="ChromaDB collection name to inspect.",
    )
    parser.add_argument(
        "--all-collections",
        action="store_true",
        help="Inspect every collection in the persistence directory.",
    )
    parser.add_argument(
        "--sample-size",
        type=int,
        default=3,
        help="Number of sample records to inspect per collection.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> dict[str, Any]:
    """Run ChromaDB inspection from the command line."""
    args = parse_args(argv)
    target_collection = None if args.all_collections else args.collection
    return inspect_chroma_db(
        path=args.persist_dir,
        collection_name=target_collection,
        sample_size=args.sample_size,
    )


if __name__ == "__main__":
    main()
