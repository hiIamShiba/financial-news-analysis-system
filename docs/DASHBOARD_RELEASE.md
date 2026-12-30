# Ticker Research Dashboard — Release & Operations Record

This document covers Agent 2's news selection, assessment validation, atomic publication, rollback, telemetry, and evaluation deliverables for the Ticker Research Dashboard.

## 1. Release Status & Public Stance Policy

- **Engineering Complete:** Yes. The point-in-time brief selector (`src/app/company_brief.py`), assessment validator (`src/app/assessment_pipeline.py`), idempotent publisher and rollback (`src/app/publish_research.py`), CI checks, and Gate A/B evaluator (`evaluation/dashboard_eval.py`) are implemented and tested offline.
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

### Missing market history

If yfinance omits a trading day inside the 20-session window, the publisher checks the latest complete market history in the ticker's earlier indexed reports. Recovery requires a matching price basis, currency, provider and overlapping closes. Each restored observation keeps its original timestamps and evidence ID. The market revision records the restored dates. The current session's close must come from the current request.

If either return remains unavailable, the publisher issues a cited **Insufficient evidence** assessment without calling the model. The monitor records a market provider warning. A repeat collection covering the same session retries the incomplete report. A successful recovery produces a new bundle and preserves the earlier publication for rollback.

### Publication controls

- **Shadow isolation:** Private LLM responses, prompt/schema/policy revisions, token usage, cost estimates, and withheld shadow stances are written only under `data/shadow/` (ignored in `.gitignore`). Public artifacts under `data/published/research/v1/` are passed through `to_public_bundle` and `find_shadow_leakage` before atomic `os.replace`.
- **Idempotent publication:** `bundle_id` is deterministically derived from `(ticker, session_date, input_revision_hash)`. Re-running `publish_ticker_session` with identical inputs skips the LLM call and leaves both the immutable bundle and `index.json` untouched.
- **Lockfile & partial-failure safety:** `publish_ticker_session` acquires `data/shadow/locks/{ticker}_{session_date}.lock` before processing. Validation, leakage, or bundle-write errors abort before touching `index.json`.
- **Rollback:** `rollback_ticker(publish_dir, ticker, target_bundle_id=None)` atomically restores the prior `index.json` release (or targets a specific immutable `bundle_id`) without deleting immutable `bundles/*.json` artifacts.
- **Telemetry:** `publish_batch` appends per-run metrics to `data/shadow/telemetry/pipeline_runs.jsonl` (covered tickers, missing sessions, provider latency and failures, cache hits, LLM token usage and daily cost, invalid reports, abstention reasons, and `missed_scheduled_run` / `daily_budget_breached` alerts).

## 4. Reproducible Commands

