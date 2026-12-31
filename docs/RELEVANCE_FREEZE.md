# Phase 5.3 · Ticker relevance candidate and evaluation protocol

**Decision.** Freeze `snippet_triage.v2` for a prospective test. Keep production unchanged. If a story needs more evidence, preserve the supplied association for retrieval and record the deferral. A deferred tag alone cannot support a company-specific claim. This trades some noise for fewer hidden articles. All three tested fallbacks have weaknesses on the development sample.

## Reproduce the experiment

From the repository root, run the following with Python 3.10. The first command needs only the checkout. The optional second command also needs the original Git objects at `669383ef` to verify the archived workload.

```sh
python -m evaluation.relevance_refine
python -m evaluation.relevance_refine --verify-volume
python -m unittest discover -s tests -p "test_relevance*.py" -v
```

The output directory defaults to `build/relevance-v2/`. Use `--output PATH` for another destination. Read `summary.md` for counts and fallback results, `decisions.csv` for the 800 individual decisions, and `report.json` for grouped metrics, uncertainty, evidence sources and workload. The [original benchmark](RELEVANCE_BENCHMARK.md) remains available separately.

The [candidate](../evaluation/relevance_v2.py) uses the original tag, headline and summary. It distinguishes company names and share classes from ambiguous symbols, incidental roles and indirect references. For example, it can retain a company-backed loan while excluding a former employer in a biography. A vague roundup can trigger deferral even when the headline describes gains for another company. The rules are heuristics developed with these examples in view.

The [freeze file](../evaluation/data/news_2026-12-04/phase_5_3.json) pins the sample, policy dependencies, alias catalog, guide, decisions, daily totals and acceptance plan. The runner checks the file digest and rejects changed inputs. Version any future experiment separately.

## Development results

| Policy after fallback | Relevant snippets retained | Irrelevant snippets removed | Relevant articles retained | Irrelevant articles removed |
| --- | ---: | ---: | ---: | ---: |
| Deployed | 71/78 | 91/97 | 5/19 | 1/1 |
| Phase 5.2 | 77/78 | 91/97 | 5/19 | 1/1 |
| Phase 5.3, keep deferred | 78/78 | 90/97 | 19/19 | 0/1 |
| Phase 5.3, exclude deferred | 76/78 | 93/97 | 2/19 | 1/1 |
| Phase 5.3, deployed fallback | 77/78 | 93/97 | 5/19 | 1/1 |

The revised rules deferred 29 pairs from 24 stories, including 24 of the 25 insufficient snippets. They kept two of the 19 article-relevant pairs directly and deferred the other 17. The fallback accounts for all 17 additional retentions. It also kept the promotional Nvidia reference in the five-stock article, the lone known negative. This targeted review is too small and selective to estimate production removal. Perfect observed recall on familiar data does not establish performance on fresh stories.

## Workload and evidence availability

On the original Nov 5–Dec 4 archive, 1,742 of 21,854 associations (8.0%) required review. Deduplicating by article ID gives 1,240 lookups, a median of 40 per publication day and a 95th percentile of 62. These counts include archived recovery tags. Publication days differ from collection runs and the last archive day may be incomplete.

The illustrative defaults of 60 seconds per pair and USD 0.01 per distinct lookup imply 29.0 hours and USD 12.40 in retrieval fees over 30 days. Change them with `--seconds-per-pair` and `--usd-per-story`. These are scenarios, not measured prices or latency. Labor, retries, licensing and provider availability would need separate measurement.

Of the 29 deferrals, 24 had retrospective investigations, 18 with decisive evidence, six unknown and five unreviewed across the full 29. Publication dates and later review URLs cannot prove availability by the original decision time. No secondary service was run or scored. The same fallback applies to missing, late and unavailable evidence. A future secondary experiment must log retrieval time, text version, independent prediction, cost and timeout before scoring against blinded labels.

## Frozen Phase 5.4 design

These sampling and coverage choices are experimental design assumptions. No fresh outcomes were inspected. The seven labeling policies and the proposed 95% retention and 50% removal targets carry forward.

1. Start with the first full UTC day after the freeze is published and direct-feed provenance capture is operational. Use 30 consecutive days. Store the first observed text, timestamp and directly observed company tags before peer recovery. Exclude unknown origins, missing timestamps, development IDs and duplicate development stories. Group revisions of a story together. Freeze the eligible population before sampling.
2. Sort distinct eligible article IDs by the SHA-256 digest of UTF-8 `42/` followed by the ID. Take the first 400 without replacement. Review every direct tag for each selected article. Equal article inclusion gives each direct pair the same inclusion probability. Classify single versus multi by direct tags. If 400 eligible articles are unavailable, report insufficient support.
3. Collect two independent blinded snippet judgments per pair and lock them before separate full-article review on every sampled pair. Resolve disagreements before scoring. Reviewers cannot see policy decisions, model sentiment or prior proposals. Preserve unavailable evidence as unknown.
4. Require decisive article evidence on at least 80% of pairs overall and in each company-count group. Require at least 50 relevant and 50 irrelevant pairs overall and at least ten of each in each group. Report all missing evidence by publisher, group and policy action. Unresolved predictions, insufficient coverage or material evidence-selection bias block rollout.
5. Use overall point estimates for the two thresholds. Report both denominators, errors and 95% percentile intervals using 2,000 whole-article bootstrap draws within single and multi groups, seed 42. Require both thresholds and owner error review. Preserve this evaluation if inconclusive. Do not expand the sample or tune against it after viewing scores.
