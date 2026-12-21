# How to deliver production monitoring

**December 2026.** Phase 1 evidence has been observed in production. The [Phase 2 observer](MONITORING_OBSERVER.md) publishes [status JSON](https://financial-news-status.tuthephong4629.workers.dev/status.json) independently of the site. **Phase 3 is complete.** The [System Status dashboard](https://financial-news-replay.pages.dev/?view=status) is live and verified. Phase 4 is deployed and the [14-day observation period](#production-observation-started-on-december-22-2026) is underway. The [feature specifications](MONITORING_SPEC.md) define the states, metrics and examples for each phase.

## Scope and delivery order

Keep the Windows monitor for diagnosis and manual recovery. Add System Status to the existing Svelte site. Use one set of Python calculations for both. Keep collection, research and publication independent of monitoring availability.

| Phase | Deliverable | Dependency | Initial estimate |
| --- | --- | --- | --- |
| 1 | Verified run details in the desktop monitor | Existing collector and CI | 1–2 days |
| 2 | Independent checks, durable history and shared metrics | Phase 1 evidence | 1–2 days |
| 3 | Public System Status page | Phase 2 public data | 2–3 days |
| 4 | Model monitoring, incidents and resource reporting | Stable history from phase 2 | 2–3 days |

Phases 1–3 form the first release. Estimates cover engineering work. Access setup, observation periods and filling a 90-day history can take longer. Revisit estimates after the independent check runs in a test environment.

## Phase 1 — Verify each stage

**Goal.** An operator can identify the last successful publication and the first stage that needs attention, even after a failed run. Implement M1–M4.

1. Capture fixtures for a scheduled run, a manual recovery, a failed execution and a weekend with no research due. Remove credentials and private identifiers. Extend [monitoring tests](../tests/test_collection_monitoring.py) before changing the desktop display.
2. Update [collection](../src/ingestion/collect_news.py) and [reports](../src/ingestion/run_report.py) to preserve execution identity, attempts and source. Count newly labeled IDs separately from edited articles. Keep old JSONL records readable.
3. Have the [Cloud Run wrapper](../deploy/cloud-run/collect.py) and [manual workflow](../.github/workflows/collect-news.yml) emit stage outcomes, including failures before the history file reaches Git. Read the [research publisher](../src/app/publish_research.py) summary before temporary files disappear. Keep raw research traces private.
4. Associate the pushed revision with the execution after commit creation. Match the exact revision to [Test and publish](../.github/workflows/ci.yml) and its production file check. Record an explicit no-change decision for manual runs that skip publication.
5. Read scheduler state and invocation history. Separate expected schedule, actual execution and latest verified data. Move matching and state rules out of the [desktop UI](../tools/finnhub_monitor.pyw) into testable Python functions.
6. Show stage states, reasons, source age and next run in the desktop view. Preserve source switching, existing drill-down tabs, private links, cache and manual recovery.

**Exit check.** Replay cases A–H in the [acceptance matrix](MONITORING_SPEC.md#acceptance-matrix). Compare one scheduled run against the scheduler, execution, commit and production verification timestamps. Document any missing evidence. A missing source must never produce a green result.

### Phase 1 verification on December 14, 2026

The offline suite passed all 137 tests, including cases A–H. The desktop smoke test exercised both source views with workflow dispatch disabled.

| Cases | Test evidence |
| --- | --- |
| A, B | [Scheduler and health fixtures](../tests/test_monitor_health.py) cover both clock changes, a paused scheduler, overdue runs and stale evidence. |
| C | [Legacy matching fixtures](../tests/test_collection_monitoring.py) reject overlapping executions. |
| D | [Telemetry fixtures](../tests/test_monitor_telemetry.py) separate new IDs from edits and reject invalid predictions. |
| E, F, G | [Desktop integration fixtures](../tests/test_monitor_evidence.py) cover queued and failed verification, weekend skips and unrelated revisions. |
| H | [Pipeline fixtures](../tests/test_monitor_pipeline.py) simulate missing research and a rejected push using temporary local Git repositories. |

The read-only comparison used Vietnam time on December 13. Scheduler attempted the refresh at 06:30:24. Execution `news-collector-5hwnx` started at 06:30:39. The uniquely matched legacy report recorded 297 new articles and finished at 06:36:27. The Git push resolved to [804b0c6](https://github.com/hiIamShiba/financial-news-analysis-system/commit/804b0c68953ed7757d12c313cd4f65aeb9382a5c). The [production file check](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/49041077798) passed at 06:40:01.

The Pipeline tab shows **Verified** publication and **Unknown** overall health for this run. Its legacy report lacks persisted ID validation and research stage evidence. After merging, [rebuild the collector image](CLOUD_RUN_SETUP.md) and check the next scheduled execution for both fields. Keep the manual workflow available. A manual run with missing required research now stops before pushing.

## Phase 2 — Keep history when collection stops

**Goal.** A reader can distinguish a missed refresh from an unavailable monitor. Implement M5–M6 and the public data contract.

1. Run a read-only observer independently of the collector and desktop. Start with a scheduled GitHub workflow and a separate manual refresh for testing. Check every 15 minutes during the daily run window and hourly otherwise. Confirm access, cost and actual check delays before enabling it.
2. Reconcile expected slots against scheduler attempts, executions, stage summaries and CI results. Revisit incomplete entries on each check. Track unsuccessful attempts even when no data commit exists.
3. Keep a durable, versioned history outside the collector checkout. Retain at least 90 days plus the preceding successful publication. Rebuild known history from existing evidence. Mark remaining gaps unknown. Never infer continuous uptime from successful JSONL rows.
4. Generate the same metrics for both interfaces. Export only approved public fields. Validate the schema and scan the serialized output for sensitive data. Publish atomically to a status location independent of the main site deployment.
5. Test loss of each source, retrying the observer, concurrent updates, delayed CI, invalid data and a stopped observer. Compare desktop and public summaries at the same observation time.

**Design decision before rollout.** Prefer a dedicated public status object with a separate write identity. Verify that storage, independent scheduling and read access fit the project's [cost constraints](CLOUD_RUN_SETUP.md). Keep operational records in restricted storage. If the independent writer is unavailable, show a dated snapshot with expiry. Defer live monitoring claims until independent checks work.

**Exit check.** With collection disabled in a fixture, the observer records a missed slot. With the observer also stopped, the public snapshot expires locally. Two identical checks yield one history entry per attempt and identical metrics. Pass cases I–K.

### Phase 2 verification on December 15, 2026

At revision `a6171a4`, 170 Python tests and 13 frontend tests passed. The frontend production build passed. A hidden desktop smoke test with live refresh disabled displayed an expired observation as Unknown and retained its historical counts.

| Case | Verified result |
| --- | --- |
| I | [Window metrics](../tests/test_monitor_metrics.py) and [integrated replay](../tests/test_monitor_observer.py) show three successes among four known outcomes and four observed slots out of five. Manual recovery leaves the miss intact. |
| J | [Local reader](../tests/test_monitor_export.py) expires a successful 18:00 observation at 18:45 New York time without a new response. |
| K | [History replay](../tests/test_monitor_history.py) preserves the verified attempt after duplicate and older checks. Conditional object writes reject a concurrent writer using an obsolete generation. |
| L | The export tests reject extra fields, invalid ratios, negative counts and secrets. The integrated writer retains the previous snapshot and expiry after rejection. |

The read-only production comparison found five Cloud Run attempts and ten GitHub attempts, including one Cloud Run v2 report. The latest verified collection finished December 14 at 06:33:11 ICT and production verification passed at 06:38:41 ICT. The seven-date window contained six due slots, four successful and two unknown. The live archive count was 127,705. The local checkout had 127,501 matching raw and processed IDs. The observer used remote evidence without changing the tracked archive.

The [hosted dry run](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/49349160930) and two manual R2 publications passed. The [first observation](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/49349362125) at 00:34:58 ICT and the [second](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/49349625032) at 00:35:56 ICT each contained the same 15 attempt sequences. The private history and public object agreed on observation time and count. All six sources were available. The desktop reader validated the second snapshot and displayed Operational. Anonymous access to history returned HTTP 403.

Scheduling and writes are enabled. The updated checkout has 127,705 matching raw and processed IDs. All 172 Python tests and two Worker tests passed locally with the desktop fix in `d5f4169`. The [rollout guide](MONITORING_OBSERVER.md#cost-controls-and-rollback) lists the shared free limits, checks and rollback steps. Manual checks establish the publication path. Assess scheduled delivery delays from scheduled runs only.

Follow-up fixes in `42954d7` and `602ea6c` reconciled blocked CI retries, aligned 20:00 New York expiry to 22:00, enforced operational validation invariants, reconciled active, overdue, and unknown scheduled slots during manual recovery, aligned legacy unchanged collection timestamps, and hardened Worker `Content-Length` validation (deployed live as `financial-news-status` version `7e92763c-93d1-42ff-af23-232b2dae6a7d`). Because GitHub's native `on.schedule` trigger had 7.5–14 hour delays on `collect-news.yml` and did not fire within 34+ minutes on `observe-status.yml`, `b1b5035` removed `on.schedule` from `.github/workflows/observe-status.yml` and deployed the dedicated cron-only Cloudflare Worker `financial-news-observer-cron` ([worker.mjs](../deploy/status-cron/worker.mjs), version `db58e53c-e4c8-4558-b73e-73e28b78a18e`, `GITHUB_DISPATCH_TOKEN` configured) to trigger `workflow_dispatch` on schedule while honoring `MONITOR_SCHEDULE_ENABLED`. On `b1b5035`, 179 Python offline tests (81 monitor tests) and 5 Worker tests passed, and no `schedule:` trigger remains in `.github/workflows/`.

## Phase 3 — Publish System Status

**Goal.** A visitor can identify the latest verified refresh, any problem and the relevant history without signing in. Implement M7.

1. Add a shareable status view and navigation entry in the [Svelte application](../frontend/src/App.svelte). Follow existing site typography, responsive layout and time conventions. Keep company research accessible if status data fails.
2. Build the summary and stage list first. Show the last verified data separately from the latest attempt. Explain missing, stale and skipped states in plain language.
3. Add time-range controls, volume and duration charts, ticker coverage and execution history. Provide table equivalents, keyboard navigation and persistent text labels for every state.
4. Test narrow and wide screens with healthy, failed, loading, empty, expired and malformed fixtures. Verify links, focus order, labels and the absence of operator controls or private details.
5. Preview against sanitized production evidence. Check one normal run and a simulated incident against the desktop view. Release the navigation entry after the checks pass.

**Exit check.** Pass cases L–M. Ask a reviewer to identify the last verified publication, current issue and next scheduled run within 30 seconds. Record any incorrect answers and revise the labels.

### Phase 3 completed on December 21, 2026

Select **System Status** in Market Desk or open `/?view=status`. The [reader](../frontend/src/lib/status.js) checks the public observation every five minutes while visible, on return to the tab and on demand. The latest valid observation stays in memory while the page is open. A failed request marks it cached and changes health to Unknown. Expiry also changes health to Unknown, even without another response.

The [dashboard](../frontend/src/lib/SystemStatus.svelte) displays Vietnam timestamps. The [history view](../frontend/src/lib/StatusHistory.svelte) uses New York calendar dates and the observer's precomputed ranges. Unknown observations are gaps. Expand the table below either chart for its values, or a run for evidence and warnings.

- The [production workflow for `59c8637`](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/50752826168) passed 187 Python tests, 33 frontend tests and 5 Worker tests. It deployed the tested build to Cloudflare Pages and verified the production files. Run `npm test` from `frontend` for the [reader](../frontend/tests/status-reader.test.js) and [built dashboard](../frontend/tests/system-status.test.js) checks, including invalid payloads, expiry, recovery, empty history and research navigation.
- The [public fixture](../frontend/tests/fixtures/status.json) and desktop reader agreed on Degraded, 11 successful scheduled runs among 11 known outcomes and 18 due slots in 30 days. A simulated healthy response and failed publication also matched. The failure preserved the prior verified publication at 06:39 ICT on December 20.
- Chrome previews at 360 and 1280 pixels used the public feed. An independent AI reviewer identified all three items within 30 seconds from the desktop screenshot. Publication was verified at 06:35 ICT on December 21, 15 queries returned no articles, and the next scheduled run was 06:30 ICT on December 22.
- The [production workflow for e5a98a0](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/50747427613) passed frontend, Worker and offline checks, deployed to Cloudflare Pages and compared the production files with the tested build.
- Automated Chrome checks at 1280 and 360 pixels opened the live deep link and matched the public feed's 14:01 ICT observation, including Degraded health, the verified publication and the next scheduled run. Refresh, keyboard range selection, chart tables, run details, the December 18 AAPL research session, archive links and navigation back to status passed.

**Exit check passed.** The [acceptance matrix](MONITORING_SPEC.md#acceptance-matrix) and timed review results are recorded below.

| Check | Result |
| --- | --- |
| L — Reject private data | The [export tests](../tests/test_monitor_export.py) rejected unexpected fields and secrets. The [observer tests](../tests/test_monitor_observer.py) confirmed that the previous snapshot kept its original expiry. |
| M — Keep research accessible | The [dashboard tests](../frontend/tests/system-status.test.js) confirmed that empty history is explained, a failed request offers a retry and invalid data leaves company research usable. The automated Chrome checks above covered keyboard navigation at 360 pixels. |
| Timed human review | The project owner reported that one reviewer correctly identified the last verified publication, the current issue or absence of one, and the next scheduled run in **27 seconds** against a 30-second limit. All three answers were correct. No label changes were needed. |

## Phase 4 — Investigate changes and incidents

**Goal.** Explain a change in model output, pipeline performance or reliability. Implement M8–M10.

1. Record checkpoint revisions, score buckets and inference counts. Establish a comparable baseline before displaying drift. Review flagged days against ticker mix, news volume and model changes.
2. Persist incident transitions. Update Windows notifications to cover downstream failures and verified recovery. Test deduplication across app restarts and repeated checks.
3. Measure stage runtimes, requests, cache usage and available resource counters. Validate cost assumptions against a dated usage sample before displaying estimates. Keep billing details private.
4. Run alerts in observation mode first. Review false alarms over at least 14 daily slots. Document thresholds, missing data and any changes before enabling notifications.

**Exit check.** Pass cases N–P. Reproduce one distribution change, one deployment failure followed by recovery, and one incomplete cost estimate from fixtures. Publish the metric definitions with the dashboard.

### Phase 4 verification on December 22, 2026

The [Phase 3 release workflow](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/50851678384) verified production at `6ca0624`. Local Phase 4 changes based on that revision passed 211 Python tests, 43 frontend tests, 5 Worker tests and the production frontend build. The raw and processed archives contained the same 131,450 IDs.

| Case | Evidence |
| --- | --- |
| N — Model output | The [checkpoint fixtures](../tests/test_monitor_model.py) compared 46 positive predictions out of 100 against 360 out of 1,200 over 14 prior days. The 16 percentage point increase triggered review. A new checkpoint showed **Building baseline**. |
| O — Incident recovery | The [incident replay](../tests/test_monitor_incidents.py) repeated a publication failure three times before a verified retry. A simulated Windows sender recorded one opening and one recovery across restarts. |
| P — Incomplete cost estimate | The [usage fixtures](../tests/test_monitor_resources.py) retained measurements and withheld the estimate for a missing rate or zero new articles. A separate complete fixture included failed-attempt usage. |

The [integrated replay](../tests/test_monitor_phase4.py) starts with a failed publication while the observer is serving the original fields. It then verifies recovery six minutes later. The [built dashboard](../frontend/tests/system-status.test.js) consumes that same fixture. The retry warning remains visible after recovery.

At 00:03 ICT on December 22, a read-only check against production sources validated 23 attempts. The latest attempt recorded 45 HTTP requests, zero retries, zero disk cache hits and 232 scored articles in 18.04 inference seconds (12.86 per second). These historical reports lack the new checkpoint aggregates. No rates were supplied and no cost was estimated. The check wrote no monitoring objects and contributes no slots to the alert review.

### Production observation started on December 22, 2026

The [release workflow for `6b7b56c`](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/50854092192) passed all 259 tests, deployed the dashboard and verified the production files. The new collector image reused the previous runtime layers. Cloud Run reported generation 3 ready with the same daily schedule, service account, mounts, retry policy and resource limits.

The hosted collector preview succeeded in 362 seconds. Collection queried 15 tickers and made 45 HTTP requests without retries. FinBERT scored all 272 new articles in 204.74 inference seconds with matching raw and processed IDs and zero invalid predictions. No research session was due. The preview skipped publication and left the scheduled job in publication mode. Preview data is excluded from the archive and monitoring totals.

After the [hosted dry run](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/50854540441), the [first publication](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/50855006837) recorded the observation at **00:12:29 ICT on December 22**. The private review ledger and public feed agreed on the timestamp. The first check recorded zero gaps, incomplete reads or incidents. Anonymous access to private history returned HTTP 403. The deployed frontend bundle and desktop reader both reported Operational. The dashboard listed 23 attempts with resource data and 131,450 archived articles.

The [post-preview observation](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/50856649479) at 00:20:56 ICT confirmed the same archive size and 23 attempts. The private ledger recorded two checks in one daily slot with zero incomplete reads, gaps or incidents.

The 14-day observation period runs through **00:12:29 ICT on January 5, 2027**. The first check fell partway through the prior daily slot. Review the 14 scheduled starts from December 22 through January 4 at 06:30 ICT. Use the [incident review procedure](MONITORING_OBSERVER.md#review-incident-observations) to investigate gaps and record false alarms, missed incidents and any threshold changes. Extend the review if coverage is insufficient. New Windows incident notifications remain disabled pending review. Cost estimates remain unavailable until dated rates and usage are verified.

## Release and rollback

For each phase, run the repository offline suite and the affected fixture checks. For public changes, run the existing frontend build and production verification. Record the revision, test results and unresolved gaps. Use simulated failures for destructive scenarios.

If monitoring breaks, stop its writer, retain the last valid snapshot with its original expiry, and hide the public entry if needed. Restore the previous reader while preserving historical records. A monitoring rollback must leave scheduled collection and manual recovery available.
