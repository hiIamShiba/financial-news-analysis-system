# Phase 5.2 · Ticker relevance development benchmark

The [Phase 5.3 follow-up](RELEVANCE_FREEZE.md) compares this baseline with the frozen second candidate. The command below still reproduces the original three-policy comparison.

**Decision: keep the candidate offline.** It recovered six useful snippet matches on the December development set. On the targeted article checks, both the deployed policy and the candidate missed 14 of 19 relevant pairs. The article checks deliberately concentrate on hard cases. Neither result estimates performance on the full feed.

## Reproduce the scorecard

From the repository root with Python 3.10, run

```sh
python -m evaluation.relevance_compare
```

The command uses the standard library and tracked files. It needs no credentials, model cache, network, Git history or local index. Use `--output PATH` to change the destination from `build/relevance/`. A rerun replaces the three generated reports.

| Output | Contents |
| --- | --- |
| `summary.md` | Policy scorecards before and after fallback, group comparisons, intervals and gaps |
| `decisions.csv` | 600 rows keyed by pair and policy, with original ticker, headline, text digest, label sources, reason, initial action and final action |
| `report.json` | Frozen revisions, rule and alias fingerprints, confusion counts, error IDs, coverage and results by ticker, company count, tag origin and review selection |

For a trace, look up an error ID in the decisions CSV, then join by `pair_id` to the [snippet sheet](../evaluation/data/news_2026-12-04/snippet_review.csv) and [article evidence](../evaluation/data/news_2026-12-04/article_review.csv). A pair is an article and one supplied target. The original tag always survives. Comparisons occur before event grouping, publication windows and display limits.

## Reference results

The [Phase 5.1 review](../evaluation/data/news_2026-12-04/PHASE_5_1_REVIEW.md) froze 200 pairs from 160 articles. The seven approved rules informed the candidate. These development labels include AI judgments and have been seen during development.

| Final policy | Relevant retained | Irrelevant removed | Precision | F1 | Deferred before fallback |
| --- | ---: | ---: | ---: | ---: | ---: |
| Accept all | 78/78 | 0/97 | 44.6% | 61.7% | 0/200 |
| Company Research | 71/78 | 91/97 | 92.2% | 91.6% | 0/200 |
| Candidate | 77/78 | 91/97 | 92.8% | 95.7% | 17/200 |

**Check the denominator.** Only 175 snippets give decisive relevance labels. The other 25 enter a separate action table. Before fallback the candidate decided 168 of the 175 and deferred ten insufficient snippets. Its 100% recall on decided snippets drops to 98.7% after fallback. Relevant snippets with unclear sentiment still count. Missing denominators appear as `null` or `n/a`.

On single-company articles, candidate retention rose from 50/54 to 53/54. On multi-company articles it rose from 21/24 to 24/24. The overall 95% bootstrap intervals for recall are 84.1–96.4% for Company Research and 95.5–100% for the candidate. Both removal intervals are 87.7–98.9%. The benchmark draws whole articles with replacement within the single and multi groups, using the same 2,000 draws for all policies and seed 42. These are descriptive intervals for this sample. They cannot correct for development tuning, fixed daily sampling quotas or label uncertainty.

## Policies and fallback

The [policy functions](../evaluation/relevance_policies.py) receive only ticker, title and summary. Neither evidence nor annotations can resolve a deferral.

1. `accept_all.v1` keeps each stored association, corresponding to Archive Replay.
2. `capped_news.v1` calls the deployed Company Research matcher on the headline and then the summary. The benchmark checks its keep decisions against a frozen digest.
3. `snippet_triage.v1` defers possible incidental mentions and roundups without clear event wording. It tries the deployed matcher and case-sensitive whole catalog aliases, including alternate Berkshire share classes. Selected executive and product references can trigger review. Remaining misses are excluded. This is a first heuristic for development, with no trained components.

For this experiment every deferral falls back to `capped_news.v1`. That simulates unavailable secondary review without introducing a new production rule. For example, the candidate recovers the acquisition in `143533631/META`. It defers `144332790/META` because of the backer wording, then loses the useful contract story on fallback. It also defers the former-employer reference in `143803869/TSLA`, which fallback incorrectly keeps.

## Article evidence and next experiment

There are 27 targeted reviews, seven unknown and 173 unreviewed pairs. Of 20 decisive article judgments, 18 exposed hidden relevance, one resolved an insufficient snippet as irrelevant and one agreed with a relevant snippet. No decisive snippet was reversed. The gap rate of 19/20 is conditional on this targeted selection. One irrelevant article is insufficient to evaluate removal.

Among 19 article-relevant pairs, the candidate kept two immediately, excluded nine and deferred eight. Fallback retained three of those eight. Even perfect review of the deferred cases alone could retain only 10 of 19 here. For Phase 5.3, examine the nine direct exclusions alongside the five losses at fallback. Measure extra review volume, availability and cost before expanding deferral. Reserve fresh, representative evidence for the [rollout criteria](ROADMAP.md#5-correct-ticker-relevance-in-company-feeds).

## Provenance and checks

The [benchmark pins](../evaluation/data/news_2026-12-04/benchmark.json) record the review revision, two sheet digests, baseline digest and recovery evidence from the [frozen source](../evaluation/data/news_2026-12-04/manifest.json). The original collector recorded peer recovery for `144050049/NVDA` via AAPL. The other 199 associations are presumed direct because no recovery marker is present. The archive cannot independently establish every direct receipt. Report the groups separately and exclude recovery from direct-only estimates.

Run the regression tests offline. The optional source audit also requires the original source commit locally.

```sh
python -m unittest discover -s tests -p test_relevance_compare.py -v
python -m evaluation.audit_news_sample --source
```

The source audit compares the archived recovery map with the pins. Its historical AI draft diagnostic is separate from the benchmark. When changing the candidate, assign a new policy version, inspect differences by pair ID and update the decision regression digest deliberately. Keep the original review sheets frozen.
