# News ingestion

Each stage is a standalone script. Paths in the table are relative to the repository root. Use the stage that owns the artifact you need.

| Script | Reads | Writes and operational details |
| --- | --- | --- |
| [collect_news.py](collect_news.py) | Finnhub company news, `FINNHUB_API_KEY`, existing raw snapshot | Merges by article ID into `data/raw/bert_news_db.json`. Collection runs at import time. Dates and tickers are hard-coded. |
| [sentiment_inference.py](sentiment_inference.py) | Raw snapshot and local `model/finbert_fine_tuned` | Rewrites `data/processed/news_with_sentiment.json` with FinBERT predictions. Selects CPU or CUDA at runtime. |
| [chroma_ingestion.py](chroma_ingestion.py) | Processed snapshot and MiniLM embeddings | Writes `financial_news` in `data/chroma_db`. The embedding configuration selects CUDA. Existing processed data is sufficient to start at this stage. |

## Data contract

Both JSON files are objects keyed by Finnhub article ID. A raw article has `title`, `summary`, `pubDate`, `publisher`, `link`, and an `affected_tickers` list. The processed version adds `sentiment` and `sentiment_score`. Preserve articles shared by multiple tickers. Publication timestamps are strings produced using local time with no timezone offset.

The index embeds title plus summary and flattens ticker membership into a comma-separated metadata string. Coordinate schema changes with the [active application reader](../app/sentiment_analyzer.py). The source ID is metadata only. Repeated calls to `add_documents` can add duplicate records because the writer supplies no stable Chroma IDs.

The raw and processed snapshots are tracked. The index and checkpoint are local, Git-ignored assets. When testing index changes, point the writer at a disposable directory and use a small sample. Compare IDs, ticker membership, and counts after two imports to check repeatability.
