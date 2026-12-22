# Daily news collection on Cloud Run

> **Historical rollout plan.** For the current deployed Cloud Run configuration and rehearsal record, see [CLOUD_RUN_SETUP.md](CLOUD_RUN_SETUP.md).

## Free-tier-only deployment decision

Start locally. A paid billing account can incur overages even with a budget alert. Trial credits expire and do not establish that the production job fits the ongoing free allowances. Keep production on its current scheduler until the full path fits the available allowances and the account meets the zero-charge requirement. See [the setup guide](CLOUD_RUN_SETUP.md).

## Schedule and report date

Run one collection every day at 18:30 in America/New_York. Monday's run starts on Tuesday at 05:30 in Vietnam during US daylight saving time or 06:30 during US standard time. The daily cadence also collects weekend news.

Use the finalized collection report to select the latest completed US trading session covered by the query. Use the actual collection finish time as the evidence cutoff, subject to the existing end-of-session-date headline limit. Preserve the snapshot cursor for catch-up. A holiday, weekend or retry must not create a fictitious session or replace a fresh published assessment.

Render the stored session_date as a calendar date in the dashboard heading, selector and saved-close label. Display the collection timestamp separately with its timezone. Align the publisher's manual default and CLI help with 18:30 New York time at cutover. Use a recorded cutoff for historical reproduction when available.

## Rollout

1. Select a billing-enabled project and a region. Enable Cloud Run, Artifact Registry, Secret Manager and Cloud Scheduler. Enable Cloud Build if building in Google Cloud.
2. Create a Docker image repository and a runtime service account. Give the runtime account access to the individual Finnhub, Groq and GitHub secrets. Give a separate scheduling account permission to invoke the deployed job.
3. Package the collector, CPU inference and research publisher. Read the latest repository state on each execution. Commit snapshot, cursor, reports and history together. Verify GitHub push permissions and the existing push-triggered CI deployment.
4. Execute manually with production writes disabled. Inspect collection telemetry, research bundles and their session dates. Test winter and summer Mondays, a Friday viewed Saturday in Vietnam, an early close, a holiday, and a retry across New York midnight.
5. Verify a production execution, the commit, CI deployment and dashboard date. Coordinate the switch so only one scheduler writes at a time. Remove the GitHub cron, retain manual recovery and configure Cloud Scheduler with `30 18 * * *` and `America/New_York`.
6. Check the first scheduled start, collection finish and dashboard publication. To roll back, pause Cloud Scheduler, wait for active executions to finish, then restore the GitHub schedule.
