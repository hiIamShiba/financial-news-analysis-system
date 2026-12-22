# Agent 1 · Company page and market data

> **Historical brief.** This workstream has shipped; for the current system and workflows, see [ARCHITECTURE.md](ARCHITECTURE.md), [QUICKSTART.md](QUICKSTART.md), and [src/app/AGENTS.md](../src/app/AGENTS.md).

Build the production company dashboard and the market-data path that powers its price header and chart. The deployed application is the [Svelte frontend](../frontend/src/App.svelte). Read the [product spec](TICKER_DASHBOARD_SPEC.md) and the [integration contract and release criteria](TICKER_DASHBOARD_PLAN.md) before implementation.

**Ownership.** Own `frontend/`, the security catalog, the server-side quote endpoint and its cache, Python market adapters, market fixtures and their tests. Own endpoint-specific configuration. Give Agent 2 the build invocation, artifact paths and secret names needed by the shared deployment workflow. Agent 2 owns that workflow, news selection, LLM outputs and publication jobs. Keep the existing historical news replay reachable.

1. **Deliver the first handoff.** Publish the 15-security catalog, the historical market callable, and key-free fixtures with dated evidence IDs. Include two consecutive sessions, enough history for a twenty-session return, and a stale or unavailable record. Start the UI using the report interface in the plan.
2. **Build one complete company page.** Support symbol, name and alias lookup, a shareable company/date URL, independent headline quote refresh, five- and twenty-session charts, a seven-day brief with citations, expandable article details and dated assessments. Connect evidence links to their exact article or price observation. Keep the current quote visually distinct from the price used by a saved assessment. Display subsequent outcomes separately when available.
3. **Connect the market providers.** Use Finnhub for the latest quote, previous regular close and provider timestamp. Compute the daily change server-side. Use Yahoo Finance via `yfinance` in development for the five- and twenty-session chart. Pass the same dated close observations and return endpoints to Agent 2. Implement ticker-specific caching, rate limits and timeouts. Verify public display and redistribution rights, feed delay and split handling before choosing the production history feed. If access is pending, deliver the offline path and document the live dependency.
4. **Exercise the integrated page.** Consume Agent 2's generated index and immutable report in a production frontend build. Keep supported panels usable during an independent failure. Rendering an older completed request after a ticker switch must never replace the selected company's data.

### Definition of done

- A fresh, key-free browser session can search by alias, open two dates, inspect an article citation and a chart observation, and reload the same company/date URL. Keyboard and phone-width walkthroughs pass.
- Automated cases cover 100 to 102.50, down, flat, zero denominator, missing bar, split, holiday, timeout, cache isolation and rapid ticker switching. Price and news render when the assessment is withheld or unavailable.
- Frontend tests and production build pass. Capture the search-to-source replay and measure the cached price/news latency using the plan's 100-request protocol. Report observed p95, browser and network profile.
- Deliver the market fixtures and test command to Agent 2. Record tested provider modes, public display conditions and live configuration still needed. Report which checks used recorded inputs versus live providers.
