# Company research and website views

Run commands from the repository root unless a different directory is specified.

| Change | Start here |
| --- | --- |
| Website navigation | [App.svelte](../../frontend/src/App.svelte) switches between Company Research, Archive Replay and System Status. |
| Research | [company_brief.py](company_brief.py) selects point-in-time evidence from [news_store.py](news_store.py). [assessment_pipeline.py](assessment_pipeline.py) validates citations and numbers and filters private output. [publish_research.py](publish_research.py) publishes session bundles and indexes for [CompanyResearch.svelte](../../frontend/src/lib/CompanyResearch.svelte); Vite builds only indexed bundles into `frontend/dist/` while `publish_research.py` keeps immutable bundles on disk for rollback. |
| Market data | [dashboard_market.py](dashboard_market.py) provides session closes and returns. [securities.py](securities.py) loads the shared catalog. The website requests live quotes from [the Pages Function](../../frontend/functions/api/quote.js). |
| Archive replay | [snapshot.js](../../frontend/snapshot.js) and [vite.config.js](../../frontend/vite.config.js) build monthly ticker files. [ReplayView.svelte](../../frontend/src/lib/ReplayView.svelte) applies the inclusive cutoff, sentiment filter and pagination. |
| System status | [SystemStatus.svelte](../../frontend/src/lib/SystemStatus.svelte) reads the independent [observer feed](../../docs/MONITORING_OBSERVER.md). |

Run `npm test` in `frontend/` and `python -m unittest discover -s tests -v` from the root. Check that the saved research brief still renders when quotes are unavailable. In Archive Replay, open an AAPL citation for May 12, 2026 and move the cutoff to May 11 to verify that May 12 stories disappear. Check status expiry and recovery with the status fixtures.
