# Independent collector observer

The [observer workflow](../.github/workflows/observe-status.yml) reads Cloud Scheduler, Cloud Run executions and stage events, GitHub collector runs, the tracked report file and exact-revision CI checks. It never dispatches a collection, runs a model, changes the research archive or deploys the site. Collection continues when observation fails.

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

## Storage and access

Use a dedicated observer service account with read access to the existing scheduler job, Cloud Run executions and relevant Cloud Logging entries. Restrict workload identity federation to this repository's observer workflow on the main branch. Keep collector secrets, dispatch rights and site deployment credentials out of the observer. GitHub Actions gets read access to contents and Actions and permission to request an identity token. See [Google authentication for GitHub Actions](https://github.com/google-github-actions/auth) and [Cloud SDK setup](https://github.com/google-github-actions/setup-gcloud).

Configure two distinct buckets. Scope object read and replacement permissions to the designated objects. Verify the history bucket denies unauthenticated access before the first write. Do not grant public access to history or reuse the model bucket.

| Repository variable | Purpose |
| --- | --- |
| `MONITOR_IDENTITY_PROVIDER` | Full workload identity provider resource name |
| `MONITOR_SERVICE_ACCOUNT` | Dedicated observer identity |
| `MONITOR_HISTORY_BUCKET` | Private bucket name for `history-v1.json` |
| `MONITOR_STATUS_BUCKET` | Separate bucket name for `status.json` only |
| `MONITOR_SCHEDULE_ENABLED` | Only `true` permits scheduled jobs |
| `MONITOR_WRITES_ENABLED` | Only `true` permits workflow writes. Manual runs additionally require the publish checkbox. |

For local storage checks, install the observer dependency with `python -m pip install "google-cloud-storage>=3,<4"`. Set the two bucket environment variables to bare names and configure application default credentials for the observer identity. Run `python -m src.ingestion.monitor_observer` to read private history and validate a candidate in memory. The explicit local `--publish` option writes both objects. The two enablement variables govern GitHub Actions only.

## Rollout and rollback

1. Leave both switches unset. Dispatch **Observe collector status** from main with publishing unchecked. Confirm access and compare the observed state and timestamp with the desktop Pipeline view.
2. Rehearse with restricted test buckets. Check the [project cost constraints](CLOUD_RUN_SETUP.md), then enable scheduled dry runs to measure start delays, including across the daily run window. The schedule targets 30 checks on a normal New York day, hourly plus six additional checks at quarter hours between 18:15 and 20:00. Compare actual check timestamps with the intended times. Review runner use, storage operations, retained object versions, logging reads and outbound traffic. At full cadence a 31-day month with 30 daily checks has 930 checks and up to 1,860 object replacements, before retries or manual runs. This is a workload estimate, not a billing guarantee.
3. Switch off scheduled jobs before enabling writes for a manual test. Confirm a repeated check keeps one entry per attempt. Verify the history object remains private, the public candidate contains only [approved fields](MONITORING_SPEC.md#public-snapshot-v1), and its expiry is unchanged after a rejected write. A generation conflict requires a fresh run. Never force an overwrite.
4. After access, timing and cost checks pass, configure production storage. Enable anonymous reads only for the dedicated status feed. Verify `https://storage.googleapis.com/BUCKET/status.json` without credentials, including the intended site's cross-origin read before Phase 3. Set `MONITOR_STATUS_BUCKET` locally before launching the desktop monitor to add **System history**. Check the 30-, 7- and 90-day summaries and the last verified publication, then enable the schedule. A failed public fetch or expired snapshot displays Unknown with the last observation time.
5. For rollback disable both switches. Keep both objects and their timestamps. The previous public snapshot expires on its original schedule. Unset the desktop bucket variable to hide the optional tab. No change to collection or manual recovery is needed.

## Interpreting partial history

Private schema v1 keys attempts by source, execution ID and attempt number. It retains today and the previous 90 New York dates plus the preceding verified publication when known. A cold read requests up to 150 Cloud executions, 100 GitHub collector runs and 30 days of cloud stage markers. Later reads overlap earlier log queries. The observer checks recent CI runs and looks up incomplete publications by full revision. A shallow checkout cannot attribute historical additions at its boundary. Missing evidence stays unknown.

The [metric definitions](MONITORING_SPEC.md#m6-historical-metrics) use elapsed slots since coverage began. Manual recovery can advance freshness but cannot replace a missed scheduled run. Scheduled success uses collector outcomes. Publication success counts each required revision once. Latency needs a matched invocation and production verification. Missing legacy counts stay null, including distinct linked articles when only a positive association count was recorded. The [public reader](../src/ingestion/monitor_export.py) checks timestamps, field names, counts, ratios and allowed codes. It recomputes expiry locally even when no newer observation arrives.
