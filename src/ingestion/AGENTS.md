# News ingestion

Each stage is a standalone script. Paths in the table are relative to the repository root. Use the stage that owns the artifact you need.

| Script | Reads | Writes and operational details |
| --- | --- | --- |
| [collect_news.py](collect_news.py) | Finnhub company news, `FINNHUB_API_KEY`, existing raw snapshot | Merges by article ID into `data/raw/bert_news_db.json`. Collection runs at import time. Dates and tickers are hard-coded. |
| [sentiment_inference.py](sentiment_inference.py) | Raw snapshot and local `model/finbert_fine_tuned` | Rewrites `data/processed/news_with_sentiment.json` with FinBERT predictions. Selects CPU or CUDA at runtime. |
| [chroma_ingestion.py](chroma_ingestion.py) | Processed snapshot and MiniLM embeddings | Upserts collection `financial_news` in `data/chroma_db` using source `news_id` as the Chroma record ID. Selects CUDA when available, otherwise CPU (override via `--device`). |

## Data contract

Both JSON files are objects keyed by Finnhub article ID. A raw article has `title`, `summary`, `pubDate`, `publisher`, `link`, and an `affected_tickers` list. The processed version adds `sentiment` and `sentiment_score`. Preserve articles shared by multiple tickers. Publication timestamps are strings produced using local time with no timezone offset.

The Chroma writer embeds `title` plus `summary`, stores `affected_tickers` as comma-separated text, and adds exact-membership boolean flags (`ticker_<SYMBOL>`, such as `ticker_AAPL` and `ticker_BRK_B`) so utilities like [retrieve_database.py](../app/retrieve_database.py) can filter exact tickers without substring collisions. Each record uses `str(news_id)` as its Chroma ID and `collection.upsert(...)` so repeated runs update metadata in place instead of creating duplicates.

The raw and processed snapshots are tracked. The index and checkpoint are local, Git-ignored assets. When testing index changes, point the writer at a disposable directory (`--persist-dir`) and use a small sample (`--input`). Compare IDs, ticker membership, and counts after two imports to check repeatability.

## Rebuilding a legacy generated-ID index

Older runs of `chroma_ingestion.py` called `add_documents` without supplying `ids`, which left `data/chroma_db` populated with random generated UUIDs. Upserting by `news_id` into that legacy collection cannot deduplicate the existing UUID records in place.

To rebuild `data/chroma_db` cleanly from the tracked processed snapshot (run from the repository root):

```bash
python src/ingestion/chroma_ingestion.py --reset
```

Add `--device cpu` if you want to force CPU embedding generation. You can also remove `data/chroma_db` first and run `python src/ingestion/chroma_ingestion.py`.

Verify the rebuilt index with the inspection utility:

```bash
python src/app/check_data_type.py
```

Confirm that collection `financial_news` reports 33,178 records (matching `data/processed/news_with_sentiment.json`), includes `affected_tickers` and `ticker_*` metadata keys, and shows matching `id` and `news_id` values without a legacy-ID warning.
