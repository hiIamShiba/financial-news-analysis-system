# Market Data & Frontend Handoff (Agent 1)

This document summarizes the build invocation, artifact paths, secrets, provider modes, and release conditions for Agent 1's deliverables in the Ticker Research Dashboard.

## 1. Build Invocation & Test Commands

### Frontend build & test suite (Node 22+)
```powershell
cd frontend
npm ci
npm test
```
- `npm run build` invokes Vite (`frontend/vite.config.js`) and emits static artifacts into `frontend/dist/`.
- `npm test` runs `npm run build` followed by `node --test tests/*.test.js` (`dashboard.test.js`, `quote_endpoint.test.js`, and `replay.test.js`).
- To stage custom published or fixture research bundles into the build, set `RESEARCH_DATA_DIR` before building:
  ```powershell
  $env:RESEARCH_DATA_DIR = "..\data\published\research\v1"
  npm run build
  ```

### Python offline unit tests & CI checks
```powershell
.\.venv\Scripts\python.exe -m unittest tests/test_dashboard_market.py -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```
- All Python market modules (`src/app/securities.py`, `src/app/dashboard_market.py`, `src/app/get_stock_price.py`, `src/app/get_stock_trend.py`) import optional dependencies (`yfinance`, `finnhub`, `dotenv`, `pandas`) lazily inside live-call functions so offline CI (`requirements-ci.txt`) passes using only the Python standard library.

## 2. Artifact & Contract Paths

| Purpose | Path |
| --- | --- |
| Canonical 15-security catalog | `data/reference/securities.json` (`schema_version: 1`) |
| Key-free session market fixture (29 trading days through `2026-12-04`) | `data/fixtures/market/sessions.json` |
| Degraded market edge-case fixtures | `data/fixtures/market/degraded.json` |
| Python security catalog & alias resolver | `src/app/securities.py` |
| Python point-in-time market & quote adapter | `src/app/dashboard_market.py` |
| Legacy quote & trend wrappers | `src/app/get_stock_price.py`, `src/app/get_stock_trend.py` |
| Server-side quote endpoint (Cloudflare Pages Function) | `frontend/functions/api/quote.js` |
| Pure ESM quote handler (Node + Cloudflare) | `frontend/lib/quote-handler.js` |
| Vite build & dev/preview middleware | `frontend/vite.config.js` |
| Built static output directory | `frontend/dist/` |
| Public research assets directory resolution | `RESEARCH_DATA_DIR` -> `data/published/research/v1` -> `data/fixtures/reports/research/v1` |
| Emitted research JSON prefix | `frontend/dist/research/v1/...` |
| Emitted replay news JSON prefix | `frontend/dist/news/...` |

### Build-Time Privacy & Credential Guard
`frontend/vite.config.js` validates all JSON files loaded from the research directory before emitting them to `frontend/dist/research/v1/` and throws a build error if any file contains:
- Shadow/private keys: `shadow_assessment`, `raw_response`, `token_usage`, `estimated_cost_usd`
- Credential strings: `FINNHUB_API_KEY`, `GROQ_API_KEY`

## 3. Secrets & Server-Side Configuration

| Secret Name | Where Configured | Used By |
| --- | --- | --- |
| `FINNHUB_API_KEY` | Cloudflare Pages Function environment secret (and server `.env` / shell env for local `vite dev` / `vite preview` or live Python CLI/Streamlit) | `frontend/functions/api/quote.js` -> `frontend/lib/quote-handler.js`, `src/app/dashboard_market.py`, `src/app/get_stock_price.py` |

- `FINNHUB_API_KEY` is read strictly server-side from `env` and sent to Finnhub via the `X-Finnhub-Token` header. It is never embedded into `frontend/dist/`, URLs, or error payloads.
- When `FINNHUB_API_KEY` is absent, `/api/quote` returns HTTP `200` with `status: "unavailable"` so key-free offline demos and previews remain clean.

## 4. Provider Modes & Market Rules

- **`get_session_market(ticker, session_date, as_of, *, provider="fixture", ...)`**:
  - `provider="fixture"` (default): deterministic key-free closes from `data/fixtures/market/sessions.json`.
  - `provider="yfinance"`: lazily imports `yfinance` with timeout handling (`auto_adjust=False` split-adjusted `Close`).
  - Uses US equity exchange calendar (weekends + NYSE/NASDAQ holidays including Thanksgiving `2026-11-26`), `America/New_York` timezone with DST-aware fallback if `tzdata` is absent, `split_adjusted_close` basis validation, and suppresses affected `5`/`20` session returns with explicit `gaps` entries when endpoints, intermediate bars, or corporate action adjustments fail validation.
- **`GET /api/quote?ticker=...` & `get_live_quote(...)`**:
  - Normalizes aliases (e.g., `BRK.B` / `BRK/B` -> `BRK-B`, `GOOG` -> `GOOGL`) against `data/reference/securities.json`; rejects unknown tickers with HTTP `400`.
  - Computes `change` and `change_pct` before rounding; nonpositive `previous_close` yields `status: "unavailable"`.
  - Enforces per-ticker isolated cache (`300s` TTL default), sliding-window rate limiting (`60 req / 60s` default, HTTP `429`), and `AbortController` timeouts (`5000ms` default, returning `stale` if cached else `unavailable`).

## 5. Public Display & Redistribution Notes

- **Live Quote Feed (Finnhub)**: Confirm Finnhub plan display and public-redistribution entitlements and known exchange delay (`delay_minutes` is surfaced as `null` / `Delay unknown` unless explicitly supplied) before enabling live quotes on the public Cloudflare Pages deployment.
- **Historical Price Feed (`yfinance`)**: `yfinance` is configured for development and offline bundle generation only. Confirm public display and redistribution rights for the historical price series before switching production bundle generation to a live public history feed.

## 6. Phase 3 Latency Benchmark & Walkthrough

- **Protocol:** Measured 100 consecutive warm-cache loads of `http://127.0.0.1:4173/?ticker=AAPL&date=2026-12-04` until both `#price` (saved session close) and `#brief` (cited article link) rendered in the DOM, preceded by 3 warm-up runs.
- **Target:** `p95 < 2000 ms`
- **Observed Latency (100 runs):** `min = 59.51 ms`, `p50 = 70.69 ms`, **`p95 = 97.12 ms`**, `p99 = 104.85 ms`, `max = 120.86 ms`, `mean = 74.53 ms`
- **Browser & Network Profile:** `Chrome/158.0.8127.108` (`HeadlessChrome/158.0.0.0`, Windows x64) over `127.0.0.1` loopback (`vite preview` serving production `frontend/dist/` with `data/published/research/v1/` staged and HTTP cache enabled)
- **Key-Free Browser Walkthrough:** Verified default `AAPL` load, 5/20-session chart toggle, `BRK.B` -> `BRK-B` and `Google` -> `GOOGL` alias search, `ZZZZ` unsupported search covered list, `2026-12-04` -> `2026-12-03` cutoff change, `#article-...` and `#obs-...` deep links, direct URL reload, sequential `Tab` navigation, `390x844` phone viewport (zero horizontal overflow), and `?view=replay` Archive replay navigation.
- **Provider Verification Scope:** All CI, unit, integration, and preview checks used recorded fixtures (`data/fixtures/market/`, `data/fixtures/reports/`), the tracked processed news snapshot (`data/processed/news_with_sentiment*.json`), and mocked HTTP/LLM transports rather than live Finnhub, `yfinance`, or Groq network calls.