```powershell
# Run Agent 2 offline test suite + replay & news store regression tests
.\.venv\Scripts\python.exe -m unittest tests/test_company_brief.py tests/test_assessment_pipeline.py tests/test_publish_research.py tests/test_dashboard_eval.py tests/test_news_store.py -v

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
  - `public-replay` uploads `frontend/dist/` (`replay-dist`), and `publish` deploys `frontend/dist/` together with the checked-out `frontend/functions/` to Cloudflare Pages, then verifies the deployed public files concurrently.
- `.github/workflows/collect-news.yml`:
  - Runs `deploy/cloud-run/collect.py --github`, which executes an idempotent post-collection publication step with `--allow-public-stance --llm-delay-seconds 65` (`gate_status: "pending"` until `--gate-verified` is enabled after Gate A & Gate B pass) and stages only `data/published/research/v1` (never `data/shadow/`).

## 6. Security & Free-Tier Rate-Limit Runbook

### Free-Tier Quota Protection (Finnhub & Groq)
- **Cloudflare Edge Cache + Single-Flight Coalescing (`frontend/functions/api/quote.js`, `frontend/lib/quote-handler.js`):**
  - `GET /api/quote?ticker=...` caches `status: "ok"` responses in Cloudflare's shared POP cache (`caches.default`) keyed strictly by canonical ticker (`Cache-Control: public, max-age=60, s-maxage=300, stale-while-revalidate=900`), ignoring arbitrary cache-busting query parameters.
  - Concurrent cache misses for the same ticker coalesce into a single upstream Finnhub request (`inFlight` map).
  - Enforces a per-IP limit (`20 req / 60s` default) and conservative global upstream budget (`30 req / 60s`, leaving Finnhub headroom for scheduled news collection).
  - Supports optional backup keys (`FINNHUB_API_KEY_BACKUP` or comma-separated `FINNHUB_API_KEYS`) and enters an automatic upstream cooldown circuit breaker on HTTP `429` — serving stale cached quotes with a friendly notice or HTTP `429` (`Retry-After`) while keeping the saved session close and news brief usable.
  - [CompanyResearch.svelte](../frontend/src/lib/CompanyResearch.svelte) displays a cooldown notice and disables manual refresh for 30 seconds or the server-provided `retry_after_seconds`.
- **Groq & `yfinance` Batch Pacing (`src/app/assessment_pipeline.py`, `src/app/publish_research.py`):**
  - If only percentage checks fail and all input quality checks pass, the publisher requests one correction using the same evidence and batch delay. It validates the entire response again. If correction fails, the public report keeps the original cited abstention. The scheduled job logs the bundle ID, up to five rejected percentage tokens and whether correction succeeded. The public bundle excludes these diagnostics.
  - Scheduled and CI jobs wait 65 seconds between tickers. For a tokens-per-minute 429, retries wait at least 15 and 30 seconds after key rotation. Longer provider hints take precedence. A wait over 300 seconds or exhausted daily quota retires that key for the request.
  - After the batch, the publisher waits at least 65 seconds and retries incomplete assessments affected by transient rate limits or network and server outages once. Two consecutive transient limits open the circuit. Recovery probes it once before resuming. Daily or unclassified limits keep it closed to further requests. Market closes and cited news remain available during rate limits.
  - Private monitoring logs record prompt size in characters and bytes, retry and token-reset hints, and token counts on successful calls. The final warning count covers unresolved failures. Run usage includes both passes.

### Public Deployment Security Controls
- **Cloudflare Pages Security Headers (`frontend/public/_headers`):**
  - Enforces `Content-Security-Policy` (`default-src 'self'`, `script-src 'self'`, `object-src 'none'`, `connect-src 'self'`, `frame-ancestors 'none'`, `upgrade-insecure-requests`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`, and `Strict-Transport-Security`.
- **API Hardening (`frontend/lib/quote-handler.js`):**
  - Strict 15-ticker allowlist and `<= 64`-char input bound with non-reflecting `400` errors, cross-origin `Origin` blocking (`403`, no wildcard CORS), and server-side-only `X-Finnhub-Token` injection.
- **XSS & Secret-Leakage Guards:**
  - `safeExternalUrl` restricts article links to `http:` / `https:` with `rel="noopener noreferrer"`; Vite build and CI reject any public JSON containing shadow keys or secret patterns (`FINNHUB_API_KEY*`, `GROQ_API_KEY*`, `gsk_*`).
- **Cloudflare Dashboard Recommendation:** Add a Cloudflare WAF Rate Limiting rule on `/api/quote*` (e.g., block/challenge bursts > 30 requests / 10 seconds per IP) and configure `FINNHUB_API_KEY` (plus optional `FINNHUB_API_KEY_BACKUP`) as encrypted Cloudflare Pages production secrets.

## 7. Integrated Verification Summary (Historical Dec 5 Rollout Baseline)

- **Current scorecard:** See [DASHBOARD_SCORECARD.md](DASHBOARD_SCORECARD.md) for the live Gate A/B counts generated from `data/published/research/v1/` (210 indexed trading sessions across 15 tickers after pruning the fictitious `2026-12-06` Sunday session and superseded rollback bundles).
- **Dec 5 rollout baseline:** Initial staging published 30 bundles across 15 tickers for `2026-12-03` and `2026-12-04` using live `yfinance`, Finnhub, and Groq (`qwen/qwen3.8-27b`) with `--allow-public-stance` and `gate_status: "pending"`. At that rollout milestone, `89/89` Python tests, `12/12` frontend tests, and `30/30` Gate A automated checks passed; cached `vite preview` latency measured `p50 = 70.69 ms`, **`p95 = 97.12 ms`**, `p99 = 104.85 ms` over 100 warm-cache loads.
- **Gate A / Gate B status:** Automated Gate A checks pass on all live indexed bundles; Gate A human adjudication (`0/100` claims) and Gate B forward paper run (`0/60` prospective sessions) remain **PENDING**, so all published stances display the `Research preview · Gate A/B pending (not investment advice)` badge.
