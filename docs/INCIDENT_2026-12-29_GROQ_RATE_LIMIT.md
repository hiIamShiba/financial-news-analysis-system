# Groq rate limit and recovery market-data gap in the December 28 research run

**December 28, 2026 U.S. trading session** · Daily research for all 15 tracked securities

**Status as of December 29, 2026** · All 15 December 28 research reports are recovered, published, and verified in production. `research_provider_warning` is cleared.

## Summary

Attempt #35 ([Cloud Run execution `news-collector-grmzt`](https://console.cloud.google.com/run/jobs/executions/details/us-central1/news-collector-grmzt?project=deft-observer-517316-u7), Dec 28 23:30 UTC / Dec 29 06:30 ICT, commit `c91b72e`) collected 146 new articles and verified production publication, but logged `research_provider_warning` with 8 valid reports and 7 unavailable assessments.

* **Affected provider:** **Groq** (`qwen/qwen3.8-27b`, free tier). Finnhub collection (`60` requests, `0` retries) and Yahoo Finance (`market.status == "ok"` across all 15 tickers) both succeeded during Attempt #35.
* **Impact:** `AAPL`, `MSFT`, `NVDA`, `GOOGL`, `AMZN`, `META`, `TSLA`, and `BRK-B` published valid assessments. Ticker #9 (`LLY`) hit Groq HTTP 429 across all 3 attempts (`max_retries=2`), tripping the single-strike batch circuit breaker and leaving `LLY`, `V`, `JPM`, `WMT`, `JNJ`, `MA`, and `PG` with `assessment_status: "unavailable"`, `assessment: null`, and gap `provider_rate_limited`.
* **Prior occurrence:** The same pattern occurred on December 22 (`news-collector-l4kw9`, commit `135d570`), where ticker #12 (`WMT`) tripped the circuit breaker and left 4 reports unavailable (`WMT`, `JNJ`, `MA`, `PG`).
* **Secondary finding during recovery:** During the first manual recovery run ([`52432895206`](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/52432895206), commit `a0d65ec`), Yahoo Finance transiently returned `close: null` for `2026-12-28` across tickers while `meta.regularMarketPrice` retained the close. Because the publisher only looked at earlier sessions when repairing missing closes, it discarded the already-published, verified `2026-12-28` closes from `c91b72e` and abstained deterministically on all 7 retried tickers.

## Timeline

