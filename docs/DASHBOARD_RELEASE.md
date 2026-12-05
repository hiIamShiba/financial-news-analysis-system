# Ticker Research Dashboard — Release & Operations Record

This document covers Agent 2's news selection, assessment validation, atomic publication, rollback, telemetry, and evaluation deliverables for the Ticker Research Dashboard.

## 1. Release Status & Public Stance Policy

- **Engineering Complete:** Yes. The point-in-time brief selector (`src/app/company_brief.py`), assessment validator (`src/app/assessment_pipeline.py`), idempotent publisher and rollback (`src/app/publish_research.py`), CLI/Streamlit adapters (`src/app/main_agent.py`, `src/app/live_ui.py`), CI checks, and Gate A/B evaluator (`evaluation/dashboard_eval.py`) are implemented and tested offline.
- **Public Stance Approved:** **RESEARCH PREVIEW (Gate A/B Pending)**. Published assessments render publicly with the amber `Research preview · Gate A/B pending (not investment advice)` badge (`gate_status: "pending"`) while Gate A human claim adjudication and Gate B's 60-session prospective forward paper run remain in progress. Once both gates pass, passing `--gate-verified` to `publish_research.py` flips published bundles to `gate_status: "verified"` (`Verified · Gate A & B passed`). See [DASHBOARD_SCORECARD.md](DASHBOARD_SCORECARD.md).

## 2. First Handoff Report Fixtures (`data/fixtures/reports/research/v1/`)

Key-free Version 1 contract fixtures built from real December 2026 articles in `data/processed/news_with_sentiment.2026-12.json` and `px:{TICKER}:{YYYY-MM-DD}:close` observation IDs:

| Ticker | Sessions | Purpose |
| --- | --- | --- |
| `AAPL` | `2026-12-04`, `2026-12-03` | Two-session replay with a day-2 material update (`144364843`, `144364163`, `144360287`), `assessment_status: "withheld"`, `assessment: null`. |
| `MSFT` | `2026-12-04` | Offline demo sample (`is_demo_sample: true`, `assessment_status: "published"`) with a validated `Wait` stance citing `#obs-...` and `#article-...` evidence IDs, counterevidence, limitations, reconsideration, and separate `subsequent_outcome`. |
| `BRK-B` | `2026-12-04` | Quiet-week empty-news degraded bundle (`articles: []`, `events: []`, `assessment_status: "unavailable"`, gap `no_qualifying_events`). |
| `NVDA` | `2026-12-04` | Model-outage degraded bundle (`market`, `articles`, and `events` populated and cited; `assessment_status: "unavailable"`, gap `model_outage`). |

## 3. Publication, Rollback, and Shadow Isolation

- **Shadow isolation:** Private LLM responses, prompt/schema/policy revisions, token usage, cost estimates, and withheld shadow stances are written only under `data/shadow/` (ignored in `.gitignore`). Public artifacts under `data/published/research/v1/` are passed through `to_public_bundle` and `find_shadow_leakage` before atomic `os.replace`.
- **Idempotent publication:** `bundle_id` is deterministically derived from `(ticker, session_date, input_revision_hash)`. Re-running `publish_ticker_session` with identical inputs skips the LLM call and leaves both the immutable bundle and `index.json` untouched.
- **Lockfile & partial-failure safety:** `publish_ticker_session` acquires `data/shadow/locks/{ticker}_{session_date}.lock` before processing. Validation, leakage, or bundle-write errors abort before touching `index.json`.
- **Rollback:** `rollback_ticker(publish_dir, ticker, target_bundle_id=None)` atomically restores the prior `index.json` release (or targets a specific immutable `bundle_id`) without deleting immutable `bundles/*.json` artifacts.
- **Telemetry:** `publish_batch` appends per-run metrics to `data/shadow/telemetry/pipeline_runs.jsonl` (covered tickers, missing sessions, provider latency and failures, cache hits, LLM token usage and daily cost, invalid reports, abstention reasons, and `missed_scheduled_run` / `daily_budget_breached` alerts).

## 4. Reproducible Commands

```powershell
# Run Agent 2 offline test suite + replay & news store regression tests
.\.venv\Scripts\python.exe -m unittest tests/test_company_brief.py tests/test_assessment_pipeline.py tests/test_publish_research.py tests/test_dashboard_eval.py tests/test_news_store.py tests/test_replay_ui.py -v

# Regenerate the dated Gate A / Gate B scorecard against the v1 fixtures
.\.venv\Scripts\python.exe evaluation/dashboard_eval.py --publish-dir data/fixtures/reports --scorecard docs/DASHBOARD_SCORECARD.md

# Publish idempotent bundles for a session date (Gate A/B pending research preview)
.\.venv\Scripts\python.exe src/app/publish_research.py --dates 2026-12-04 --market-provider yfinance --allow-public-stance --llm-delay-seconds 8.0 --publish-dir data/published --shadow-dir data/shadow

# Flip badge to "Verified · Gate A & B passed" once Gate A human review and Gate B pass
.\.venv\Scripts\python.exe src/app/publish_research.py --dates 2026-12-04 --market-provider yfinance --allow-public-stance --gate-verified --llm-delay-seconds 8.0 --publish-dir data/published --shadow-dir data/shadow
```

## 5. CI & Scheduled Workflows

- `.github/workflows/ci.yml`:
  - `offline-checks` verifies Python AST syntax across `src/`, `evaluation/`, `tests/`, snapshot article ID parity, zero shadow/credential leakage across `data/fixtures/reports` and `data/published`, and runs `python -m unittest discover -s tests -p "test_*.py" -v`.
  - `public-replay` and `publish` upload and deploy `frontend/dist/` alongside `frontend/functions/` (when present) to Cloudflare Pages.
