# December 27–28, 2026 news collection and volume alerts

All operational times below use Vietnam time (ICT). Finnhub queries use UTC dates. The volume comparison uses New York dates.

## What happened

On December 27 at 06:30, Cloud Scheduler received HTTP 500 from the Cloud Run launch endpoint. No collector execution appeared. The scheduler had zero retries, and the GitHub recovery workflow requires an execution that failed during collection. The logs did not establish why the endpoint returned 500. A [manual collection](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/52085310922) restored 193 articles. The next scheduled run on December 28 started on time.

That scheduled run reported eight new TSLA articles against a weekend median of 38. The previous manual run had already added 20 on the same New York Sunday. Both runs counted only IDs newly added to the archive. Dividing 28 additions between two runs made the second look unusually small. A separate check found three more TSLA IDs in later Finnhub responses, including one dated December 26 UTC that the next scheduled sweep would have skipped.

## What changed and why

* **Launch retries.** The [scheduler configuration](CLOUD_RUN_SETUP.md#production-configuration) now retries after 60 seconds and then another 120 seconds. This covers a transient launch failure without retrying the entire task after a successful launch. Check for an existing execution before manual recovery because a lost acknowledgement can leave work running.
* **Late articles.** At 18:30 in New York, the Vietnam cursor is already one date ahead of UTC. [The collector](../src/ingestion/collect_news.py) now starts two days before the cursor and refreshes the overlap without stale disk responses. This revisits the preceding full UTC day. An older gap still needs an explicit backfill.
* **Volume comparisons.** [The reporter](../src/ingestion/run_report.py) sums additions per New York date, separates weekends from weekdays and uses up to 14 earlier comparable dates. A manual run before 18:30 contributes to that day's count but does not trigger a full-day comparison. A date with only early manual runs stays out of the baseline.

## Why an ID audit matters

During the December 26–28 UTC backfill, Finnhub returned additional matches for the same dates in successive reads. The five low-volume tickers went from 162 to 187 matches. The 25 recovered matches covered 21 distinct stories because companies can share a story. The published files contained all 187 matches at verification. Publication time alone cannot establish when Finnhub first exposed an ID or associated it with a ticker.

| Ticker | Initially archived | Verified after recovery |
| --- | ---: | ---: |
| AMZN | 69 | 76 |
| META | 64 | 71 |
| V | 8 | 12 |
| WMT | 14 | 19 |
| MA | 7 | 9 |

To audit a warning, pin the [run report](../data/raw/collection_runs.jsonl) and its snapshot revision. Query each UTC day separately, map BRK-B to BRK.B and exclude the following midnight. Compare each (ticker, article ID) pair with both snapshots. Check the sentiment prediction, split missing IDs from missing ticker links and separate articles published after the original cutoff. Investigate days with 250 or more rows for truncation. Preserve first-observed timestamps and historical reports when recovering data.

## Audit of the 13 zero-new warnings

The [last manual pass](https://github.com/hiIamShiba/financial-news-analysis-system/actions/runs/52336050681) finished collection at 23:25:39 on December 28. It added seven articles for Visa and Walmart, plus two links to existing articles. The other 13 feeds returned rows but added no IDs. Those are the feeds audited below.

Between 23:32 and 23:34, 39 uncached daily Finnhub reads returned 797 ticker associations covering 545 distinct articles. All 797 were already present with valid predictions in [the preceding snapshot](https://github.com/hiIamShiba/financial-news-analysis-system/commit/62eb5059da399c85e3391ac8a812867c8fa9a2b2), remained in [the final snapshot](https://github.com/hiIamShiba/financial-news-analysis-system/commit/f5017e61124b408f7dce461053a5fdf3b6a74036), and appeared in the public ticker files. No returned publication timestamp exceeded the cutoff. No daily request reached the cap or required a retry. This establishes coverage of the responses observed during the audit. Finnhub can still add stories later.

| Ticker | Dec 26 UTC | Dec 27 UTC | Dec 28 UTC | Verified matches |
| --- | ---: | ---: | ---: | ---: |
| AAPL | 20 | 15 | 22 | 57 |
| MSFT | 22 | 16 | 38 | 76 |
| NVDA | 81 | 92 | 93 | 266 |
| GOOGL | 28 | 29 | 39 | 96 |
| AMZN | 24 | 24 | 28 | 76 |
| META | 25 | 24 | 22 | 71 |
| TSLA | 18 | 12 | 19 | 49 |
| BRK-B | 13 | 9 | 1 | 23 |
| LLY | 2 | 5 | 8 | 15 |
| JPM | 10 | 8 | 11 | 29 |
| JNJ | 4 | 4 | 6 | 14 |
| MA | 3 | 4 | 2 | 9 |
| PG | 3 | 7 | 6 | 16 |

### Reporting repeated manual runs

On a weekday, the reporter records `zero_new` as informational when a manual pass repeats the same UTC window on the same New York date, an earlier verified manual pass added articles for that ticker, and the last comparable pass returned the same positive row count. Both passes need explicit query evidence, a successful or skipped classification and matching raw and processed IDs. A changed count, an empty feed or a scheduled weekday run retains its warning. Weekend severity, retry alerts and cap alerts keep their existing rules.

Equal counts alone cannot prove coverage. Use the ID audit above when a feed looks incomplete. Replaying the archived report under the new rule yields 13 informational events. The original warnings remain in the run history.