| UTC | ICT (UTC+7) | Event |
| --- | --- | --- |
| Dec 22, 23:35:34–23:53:36 | Dec 23, 06:35–06:53 | Prior occurrence (`news-collector-l4kw9`): 11 valid, 4 unavailable (`WMT`, `JNJ`, `MA`, `PG`), `provider_failures: 4`. |
| Dec 28, 23:30:23 | Dec 29, 06:30:23 | Attempt #35 (`news-collector-grmzt`) launched on Cloud Run. |
| Dec 28, 23:32:08–23:33:28 | Dec 29, 06:32–06:33 | Finnhub collection passed (`146` new IDs, `60` requests, `0` retries, 1 `zero_new` warning on `BRK-B`). |
| Dec 28, 23:33:28–23:35:48 | Dec 29, 06:33–06:35 | FinBERT classification passed (`146/146` scored, `0` invalid, IDs match). |
| Dec 28, 23:35:48–23:46:22 | Dec 29, 06:35–06:46 | Research finished in `634.25s` (`10m 34s`) with `research_provider_warning`: `8` valid, `7` invalid, `7` provider failures, `0` missing. |
| Dec 28, 23:46:26 | Dec 29, 06:46:26 | Snapshot pushed as commit `c91b72e`; production verified at `23:48:47Z`. |
| Dec 29, ~02:14 | Dec 29, ~09:14 | Live probe against Groq `qwen/qwen3.8-27b` confirmed free-tier limits (`x-ratelimit-limit-requests: 100`, `x-ratelimit-limit-tokens: 8000`) and measured `LLY` at `3,195` total tokens (`2,227` prompt + `968` completion). |
| Dec 29, 02:23:09–02:25:52 | Dec 29, 09:23–09:25 | Commit `6ae5c9e` pushed (Groq 429/5xx handling, cooldown circuit breaker, sanitized diagnostics, warning summary fix); CI [`52432633757`](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/52432633757) passed. |
| Dec 29, 02:25:08–02:27:33 | Dec 29, 09:25–09:27 | First recovery `collect-news.yml` run [`52432895206`](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/52432895206) pushed `a0d65ec`. Exposed Yahoo Finance `close: null` for `2026-12-28` (`provider_failures: 7`, `0` Groq calls). |
| Dec 29, 02:31:03–02:34:20 | Dec 29, 09:31–09:34 | Commit `943104c` pushed (verified same-session close restoration from indexed/historical bundles); CI [`52433672833`](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/52433672833) passed. |
| Dec 29, 02:33:40–02:42:44 | Dec 29, 09:33–09:42 | Second recovery `collect-news.yml` run [`52434015625`](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/52434015625) (Attempt #37) passed with `research_complete` (`15/15` valid, `8` reused, `0` invalid, `0` provider failures, `0` missing) and pushed `3dad206`. |
| Dec 29, 02:42:41–02:44:59 | Dec 29, 09:42–09:44 | CI [`52435182639`](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/52435182639) deployed `3dad206` to Cloudflare Pages and passed `Verify production files`. |
| Dec 29, 02:45:42–02:46:45 | Dec 29, 09:45–09:46 | Observer run [`52435526778`](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/52435526778) (`publish=true`) updated `status.json`. |

## Root cause analysis

### 1. Groq HTTP 429 on `LLY` during Attempt #35

All 8 earlier tickers (`AAPL` through `BRK-B`) published complete assessments using `qwen/qwen3.8-27b` with `market.status == "ok"`. The remaining 7 tickers (`LLY`, `V`, `JPM`, `WMT`, `JNJ`, `MA`, `PG`) recorded `provider_rate_limited`. Because the research stage ran for `634.25s` total—`8 × 65s = 520s` of inter-ticker pacing plus roughly `28s` of LLM/market latency—the remaining `<= 86s` across 2 retry sleeps on `LLY` shows `Retry-After` was absent or under 60 seconds.

The exact HTTP 429 headers and error body from Attempt #35 were not retained in Cloud Run logs because `publish_research.py` did not emit sanitized provider diagnostics when `MONITOR_RESEARCH_SUMMARY` was enabled. The live probe afterward confirmed the account's current Groq free-tier limits for `qwen/qwen3.8-27b` are 100 RPD and 8,000 TPM (aligned with mid-December 2026 free-tier limits of 10 RPM / 100 RPD / 8,000 TPM / 200,000 TPD), with a single `LLY` prompt consuming `3,195` total tokens.

### 2. Pipeline error-handling and monitoring amplifiers

1. **Aggressive single-strike circuit breaker (`src/app/publish_research.py`):** A single transient/per-minute 429 opened the batch circuit breaker immediately and skipped all 6 remaining tickers (`V`, `JPM`, `WMT`, `JNJ`, `MA`, `PG`).
2. **Incomplete 429/5xx handling (`src/app/assessment_pipeline.py`):** `_parse_retry_after_seconds` ignored `x-ratelimit-reset-*` headers and body `"try again in ..."` hints, truncated fractional seconds via `int(float(...))`, capped waits at `60s` even for daily quota exhaustion (wasting retries), and did not retry transient HTTP 5xx responses on a single key.
3. **Missing private diagnostics (`src/app/publish_research.py`):** Under `MONITOR_RESEARCH_SUMMARY`, provider failure metadata was suppressed from job logs.
4. **Masked warning reason (`src/ingestion/monitor_summary.py`):** `"Research completed with warnings"` was omitted from top-level `reasons` whenever `warn_count > 0`, hiding `research_warning` behind `collection_warnings` (`BRK-B` `zero_new`) on Attempt #35.
5. **Same-session market-close regression (`src/app/dashboard_market.py`, `src/app/publish_research.py`):** During the first recovery sweep (`52432895206`), Yahoo Finance returned `close: null` for `2026-12-28` across tickers. `_prior_market()` only checked earlier sessions (`day < session_date`) and `_restore_missing_closes()` refused to restore `target` when absent from `current`, discarding the verified post-close `2026-12-28` observations already saved in `c91b72e`.

## Corrective actions

### Commit `6ae5c9e` — Groq rate-limit handling, circuit breaker, and warning visibility

* [`src/app/assessment_pipeline.py`](../src/app/assessment_pipeline.py): Added `_parse_duration_seconds`, `_parse_int_header`, and `_classify_groq_429` to parse `Retry-After`, `x-ratelimit-reset-*`, `x-ratelimit-remaining-*`, and in-memory error body hints without logging raw bodies or secrets. Daily quota exhaustion (`tokens_per_day`, `requests_per_day`, or wait `> 300s`) now fails fast after rotating through backup keys; transient 429 and 5xx responses retry with header-guided backoff (capped at `90s` for 429, `30s` for 5xx). Attached allowlisted `provider_diagnostic` metadata to `rate_limited` and `outage` results (and preserved it across percentage-correction attempts).
* [`src/app/publish_research.py`](../src/app/publish_research.py): Added `_emit_provider_diagnostic` emitting strictly allowlisted JSON scalar fields to private job logs under `MONITOR_RESEARCH_SUMMARY`. Updated `publish_batch` so a transient per-minute/capacity 429 sleeps a cooldown and probes the next ticker, opening the circuit breaker only after 2 consecutive transient failures—while daily quota exhaustion or unclassified `GroqRateLimitError` still trips immediately.
* [`src/ingestion/monitor_summary.py`](../src/ingestion/monitor_summary.py): Included `"Research completed with warnings"` whenever the research stage reason is `research_provider_warning` or `research_invalid_reports`, even when collection warnings are also present.
* Tests: Added unit tests in [`tests/test_assessment_pipeline.py`](../tests/test_assessment_pipeline.py), [`tests/test_publish_research.py`](../tests/test_publish_research.py), and [`tests/test_monitor_health.py`](../tests/test_monitor_health.py).

### Commit `943104c` — Verified same-session market close restoration

* [`src/app/dashboard_market.py`](../src/app/dashboard_market.py): Extended `_restore_missing_closes` to allow restoring missing target/interior closes from a compatible, verified **same-session** (`prior.session_date == target`) `market.status == "ok"` bundle fetched at or after `us_session_close(target)` and at or before `cutoff`, while preserving all overlapping-price, currency, basis, provider, and corporate-action checks. Earlier sessions still can never supply the target session's close.
* [`src/app/publish_research.py`](../src/app/publish_research.py): Updated `_prior_market` (via `_load_complete_market`) to prefer a verified complete same-session bundle from `index.json` or `.history.json` before falling back to earlier indexed releases.
* Tests: Added `test_same_session_missing_close_recovered_from_prior_same_session_history` (with negative safety checks for splits, pre-close snapshots, future cutoffs, and earlier sessions) in [`tests/test_publish_research.py`](../tests/test_publish_research.py).

## Verification results

### Offline checks

* AST syntax parse (`src/`): `25` modules parsed cleanly.
* Snapshot ID parity: `134,555` matching article IDs between raw and processed snapshots.
* Shadow and credential leakage check (`data/fixtures/reports`, `data/published`): `301` public report JSON files clean (`0` leaks).
* Python offline unit tests (`python -m unittest discover -s tests -v`): `242` passed (`OK (skipped=1)`).
* Frontend build and tests (`npm test` in `frontend/`): `54` passed (`0` failed).
* Offline same-session replay across all 7 December 28 tickers (`LLY`, `V`, `JPM`, `WMT`, `JNJ`, `MA`, `PG`): all 7 restored `market.status == "ok"` with exact 5- and 20-session returns.

### Production recovery and live status

* Recovery workflow [`52434015625`](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/52434015625) (Attempt #37, commit `3dad206`) completed in `8m 56s`:
  * `collection`: `passed` (`collected`, `15/15` tickers queried, `0` retries, `0` new IDs)
  * `classification`: `skipped` (`no_text_to_score`, `ids_match: true`)
  * `research`: `passed` (`research_complete`, `expected_reports: 15`, `valid_reports: 15`, `reused_reports: 8`, `missing_reports: 0`, `invalid_reports: 0`, `provider_failures: 0`, `409.06s`)
  * `snapshot`: `passed` (`snapshot_pushed`, `3dad2068defa18a2ac2d7dd72b1c05ad2706ad92`)
* All 15 December 28 bundles in `data/published/research/v1/*/index.json` verified `assessment_status: "published"`, `market.status: "ok"`, complete 5- and 20-session returns, valid stances, and `gaps: []`.
* CI workflow [`52435182639`](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/52435182639) deployed `3dad206` to Cloudflare Pages and passed `Verify production files`.
* Observer workflow [`52435526778`](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/52435526778) (`publish=true`) updated [`status.json`](https://financial-news-status.tuthephong4629.workers.dev/status.json) at `2026-12-29T02:45:42Z`:
  * `stages.research`: `passed` (`research_complete`, `15/15` valid, `0` invalid, `0` provider failures, `0` missing)
  * `stages.publication`: `passed` (`production_verified`, `2026-12-29T02:44:59Z`)
  * `open_incidents`: `[]` (`0` open incidents)
  * `research_provider_warning`: **cleared**
  * Top-level `health`: **`degraded`** solely with `reasons: ["collection_warnings"]` — caused by 4 `zero_new` warnings (`LLY` 17 rows, `V` 13 rows, `JNJ` 11 rows, `MA` 8 rows) on the repeated off-hours manual sweep over `2026-12-27..2026-12-29` (the other 11 tickers were downgraded to `info`). These warnings are retained intentionally per [`docs/INCIDENT_2026-12-28_FINNHUB.md`](INCIDENT_2026-12-28_FINNHUB.md); top-level health is expected to return to `operational` on the next scheduled run (`2026-12-29T23:30:00Z` / Dec 30 06:30 ICT).
