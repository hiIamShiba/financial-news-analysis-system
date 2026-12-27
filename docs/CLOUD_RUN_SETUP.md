# Prepare the collector from scratch

## Production configuration

Cloud Scheduler invokes the regional `news-collector` job at `30 18 * * *` in `America/New_York`. The collector runs one task with 2 vCPU, 4 GiB, a 40-minute timeout and zero task retries. The model cache lives in a same-region Standard bucket. A repository-scoped deploy key allows the job to push snapshots to main and trigger the dashboard deployment.

If the Cloud Run launch request fails, `news-daily-1830` retries after 60 seconds and then after another 120 seconds. The [retry policy](https://docs.cloud.google.com/scheduler/docs/configuring/retry-jobs) uses a count limit with no duration override. To restore it on the existing HTTP job, run this command in the production project.

```sh
gcloud scheduler jobs update http news-daily-1830 --location=us-central1 --max-retry-attempts=2 --min-backoff=60s --max-backoff=120s --max-doublings=1 --max-retry-duration=0s
```

Once Cloud Run accepts the request, failures inside the collector follow the [collection recovery rules](MONITORING_OBSERVER.md#automatic-collection-recovery). If all launch attempts fail, check Cloud Run executions and GitHub runs before starting **Collect Finnhub news** on `main`. A lost acknowledgement can leave a job running. Leave the backfill date blank for a missed daily run. Manual recovery refreshes the archive while the missed scheduled start remains in monitoring history.

The scheduler uses daily collection even on market holidays. The publisher selects the latest completed US session covered by the collection and skips already published, fresh assessments. Use `REFRESH_SESSION=1` on a single Cloud Run execution when a deliberate re-assessment of that session is needed.

## Local rehearsal

Use Docker Desktop with Linux containers. From the repository root, build only the deployment directory. This keeps news snapshots, local model files and credentials out of the build context.

```sh
docker build --platform linux/amd64 -t finnhub-collector:preview deploy/cloud-run
docker run --rm --network none --entrypoint python finnhub-collector:preview -c "import torch, yfinance; from transformers import pipeline; print(torch.__version__, yfinance.__version__)"
docker image ls --tree finnhub-collector:preview
```

The entry point checks out current main, collects news, updates sentiment, calls the research publisher, and prints publication telemetry and staged file changes. Preview mode performs real provider calls when credentials are supplied and discards the temporary checkout on exit. Use only free-plan provider credentials. The production mode, PUBLISH_MODE=push, adds a normal Git push to main, which triggers the repository's existing CI workflow. A racing push fails instead of overwriting newer data.

The Cloud Run image contains the collector entry point. Rebuild the image and update the job after the repository changes land to capture stage outcomes and the full pushed revision in the execution log. The entry point uses the same publisher arguments when the checkout predates monitoring. Runs from an older image or checkout may have incomplete stage evidence.

The local Linux amd64 build on December 10, 2026 had 376 MB of compressed content. The network-disabled import check passed with CPU PyTorch 2.5.1 and yfinance 1.8.0. One such image fits the 0.5 GB storage allowance if that allowance is available. The model downloads on demand during inference.

### Live rehearsal on December 10, 2026

The preview ran in a fresh local Linux container with 2 vCPU, 4 GiB of memory, a memory-backed checkout and an empty model cache. It ran before the December 10 New York close and selected the December 9 session. Finnhub returned 544 new articles in 30 requests with zero retries. Collection took 69 seconds and CPU sentiment inference took 126 seconds. Research publication took 256 seconds. The batch covered all 15 tickers but only three assessments passed validation. Eleven were marked rate-limited after Groq's circuit breaker opened and one failed numeric validation.

| Measurement | One run | Projection for 31 similar runs in us-central1 |
| --- | ---: | ---: |
| Container elapsed time | 473.8 seconds | 4.08 hours |
| Allocated CPU | 2 vCPU | 29,376 of 240,000 free vCPU-seconds |
| Allocated memory | 4 GiB, peak use 1.38 GiB | 58,751 of 450,000 free GiB-seconds |
| Container network transmission | 40,358,748 bytes | 1.17 GiB before production pushes |

Compute has ample headroom in this sample. Docker counts transmitted interface bytes, including transport overhead. Google's billing meter can differ. The local projection exceeds the documented 1 GiB North American outbound allowance, so the rehearsal does not establish zero-cost operation. Simulated thin Git packs for six recent collection commits averaged 150 KB per push. Preview did not push to GitHub. One day's sample also cannot establish the duration of a complete, unthrottled report.

For a second rehearsal, test serving the pinned model from a same-region storage bucket and measure outbound traffic again. Keep one image revision within the available registry allowance. Check report validation and free-plan Groq limits before cutover. [Cloud Run Jobs networking costs](https://docs.cloud.google.com/run/docs/jobs-cost-optimization)

### Cached-model and paced-request rehearsal

On December 10, a second local preview used the same Linux image and resource limits, a read-only copy of the pinned FinBERT snapshot, and offline model loading. It inserted a 65-second delay between ticker assessments and used an empty publication directory so all 15 December 9 reports required fresh assessments. The reporting date was the latest completed US session at execution time.

| Check | Result |
| --- | --- |
| FinBERT cache | Classified one new article with zero additional bytes transmitted during inference. The earlier run had 544 new articles, so these runs do not isolate the effect of caching on runtime. |
| Groq | 15 live assessment calls, 37,439 tokens, zero provider failures. |
| Report validation | 13 of 15 passed. AAPL returned a mismatched bundle ID, an unsupported stance and an unsupported 5.7% figure. GOOGL's five-day return of −1.68% failed validation. |
| Timing | 19 minutes 14 seconds end to end, with peak container memory of 1.47 GiB. |
| Network | 5,505,666 bytes transmitted, including 5,282,290 during checkout. A local Git thin pack added an estimated 45,441 bytes for a production push. |

At one comparable run per day, 31 runs project to 0.160 GiB of outbound traffic, 71,542 vCPU-seconds and 143,084 GiB-seconds. The traffic estimate includes the Git payload and excludes initial cache population and actual Git push protocol overhead. A hosted deployment must provide the pinned model on every execution, for example via same-region storage. The local mount did not exercise that cloud path or Google's billing meter. This experiment did not change the production scheduler, publisher or validation rules.

## Verify the ongoing free allowances

| Service | What to establish before deployment |
| --- | --- |
| Cloud Run Jobs | In us-central1 the monthly allowances are 240,000 vCPU-seconds and 450,000 GiB-seconds. Multiply configured CPU and memory by the whole execution time and the number of executions, including rehearsals and retries. At 2 vCPU and 4 GiB, 31 runs of 30 minutes consume 111,600 vCPU-seconds and 223,200 GiB-seconds. This is a sizing example. |
| Artifact Registry | The free storage allowance is 0.5 GB per billing account. Measure the compressed image layers and account for retained revisions and other repositories. |
| Scheduler | One daily trigger uses one of three free jobs per billing account. A paused job still counts. |
| Other services | Include outbound Git pushes, secrets and access operations, logs, and any cloud builds or staging storage. Check the existing Finnhub and Groq accounts are on free plans. |

Sources: [Cloud Run pricing](https://cloud.google.com/run/pricing), [Google Cloud Free Tier](https://docs.cloud.google.com/free/docs/free-cloud-features), [Scheduler pricing](https://cloud.google.com/scheduler/pricing).

## Account and cutover

The manual Cloud Run preview in us-central1 succeeded on December 10, 2026. Execution `news-manual-preview-nxt9p` completed in 28 minutes 42 seconds. The container loaded FinBERT from the regional cache, classified 90 articles and ran research-prompt-v1.1 with 65-second Groq pacing. All 15 tickers, including AAPL and GOOGL, logged valid_report=true and cache_hit=false for the December 9 US session. This was a pre-close manual execution with isolated preview output. [Cloud Run execution](https://console.cloud.google.com/run/jobs/executions/details/us-central1/news-manual-preview-nxt9p?project=deft-observer-517316-u7)

1. Keep the initial build and tests local. Verify whether the implementation fits ongoing allowances before creating remote resources. A Google account and a billing account linked to a project are prerequisites for Cloud Run.
2. An eligible new customer can choose Google's non-billable Free Trial for a temporary rehearsal. Review the signup terms personally. Leave the account in trial status for protection against Google Cloud charges. It ends after 90 days or when its credit is exhausted. The trial alone cannot host a permanent scheduler. [Free Trial FAQ](https://cloud.google.com/signup-faqs)
3. If deployment satisfies the free-tier constraint, choose a project and region. Create the runtime identity, scheduler identity and secrets described in this guide. Expose FINNHUB_API_KEY, GROQ_API_KEY and optionally GROQ_API_KEY_BACKUP to the job. Production mounts the repository-scoped SSH deploy key from Secret Manager at /secrets/github/key. The runtime verifies GitHub against the pinned public host key.
4. Deploy the job first in preview mode with one task, zero automatic retries, and a bounded timeout based on measured runtime. Inspect the collection timestamp, session date, ticker coverage, provider failures and report status before any production push. The first production run must demonstrate a successful snapshot commit and dashboard deployment.
5. Enable the 18:30 America/New_York trigger only after the production verification and coordinated retirement of the GitHub timer. If perpetual zero-charge operation cannot be established, keep the current runner or use an already available always-on computer.

### Console settings for an approved rehearsal

For the first cloud preview, use a non-billable Free Trial account if eligible. Create a project in the [project selector](https://console.cloud.google.com/projectcreate), then check its linked account in [Billing](https://console.cloud.google.com/billing). The project ID is shown alongside the display name. The job and bucket region are chosen separately when creating those resources.

Before building the preview image, confirm the 65-second delay in the local entry point. Before executing the job, confirm the revised research prompt is on GitHub main, because the container clones main at startup.

Use a regional Standard Cloud Storage bucket in us-central1 for the pinned model. Upload the materialized contents of the rehearsal's hub directory under the bucket prefix `hub/`, preserving the `models--PhongTuThe--finbert-financial-sentiment/snapshots/5d87bdaec1c997dd8d8feb0750343191b06131af/` subdirectory. Grant the runtime identity Storage Object Viewer on the bucket. Mount it read-only at `/cache`. Set `HF_HOME=/cache`, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1` and `PUBLISH_MODE=preview`. For the measured configuration choose 2 vCPU, 4 GiB, one task, zero retries and a 40-minute task timeout. Inspect the reported session, coverage and invalid_reports after each manual execution. [Cloud Storage volume mounts for jobs](https://docs.cloud.google.com/run/docs/configuring/jobs/cloud-storage-volume-mounts)

| Console page | Setting |
| --- | --- |
| Project selector → New project | Record the project ID. Select us-central1 for the pricing example above. |
| APIs & Services → Library | Enable Cloud Run Admin API, Artifact Registry API, Secret Manager API and Cloud Scheduler API. A local Docker build avoids a Cloud Build submission. |
| IAM & Admin → Service Accounts | Create news-collector for execution and news-scheduler for invocation. The deployer needs permission to act as the runtime identity. |
| Secret Manager | Create the provider secrets. Grant the runtime identity Secret Manager Secret Accessor on those secrets individually. |
| Artifact Registry → Repositories | Create one regional Docker repository. Push one verified Linux amd64 image after checking available storage. Retained image versions count toward storage. |
| Cloud Run → Jobs → Create job | Select the image, runtime identity and secret references. Use one task, preview mode and zero retries for the first execution. Inspect execution logs after running manually. |
| Cloud Run → Job → Triggers | At production cutover, grant the scheduler identity Cloud Run Invoker on this job. Choose the daily cron and timezone from the rollout plan. |

[Create a Cloud Run Job](https://docs.cloud.google.com/run/docs/create-jobs) · [Configure job secrets](https://docs.cloud.google.com/run/docs/configuring/jobs/secrets) · [Schedule a job](https://docs.cloud.google.com/run/docs/execute/jobs-on-schedule)
