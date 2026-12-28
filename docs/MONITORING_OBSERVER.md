# Independent collector observer

The [observer workflow](../.github/workflows/observe-status.yml) reads Cloud Scheduler, Cloud Run executions and stage events, GitHub collector runs, the tracked report file and exact-revision CI checks. It never dispatches a collection, runs a model, changes the research archive or deploys the site. Collection continues when observation fails. Because GitHub's native `on.schedule` trigger can be delayed for hours, a dedicated cron-only [dispatcher Worker](../deploy/status-cron/worker.mjs) triggers `workflow_dispatch` on time.

## Verify without writing

Run from the repository root with Python 3.10 or later.

```sh
python -m unittest discover -s tests -p "test_monitor_*.py" -v
```

The fixtures use temporary Git repositories and simulated storage. To compare with live production evidence using existing read access through `gh` and `gcloud`, run the following command. It validates the export in memory and prints a summary. It does not use cloud storage.

```sh
python -m src.ingestion.monitor_observer --check-sources
```

A source failure produces a nonzero exit after validation. A confirmed collector failure is a valid observation. A healthy collector alone cannot establish observer availability.

## Cloudflare R2 and access

[System status JSON](https://financial-news-status.tuthephong4629.workers.dev/status.json) is served independently of Pages. Both R2 Standard buckets are private. The [Worker](../deploy/status/worker.mjs) maps only two paths. Anonymous GET is allowed only on `/status.json`. It cannot list objects. The observer authenticates to read `/history-v1.json` and write either object. The collector's Google model cache stays unchanged.

| Configuration | Purpose |
| --- | --- |
| Worker binding `HISTORY` | `financial-news-history` stores private `history-v1.json` |
| Worker binding `STATUS` | `financial-news-status` stores validated `status.json` |
| Worker secret `OBSERVER_TOKEN` and GitHub secret `MONITOR_R2_TOKEN` | Matching random 256-bit value scoped to these two routes |
| Cron Worker `financial-news-observer-cron` secret `GITHUB_DISPATCH_TOKEN` | Fine-grained GitHub PAT (`Actions: Read and write` on this repository only) for `workflow_dispatch` |
| GitHub variables `MONITOR_IDENTITY_PROVIDER` and `MONITOR_SERVICE_ACCOUNT` | Keyless Google identity for scheduler details, execution listings and ordinary project logs |
| GitHub variable `MONITOR_SCHEDULE_ENABLED` | Only `true` permits scheduled dispatches (`scheduled=true`) |
| GitHub variable `MONITOR_WRITES_ENABLED` | Only `true` permits workflow writes. Manual runs also require the publish checkbox. |

The Google provider restricts tokens by numeric repository and owner IDs, main branch, workflow path and manual or scheduled trigger. The custom role grants only `cloudscheduler.jobs.get`, `run.executions.list` and `logging.logEntries.list`. Neither Cloudflare Worker has Google credentials, and the cron dispatcher has `workers_dev = false` with no HTTP route or R2 bindings. Monitor jobs have read-only GitHub access and permission to request identity tokens.

## Rehearsal and rollout

1. Run the Python tests above and `node --test deploy/status/worker.test.mjs deploy/status-cron/worker.test.mjs`. For Worker changes run `wrangler deploy --config deploy/status/wrangler.toml --dry-run` (and `deploy/status-cron/wrangler.toml`) before deploying the same configuration without `--dry-run`. Deploy only to the designated account. Review both bindings and keep native R2 public access off. For a new installation or rotation, set matching secrets through secure input to Wrangler and GitHub. Do not commit tokens or print them in logs.
2. With writes disabled, dispatch **Observe collector status** from main. Confirm the hosted identity reads all sources and private history. The CLI without flags performs the same dry run with the `MONITOR_R2_TOKEN` environment variable. The local `--publish` flag explicitly writes both objects independent of the GitHub switches.
3. Enable writes for a manual publication. Verify the status URL anonymously and confirm the history URL returns HTTP 403. Repeat to check conditional replacement. A missing object requires `If-None-Match: *`. Otherwise the Worker passes the original ETag to R2 with `If-Match`. HTTP 412 requires a fresh observation. A public failure leaves the private observation available for the next run.
4. Confirm the desktop **System history** tab matches the public observation. Set `MONITOR_SHOW_STATUS=0` before launch to hide the tab. Check the hosted workflow duration and usage before enabling the schedule. Compare actual start times with scheduled times. When a check is delayed past expiry, the reader displays Unknown.

## Cost controls and rollback

The cron dispatcher executes 33 UTC triggers per day (~0.03% of the 100,000/day Workers Free limit) and filters them in `America/New_York` so the observer runs 30 times per ordinary New York day, hourly plus six at quarter hours between 18:15 and 20:00. A 31-day projection of 930 checks uses 1,860 R2 writes and 1,860 reads before retries, manual runs and public traffic. The status Worker caps private and public payloads at 8 MiB and 2 MiB respectively. Each accepted public GET makes one R2 read. At the [Workers Free limit](https://developers.cloudflare.com/workers/platform/limits/) of 100,000 requests per UTC day, this route can make at most 3.1 million public reads in 31 days. Exhausting that shared limit can also affect Pages Functions.

[R2 Standard free allowances](https://developers.cloudflare.com/r2/pricing/) are shared across the account. Check the other buckets, storage and operation totals before changes. Keep the Workers Free plan. The Worker limit does not cap unrelated R2 use. Do not assume a billing alert blocks charges. Recheck usage if unrelated workloads grow or the plan changes.

To pause, set both GitHub switches to `false` (this stops scheduled dispatches immediately without modifying Cloudflare). Keep the objects and their original timestamps. The last snapshot expires locally. Revoke `OBSERVER_TOKEN` or `GITHUB_DISPATCH_TOKEN` to stop direct writes or scheduled dispatches if needed. Leave collection, the model cache and manual recovery alone.

## Phase 4 rollout

The three optional [snapshot sections](MONITORING_SPEC.md#public-snapshot-v1) use the existing status endpoint. Older readers reject extra fields. The hosted workflow keeps the original public fields until the repository variable `MONITOR_PHASE4_ENABLED` is `true`. Private incident tracking starts with the first successful write using the updated observer. Dry runs validate the full schema. A local `--publish` bypasses repository switches, so use `--core-only` with it during reader rollout.

1. Run the offline monitoring tests above and `npm test` in `frontend`. Deploy the dashboard, update the desktop reader and verify both can read the original snapshot. Rebuild the [Cloud Run collector image](CLOUD_RUN_SETUP.md) to pick up the wrapper that forwards stage measurements when a job cannot commit its report. The manual workflow reads its wrapper from the repository.
2. Run **Observe collector status** without publishing. Confirm the existing public observation is unchanged. After the reader deployment passes production verification, enable `MONITOR_PHASE4_ENABLED` and compare the next public observation with **System history** on the desktop. Reload tabs opened before the deployment. To roll back, disable the variable, verify a fresh core-only observation and then restore older readers.
3. Check the latest scoring date and checkpoint before interpreting class shares. Only newly instrumented reports provide [M8 evidence](MONITORING_SPEC.md#m8-model-output-monitoring). Older reports can still provide duration, request and scoring counts. A missing measurement stays unavailable.

### Review incident observations

With the observer's existing private read access, run the following command to see one row per recorded daily slot. It reads history without polling the collector or writing either object.

```sh
python -m src.ingestion.monitor_observer --review-incidents
```

Review at least 14 distinct daily slots. Compare openings and recoveries against scheduler, stage and production verification times. Investigate missing slots, incomplete reads and gaps before counting them as evidence. Record the dates, false alarms, missed incidents, threshold changes and the decision on delivery. Repeated checks of a slot count once toward the review. A missing source and a gap after expiry are separate monitoring incidents.

The desktop keeps transition keys in `.finnhub-cache/incident-transitions.json`. The first fresh observation establishes a baseline. Reopening the app or re-enabling the notification preference does not replay old transitions. New incident delivery remains off through `INCIDENT_NOTIFICATIONS_ENABLED` in [the Windows monitor](../tools/finnhub_monitor.pyw). The public rollout switch does not enable notifications.

### Resource estimates

Leave the optional `MONITOR_RESOURCE_RATES` GitHub secret unset until the rate assumptions have been checked against a dated usage sample. The observer accepts a private JSON object with `currency` set to `USD`, `rate_date` in YYYY-MM-DD format and a `rates` object. Provide `finnhub_request` per HTTP attempt and the applicable effective prices per wall second under `cloud_run_execution_second` and `github_actions_execution_second`. Record a zero only for a verified zero rate. Never include credentials or account information.

The dashboard reports the last 30 New York dates. It multiplies request and execution counts by the corresponding rates, including costs of failed attempts. It divides the total by distinct new articles from committed revisions and scales by 1,000. No estimate appears if pricing, required measurements or source access are incomplete, or no new articles were committed. The public estimate excludes research providers, storage, deployment, monitoring, taxes, credits and active or unobserved attempts. It cannot reconcile an invoice.

## Automatic collection recovery

See the [December 2026 collection incident](INCIDENT_2026-12-28_FINNHUB.md) for launch failures, late ticker associations and how to audit volume warnings.

The observer stays read-only toward collection. A separate [recovery workflow](../.github/workflows/recover-collection.yml) runs after a successful observation on main. Its standard Ubuntu runner checks the validated public snapshot and the recent collection workflow list. It uses no Google credentials or R2 write access. Set the repository variable `COLLECTION_RECOVERY_DISABLED=true` to pause automatic dispatch without stopping observation, scheduled collection or manual recovery.

The [recovery check](../src/ingestion/recover_collection.py) requires a failed current scheduled slot and a failed collection stage with reason `collection_failed`. This reason includes exhausted [empty-feed probes](../src/ingestion/AGENTS.md#daily-refresh) and other collector process errors. A publication or model error alone does not qualify. Expired evidence, a missing source, an active run, a successful collection or the final three hours before the next scheduled slot suppress dispatch.

The first observation after each threshold of 30 minutes, 2 hours and 6 hours from failure can trigger **Collect Finnhub news**. Actual times depend on observer and queue delays. Missed thresholds do not cause a burst. A manual run counts toward the limit of three attempts. Each run reads the existing checkpoint, so late stories are merged by ID. Recovery is a separate attempt and the scheduled failure stays in the historical denominator.

Empty-response probe rounds appear in `api.empty_retries` on successful collection reports. Public retry totals include these rounds plus HTTP retries. Exhaustion is visible in the failed execution log. The existing 40-minute Cloud Run timeout and single scheduled execution remain unchanged. The three immediate waits total at most nine minutes. Delayed runs use [standard public GitHub runners](https://docs.github.com/en/billing/concepts/product-billing/github-actions), with no new scheduler, image or cloud task. The gate is disabled for private repositories. Keep the existing provider pacing and free-plan accounts.

## Interpreting partial history

Private schema v1 keys attempts by source, execution ID and attempt number. It retains today and the previous 90 New York dates plus the preceding verified publication when known. A cold read requests up to 150 Cloud executions, 100 GitHub collector runs and 30 days of cloud stage markers. Later reads overlap earlier log queries. The observer checks recent CI runs and looks up incomplete publications by full revision. A shallow checkout cannot attribute historical additions at its boundary. Missing evidence stays unknown.

The [metric definitions](MONITORING_SPEC.md#m6-historical-metrics) use elapsed slots since coverage began. Manual recovery can advance freshness but cannot replace a missed scheduled run. Scheduled success uses collector outcomes. Publication success counts each required revision once. Latency needs a matched invocation and production verification. Missing legacy counts stay null, including distinct linked articles when only a positive association count was recorded. The [public reader](../src/ingestion/monitor_export.py) checks timestamps, field names, counts, ratios and allowed codes. It recomputes expiry locally even when no newer observation arrives.