- `.github/workflows/collect-news.yml`:
  - Runs an idempotent post-collection publication step with `--allow-public-stance --llm-delay-seconds 8.0` (`gate_status: "pending"` until `--gate-verified` is enabled after Gate A & Gate B pass) and stages only `data/published/research/v1` (never `data/shadow/`).

## 6. Security & Free-Tier Rate-Limit Runbook

### Free-Tier Quota Protection (Finnhub & Groq)
- **Cloudflare Edge Cache + Single-Flight Coalescing (`frontend/functions/api/quote.js`, `frontend/lib/quote-handler.js`):**
  - `GET /api/quote?ticker=...` caches `status: "ok"` responses in Cloudflare's shared POP cache (`caches.default`) keyed strictly by canonical ticker (`Cache-Control: public, max-age=60, s-maxage=300, stale-while-revalidate=900`), ignoring arbitrary cache-busting query parameters.
  - Concurrent cache misses for the same ticker coalesce into a single upstream Finnhub request (`inFlight` map).
  - Enforces a per-IP limit (`20 req / 60s` default) and conservative global upstream budget (`30 req / 60s`, leaving Finnhub headroom for scheduled news collection).
  - Supports optional backup keys (`FINNHUB_API_KEY_BACKUP` or comma-separated `FINNHUB_API_KEYS`) and enters an automatic upstream cooldown circuit breaker on HTTP `429` — serving stale cached quotes with a friendly notice or HTTP `429` (`Retry-After`) while keeping the saved session close and news brief usable.
  - Frontend [CompanyResearch.svelte](file:///c:/Users/admin/Documents/financial-news-analysis-system/frontend/src/lib/CompanyResearch.svelte) displays a calm cooldown notice and disables manual refresh (`Wait Xs` for `30s` or server `retry_after_seconds`) to prevent accidental spam.
- **Groq & `yfinance` Batch Pacing (`src/app/assessment_pipeline.py`, `src/app/publish_research.py`):**
  - Supports optional `GROQ_API_KEY_BACKUP` / `GROQ_API_KEYS` rotation, bounded `Retry-After` backoff on HTTP `429`, `--llm-delay-seconds` pacing (`2.5s` default, `3.0s` in CI), and a batch circuit breaker that preserves live `yfinance` closes and Finnhub news briefs for remaining tickers whenever Groq hits a rate limit (`provider_rate_limited`).

### Public Deployment Security Controls
- **Cloudflare Pages Security Headers (`frontend/public/_headers`):**
  - Enforces `Content-Security-Policy` (`default-src 'self'`, `script-src 'self'`, `object-src 'none'`, `connect-src 'self'`, `frame-ancestors 'none'`, `upgrade-insecure-requests`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`, and `Strict-Transport-Security`.
- **API Hardening (`frontend/lib/quote-handler.js`):**
  - Strict 15-ticker allowlist and `<= 64`-char input bound with non-reflecting `400` errors, cross-origin `Origin` blocking (`403`, no wildcard CORS), and server-side-only `X-Finnhub-Token` injection.
- **XSS & Secret-Leakage Guards:**
  - `safeExternalUrl` restricts article links to `http:` / `https:` with `rel="noopener noreferrer"`; Vite build and CI reject any public JSON containing shadow keys or secret patterns (`FINNHUB_API_KEY*`, `GROQ_API_KEY*`, `gsk_*`).
- **Cloudflare Dashboard Recommendation:** Add a Cloudflare WAF Rate Limiting rule on `/api/quote*` (e.g., block/challenge bursts > 30 requests / 10 seconds per IP) and configure `FINNHUB_API_KEY` (plus optional `FINNHUB_API_KEY_BACKUP`) as encrypted Cloudflare Pages production secrets.

## 7. Integrated Verification Summary

- **Published snapshot staging:** Generated 30 public bundles across all 15 covered tickers for `2026-12-03` and `2026-12-04` in `data/published/research/v1/` using live `yfinance` market observations, the real Finnhub news archive, and live Groq (`qwen/qwen3.8-27b`) assessments with `--allow-public-stance` and `gate_status: "pending"`. On `2026-12-04`, all 15 tickers published (`Consider buying`: 4, `Wait`: 9, `Avoid buying`: 1, `Insufficient evidence`: 1); on `2026-12-03`, all 15 tickers published `Insufficient evidence` due to `stale_collection` before the first recorded `2026-12-05` collection run.
- **Offline suites:** `89/89` Python `unittest` cases passed, `51` Python modules parsed in AST check (plus `evaluation/` and `tests/`), `123,517` raw/processed article IDs matched, `54` non-dotfile public JSON files passed `find_shadow_leakage` with `0` leaks, and `frontend` production build + `12/12` Node/JSDOM tests passed.
- **Gate A / Gate B status:** `30/30` Gate A automated checks passed (`0` identity, numeric, cutoff, citation, or leakage failures) on `data/published/`; Gate A human adjudication (`0/100` claims) and Gate B forward paper run (`0/60` prospective sessions) remain **PENDING**, so all published stances display the `Research preview · Gate A/B pending (not investment advice)` badge.
- **Cached p95 latency (`vite preview`):** `p50 = 70.69 ms`, **`p95 = 97.12 ms`**, `p99 = 104.85 ms` over 100 warm-cache loads of `/?ticker=AAPL&date=2026-12-04` on `Chrome/158.0.8127.108` (`127.0.0.1` loopback, HTTP cache enabled; target `< 2000 ms`). All checks in this latency run exercised recorded inputs/fixtures rather than live external provider APIs.
