# Missing Yahoo Finance closing prices in the December 23 research run

**December 23, 2026 U.S. trading session** · Daily research for all 15 tracked securities

**Status as of December 24, 2026** · Reproduced locally. Production recovery remains unverified.

## Summary

The December 23 research run had a closing price for December 23 but lacked the December 22 close for every ticker. That gap invalidated both return windows for all 15 companies. Readers saw **Insufficient evidence** on every report. The publisher rejected eight model responses and substituted a safe fallback. Seven responses already met the abstention requirement.

The most likely trigger was a temporary gap in the daily history delivered through Yahoo Finance and yfinance. The original responses were not retained, so the investigation cannot establish whether Yahoo omitted a row, supplied a null close, or whether the client lost the value during processing.

The **confirmed failure in our pipeline** was that the publisher accepted incomplete history without trying to recover observations it had already published. It then asked the model to choose a stance even though the validation rules allowed only abstention. The validator protected readers from unsupported assessments. The monitor reported the resulting validation failures but gave no indication that all 15 companies shared a market data gap.

## Impact and detection

The [status feed](https://financial-news-status.tuthephong4629.workers.dev/status.json) recorded `degraded` with the sole reason `research_warning` at 06:00:51 UTC on December 24. The research stage completed with `research_invalid_reports`. Its counts distinguish the model responses from the reports readers could open.

| Outcome | Companies | Published result |
| --- | --- | --- |
| 8 model responses failed the mandatory abstention rule | AAPL, JNJ, JPM, LLY, MA, MSFT, V, WMT | The publisher generated an **Insufficient evidence** fallback. |
| 7 model responses passed validation | AMZN, BRK-B, GOOGL, META, NVDA, PG, TSLA | The model returned **Insufficient evidence**. |

All 15 reports were published, with zero missing and zero reused. All 30 return percentages were unavailable. The run collected and classified 550 new articles, linked four existing articles and verified publication of an archive containing 133,089 articles. The earlier BRK-B empty-news warning was a separate event. BRK-B passed research validation in this run.

## Timeline

All times are UTC. The affected run began at 18:30 New York time on December 23, or 06:30 Vietnam time on December 24. The available evidence does not establish when the provider issue began or ended.

| Date and time | Evidence |
| --- | --- |
| Dec 22, 23:35:33 | The previous publication's market cutoff. All 15 reports contained a December 22 close. |
| Dec 23, 23:30:15 | Cloud Run execution `news-collector-7hlbn` started. |
| Dec 23, 23:31:50 | News collection finished. |
| Dec 23, 23:34:33 | Classification finished and research began. The publisher used this time as the common cutoff. |
| Dec 23, 23:51:37 | Research finished with 7 valid responses, 8 invalid responses and 0 reported provider failures. |
| Dec 23, 23:51:38 | The collector committed the [affected publication](https://github.com/hiIamShiba/financial-news-analysis-system/commit/daef29ad1146021871d206b31421f456582177f0). |
| Dec 23, 23:54:11 | The observer recorded a verified production publication. |
| Dec 24, 06:00:51 | The observer still reported degraded health. |
| Dec 24, during investigation | Fresh history requests returned all 15 December 22 closes. Each matched the prior publication to six decimal places. A separate request still lacked META's December 23 close. |

The application assigned the common cutoff to the market observations' `fetched_at` field. Those timestamps cannot establish the exact time of each provider request.

## Root cause investigation

### 1. The gap affected the same session across all securities

The [December 22 publication](https://github.com/hiIamShiba/financial-news-analysis-system/commit/135d570a8b9da5140a422df9f61aab924a3c5332) and December 23 publication shared 33 dated prices per ticker. All 495 overlapping closes matched. Every December 23 series skipped directly from December 21 to December 23. Each market record had status `partial`, two `missing_bar` gaps naming December 22 and two null return percentages.

For example, [AAPL on December 22](../data/published/research/v1/AAPL/bundles/AAPL-2026-12-22-7fbb4b3f552c.json) recorded a close of 341.540009. The [next AAPL report](https://github.com/hiIamShiba/financial-news-analysis-system/blob/daef29ad1146021871d206b31421f456582177f0/data/published/research/v1/AAPL/bundles/AAPL-2026-12-23-2a73e361be07.json) retained the December 23 close of 342.429993 but lacked the December 22 observation.

Even though December 22 was inside both windows, omitting it shifted the row count back one session. The calendar check correctly suppressed both calculations.

| AAPL horizon | Start selected with the gap | Correct start after recovery | Restored return |
| --- | --- | --- | ---: |
| 5 sessions | Dec 15 | Dec 16 at 326.570007 | +4.856535% |
| 20 sessions | Nov 23 | Nov 24 at 354.070007 | −3.287489% |

These are replay results. The original reports retained null percentages.

### 2. Two input failures explain the same stored evidence

The [production loader](https://github.com/hiIamShiba/financial-news-analysis-system/blob/daef29ad1146021871d206b31421f456582177f0/src/app/dashboard_market.py#L307-L352) requested daily history from November 4 through December 23, with December 24 as the exclusive end. It used the `Close` column with `auto_adjust=False`. It skipped rows whose close was missing or non-finite. A missing row and a row with a non-finite close therefore left identical evidence downstream.

The investigation replayed both cases at the `Ticker.history` boundary using the production code. Each case reproduced every stored market field for all 15 companies. Restoring only the December 22 close made all 30 returns computable under the same request bounds and cutoff. The preceding code revision also passed these controls. This rules out the recent cutoff filter and the trading calendar as explanations for dropping a usable, correctly dated December 22 close.

A later direct observation on December 24 at 06:14:22 UTC showed how the feed can return an incomplete row. Yahoo's chart response for META returned HTTP 200 and a December 23 row with opening, high and low prices and a volume of 8,088,818 shares. Both close fields were null. yfinance 1.8.0 exposed the close as `NaN`. This example concerns a different session. It supports the suspected mechanism without proving the contents of the earlier responses. A [similar yfinance issue](https://github.com/ranaroussi/yfinance/issues/2895) provides context only.

### 3. The publisher amplified the data gap

The [quality check](https://github.com/hiIamShiba/financial-news-analysis-system/blob/daef29ad1146021871d206b31421f456582177f0/src/app/assessment_pipeline.py#L188-L205) flagged `missing_return_5` and `missing_return_20`. The model still received a request. The [validator](https://github.com/hiIamShiba/financial-news-analysis-system/blob/daef29ad1146021871d206b31421f456582177f0/src/app/assessment_pipeline.py#L366-L390) rejected any other stance, including **Wait**. All eight fallback reports recorded `forced_insufficient`. The public records do not identify the original rejected stances.

The [publisher's counters](https://github.com/hiIamShiba/financial-news-analysis-system/blob/daef29ad1146021871d206b31421f456582177f0/src/app/publish_research.py#L703-L730) counted explicit provider errors separately from invalid model responses. A successfully returned partial series did not set a market error. That explains the zero provider failures. A repeat collection could also reuse a published abstention because the freshness check did not require complete returns.

## Remediation and verification

**Local changes under review.** The implementation remains separate from the incident fixture and this report. No production deployment or report regeneration took place during the investigation.

| Change | Safety condition or expected result |
| --- | --- |
| Recover missing interior closes from the latest complete earlier indexed report. | Require the same ticker, provider, currency and split-adjusted basis, matching overlapping closes, and eligible timestamps. Preserve the original observation IDs and timestamps. Record restored dates in the market revision. |
| Require the target session's own closing price. | Never substitute an older price or interpolate. If history conflicts or a required return remains unavailable, retain the gap. |
| Abstain before calling the model when a required return is missing. | Validate the deterministic assessment, count zero model calls and report a market provider warning. Preserve the existing citation and numeric checks. |
| Retry incomplete reports when another collection covers the same session. | A successful repair creates a new bundle. Retain the original for audit and rollback. |

The local publication replay used the original news and market inputs and a stub model. All 15 recovered closes matched the previous publication, and all 30 returns matched independent calculations. This verifies the market repair and publication path. It does not predict how a live model would respond. The local test runs passed 220 Python tests and 52 frontend tests.

### Reproduce the incident offline

Commit `dcd1741` contains the [fixture](../data/fixtures/market/missing-close-2026-12-23.json) and [replay test](../tests/test_market_close_incident.py). The fixture reconstructs published observations at six-decimal precision. It contains no raw Yahoo response. From the repository root, run the following command with Python.

```sh
python -m unittest discover -s tests -p "test_market_close_incident.py" -v
```

The test checks both failure modes and a complete-history control for every ticker. It requires no network, model credentials or local search index. The separate recovery tests are part of the implementation under review.

### Production follow-up

1. **Improve diagnostics.** Record the actual request time, symbol, requested range, returned row count, absent trading dates and dates with non-finite closes before filtering. Track recovered dates and unresolved gaps separately. Keep credentials, raw model output and full provider payloads out of public telemetry.
2. **Verify the next eligible run after deployment.** Check all 15 reports for correct endpoints, complete returns or an explicit warning, valid citations and no missing coverage. Confirm the observer sees a verified publication and no remaining research warning before declaring recovery.
3. **Treat historical repair separately.** If a corrected December 23 edition is authorized, preserve the original cutoff and evidence availability, publish a new revision and retain the original index history. If the repaired series fails the checks, restore the prior index using the [rollback procedure](DASHBOARD_RELEASE.md#3-publication-rollback-and-shadow-isolation).

### Operational evidence

The [collection record](https://github.com/hiIamShiba/financial-news-analysis-system/blob/daef29ad1146021871d206b31421f456582177f0/data/raw/collection_runs.jsonl) and [Cloud Run execution logs](https://console.cloud.google.com/run/jobs/executions/details/us-central1/news-collector-7hlbn?project=deft-observer-517316-u7) tie the incident to the published revision. Cloud access is required to inspect the logs. They contain stage totals and timing but lack the original daily rows needed to attribute the upstream failure more precisely.
