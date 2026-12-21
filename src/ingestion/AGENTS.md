# News ingestion

Each stage is a standalone script. Paths in the table are relative to the repository root. Use the stage that owns the artifact you need.

| Script | Reads | Writes and operational details |
| --- | --- | --- |
| [collect_news.py](collect_news.py) | Finnhub company news, `FINNHUB_API_KEY`, existing raw snapshot | Merges by article ID into the raw archive. Starts one day before the last successful query date and collects through the current Vietnam calendar date. Override the end with `--through YYYY-MM-DD`. |
| [sentiment_inference.py](sentiment_inference.py) | Raw and processed snapshots, local checkpoint or `--published` | Classifies new or changed text and refreshes ticker membership. Selects CPU or CUDA at runtime. |
| [chroma_ingestion.py](chroma_ingestion.py) | Processed snapshot and MiniLM embeddings | Upserts collection `financial_news` in `data/chroma_db` using source `news_id` as the Chroma record ID. Selects CUDA when available, otherwise CPU (override via `--device`). |

## Daily refresh

When the entire query window returns zero rows, the collector waits 1, 3 and 5 minutes between probe rounds. AAPL, MSFT and NVDA probe the overlapping window without the disk cache. A nonempty probe starts a fresh sweep of every ticker and day. Only a nonempty sweep permits snapshot writes, even if every row already exists. After exhaustion the job fails before inference or publication and keeps the old cursor. The cursor is replaced atomically after the archive and requested report are written.

For a gap behind the cursor, supply the optional UTC `backfill_from` date to **Collect Finnhub news** on main. The start can extend the standard overlap by up to six days. This bypasses the disk cache and does not move the cursor backward. See [automatic recovery](../../docs/MONITORING_OBSERVER.md#automatic-collection-recovery).

Cloud Scheduler starts the **news-collector** Cloud Run Job at 18:30 America/New_York daily (05:30 the next day in Vietnam during US daylight saving time and 06:30 during standard time). The **Collect Finnhub news** workflow provides manual recovery on `main`. The job reads `FINNHUB_API_KEY` from Secret Manager, queries all 15 configured symbols (Finnhub uses `BRK.B` for the site’s `BRK-B`), and commits the raw snapshot, processed snapshot, and last queried date together. Research publication uses the latest completed U.S. equity session covered by the query and the finalized collection time as its cutoff. The query must start after the session closes. Weekends and exchange holidays produce no new session, and repeated runs skip already published, fresh assessments. Its Git push triggers **Test and publish**, which tests and deploys the snapshot to Cloudflare Pages. A missed run catches up from the stored date. Finnhub can return zero stories for a symbol. When a tracked company returns 250 or more rows for one UTC day, the collector checks archived headlines and that company’s configured peer feeds for the same day. It logs separate counts for new IDs and existing articles linked to the ticker. Shared feeds are fetched once per day.

For a local refresh run `python src/ingestion/collect_news.py` followed by `python src/ingestion/sentiment_inference.py --published`. The collector accepts the environment variable or the ingestion directory’s `.env` file (requires python-dotenv). The published classifier uses the pinned project FinBERT revision. Historical labels created with the earlier local checkpoint retain their original scores.

In CI, `collect_news.py --report <path>` and `sentiment_inference.py --report <path> --history data/raw/collection_runs.jsonl --github-summary` record per-run telemetry (new IDs, linked existing articles, per-ticker counts, sentiment distribution, notable headlines, and anomaly flags) to `data/raw/collection_runs.jsonl` and `$GITHUB_STEP_SUMMARY`. When snapshot and cursor files are unchanged, `collect-news.yml` still commits the run record without dispatching `ci.yml`.

## Data contract

The base JSON files hold articles through May 2026. Later articles live in sibling files named `<stem>.YYYY-MM.json`. Each file is keyed by Finnhub article ID. Use `read_snapshot(base_path)` from `src.ingestion.snapshot` to load the complete archive. A raw article has `title`, `summary`, `pubDate`, `publisher`, `link`, and an `affected_tickers` list. The processed version adds `sentiment` and `sentiment_score`. Preserve articles shared by multiple tickers. Publication timestamps use Vietnam time (UTC+7) without an offset. Finnhub query dates use UTC. New predictions record their checkpoint in `sentiment_model`.

For recovered articles, `ticker_evidence.<ticker>` records associations identified from a headline. The company names, ticker matching rules, and peer lists are in [capped_news.py](capped_news.py). Its `finnhub_source_symbols` identifies the company feeds that supplied the story. The original Finnhub article ID and source link identify each record.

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

Confirm that collection `financial_news` matches the record count in `data/processed/news_with_sentiment.json`, includes `affected_tickers` and `ticker_*` metadata keys, and shows matching `id` and `news_id` values without a legacy-ID warning.
