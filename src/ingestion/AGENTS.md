# News ingestion

Each stage is a standalone script. Paths in the table are relative to the repository root. Use the stage that owns the artifact you need.

| Script | Reads | Writes and operational details |
| --- | --- | --- |
| [collect_news.py](collect_news.py) | Finnhub company news, `FINNHUB_API_KEY`, existing raw snapshot | Merges by article ID into the raw archive. Starts two days before the last successful query date and collects through the current Vietnam calendar date. Override the end with `--through YYYY-MM-DD`. |
| [sentiment_inference.py](sentiment_inference.py) | Raw and processed snapshots, local checkpoint or `--published` | Classifies new or changed text and refreshes ticker membership. Selects CPU or CUDA at runtime. |

## Daily refresh

When the entire query window returns zero rows, the collector waits 1, 3 and 5 minutes between probe rounds. AAPL, MSFT and NVDA probe the overlapping window without the disk cache. A nonempty probe starts a fresh sweep of every ticker and day. Only a nonempty sweep permits snapshot writes, even if every row already exists. After exhaustion the job fails before inference or publication and keeps the old cursor. The cursor is replaced atomically after the archive and requested report are written.

For a gap behind the cursor, supply the optional UTC `backfill_from` date to **Collect Finnhub news** on main. Choose a date one to seven days before the cursor. The collector keeps at least the usual two-day overlap. This bypasses the disk cache and does not move the cursor backward. See [automatic recovery](../../docs/MONITORING_OBSERVER.md#automatic-collection-recovery).

Cloud Scheduler starts the **news-collector** Cloud Run Job at 18:30 America/New_York daily (05:30 the next day in Vietnam during US daylight saving time and 06:30 during standard time). The **Collect Finnhub news** workflow provides manual recovery on `main`. The job reads `FINNHUB_API_KEY` from Secret Manager, queries all 15 configured symbols (Finnhub uses `BRK.B` for the site’s `BRK-B`), and commits the raw snapshot, processed snapshot, and last queried date together. Research publication uses the latest completed U.S. equity session covered by the query and the finalized collection time as its cutoff. The query must start after the session closes. Weekends and exchange holidays produce no new session, and repeated runs skip already published, fresh assessments. Its Git push triggers **Test and publish**, which tests and deploys the snapshot to Cloudflare Pages. A missed run catches up from the stored date. Finnhub can return zero stories for a symbol. When a tracked company returns 250 or more rows for one UTC day, the collector checks archived headlines and that company’s configured peer feeds for the same day. It logs separate counts for new IDs and existing articles linked to the ticker. Shared feeds are fetched once per day.

For a local refresh run `python src/ingestion/collect_news.py` followed by `python src/ingestion/sentiment_inference.py --published`. The collector accepts the environment variable or the ingestion directory’s `.env` file (requires python-dotenv). The published classifier uses the pinned project FinBERT revision. Historical labels created with the earlier local checkpoint retain their original scores.

In CI, `collect_news.py --report <path>` and `sentiment_inference.py --report <path> --history data/raw/collection_runs.jsonl --github-summary` record per-run telemetry (new IDs, linked existing articles, per-ticker counts, sentiment distribution, notable headlines, and anomaly flags) to `data/raw/collection_runs.jsonl` and `$GITHUB_STEP_SUMMARY`. When snapshot and cursor files are unchanged, `collect-news.yml` still commits the run record without dispatching `ci.yml`.

At the scheduled start, the Vietnam cursor is one date ahead of UTC. The two-day overlap lets the next run revisit a full UTC day for late arrivals. The low-volume check adds new article counts across runs on the same New York date and compares that total with up to 14 earlier dates of the same type (weekday or weekend). A manual run before 18:30 New York time contributes to the daily count. The comparison waits for the regular collection, and dates with only early manual runs stay out of the baseline. Empty feeds, zero additions, caps and API retries are still checked per run.

## Data contract

The base JSON files hold articles through May 2026. Later articles live in sibling files named `<stem>.YYYY-MM.json`. Each file is keyed by Finnhub article ID. Use `read_snapshot(base_path)` from `src.ingestion.snapshot` to load the complete archive. A raw article has `title`, `summary`, `pubDate`, `publisher`, `link`, and an `affected_tickers` list. The processed version adds `sentiment` and `sentiment_score`. Preserve articles shared by multiple tickers. Publication timestamps use Vietnam time (UTC+7) without an offset. Finnhub query dates use UTC. New predictions record their checkpoint in `sentiment_model`.

For recovered articles, `ticker_evidence.<ticker>` records associations identified from a headline. The company names, ticker matching rules, and peer lists are in [capped_news.py](capped_news.py). Its `finnhub_source_symbols` identifies the company feeds that supplied the story. The original Finnhub article ID and source link identify each record.

The raw and processed snapshots are tracked. Keep local checkpoints out of Git. The published Archive Replay reads the processed files through [the frontend snapshot loader](../../frontend/snapshot.js).
