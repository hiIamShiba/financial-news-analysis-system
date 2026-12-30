# Milestone 5 audit — ticker relevance

**Follow-up** — See the [Phase 5.1 review](../evaluation/data/news_2026-12-04/PHASE_5_1_REVIEW.md) for the approved policies, reassessed labels and targeted evidence. Counts below describe the earlier AI draft.

**Decision at revision `3a5e55a`** — Keep the existing site behavior while the owner reviews the development labels. There is no human-validated estimate of relevance quality yet. The [roadmap](ROADMAP.md#5-correct-ticker-relevance-in-company-feeds) owns the rollout thresholds.

## What the evidence supports

The [December sample](../evaluation/data/news_2026-12-04/README.md) reproduces from the original raw shards at `669383ef`. The official and AI files have identical source fields across 200 unique pairs, 160 articles, 15 tickers and five publishers. All 200 official relevance cells were blank at audit time. The AI draft contains 91 relevant pairs, including 19 with unclear direction. Keep those 19 in the relevance denominator. The separate list of 19 disputed pairs serves a different purpose.

The following counts compare the **text matcher alone** with the original AI draft. They include all sampled associations and precede date filtering, grouping and display limits. They describe disagreements for review. They cannot establish human accuracy or production prevalence.

| Policy and sample | Relevant kept | Relevant hidden | Irrelevant removed | Irrelevant kept |
| --- | ---: | ---: | ---: | ---: |
| Accept all, 200 pairs | 91 | 0 | 0 | 109 |
| Research matcher, 120 single-company pairs | 56 | 7 | 56 | 1 |
| Research matcher, 80 multi-company pairs | 23 | 5 | 51 | 1 |
| Research matcher, all 200 pairs | 79 | 12 | 107 | 2 |

Reproduce the checks with `python -m evaluation.audit_news_sample --source` from the repository root. The [audit](../evaluation/audit_news_sample.py) reads local Git history and lists disagreements using the checked-out matcher. Later matcher changes can change the counts. It never merges proposals or writes labels.

## Findings and cleanup

| Finding | Disposition |
| --- | --- |
| **Two questions shared one label.** The LLY investigation for `143848996/LLY` identifies exposure missing from the snippet. The AMZN proposal for `143848949/AMZN` considers developments outside a ticker roundup. | Lock snippet judgments first. Preserve and extend the article investigations to verify exposure in the matching story. Keep related news separate from evidence about that article. |
| **The review queue is incomplete.** The 19 proposals cover 18 articles. Four change relevance, twelve change sentiment alone and three change neither. Only four of the 14 matcher disagreements appear in that queue. | Review all 200 pairs. Address relevance first and sentiment second. Never bulk-apply `final_*` or treat the other 181 as approved. |
| **Review files overlap.** The extended investigation contains every original field and value from the earlier full-article file. Its two full-article sentiment assessments disagree on five rows. | Preserve both as evidence and trace their findings by pair ID. Store approved snippet and article judgments separately. Recheck disputed sources before adjudication. |
| **The sampling frame mixes origins.** The [sampler](../evaluation/news_sample.py) reads `affected_tickers`. Pair `144050049/NVDA` has headline recovery evidence from the AAPL feed. Recovery itself uses the matcher, which can bias an evaluation of that matcher. | Keep the frozen development draw intact. For acceptance, capture direct feed membership before recovery. Report recovered and uncertain origins separately. A later direct match can coexist with historical recovery evidence. |
| **The end date does not pin the archive.** The current archive gives a different draw with the same seed and date. The source fingerprint excludes annotation changes. | Pin the source revision, sampler revision, window, seed and source fingerprint for each draw. Freeze a separate digest of reviewed labels sorted by pair ID, with review provenance. |
| **Sampling is uneven.** Dates are balanced, 40 of 160 articles are multi-company and only two tickers are drawn per shared article. Thirteen sampled articles have more than two tags. Yahoo accounts for 160 of 200 pairs. | Limit claims to the sample unless inclusion probabilities are accounted for. For example, a ticker on a six-tag article has a two-in-six chance conditional on article selection. Weighting by single versus multi alone misses this. |
| **Matching has both under- and over-inclusion.** Six of twelve draft-relevant misses involve META. `143533631/META` describes an acquisition but “Meta buys” misses the narrow pattern. `143803869/TSLA` passes on a former-employer reference. | Add targeted regression examples after adjudication. Avoid indiscriminately accepting executive names, ambiguous symbols or sector terms. |
| **Production policies differ.** [Company Research](../src/app/company_brief.py) filters before event limits, stores match evidence for accepted articles and only counts incidental exclusions. [Archive Replay](../frontend/vite.config.js) distributes each article to every tag. | Preserve both baselines. Keep the candidate in review-only mode. Do not change [peer-feed recovery](../src/ingestion/capped_news.py) inadvertently by editing shared patterns. |

## What to retain

- Keep immutable article IDs, source text, original tags, point-in-time revisions and the deterministic sampler. Reuse the [existing fixture tests](../tests/test_company_brief.py) for incidental mentions, shared stories, cutoffs and empty weeks.
- Keep whole-article sentiment distinct from target relevance. The [sentiment evaluator](../evaluation/news_compare.py) excludes unclear direction from its scored set and cannot measure relevance retention. Reuse source validation separately from its sentiment scoring.
- Keep historical publication bundles and their citations intact. Any candidate decision must correspond to the text available at the cutoff. A later correction must not change an earlier decision.

## Ordered handoff

1. **Owner review.** Follow the [two-pass guide](../evaluation/data/news_2026-12-04/README.md). Lock snippet relevance and sentiment for all 200 pairs. Then use the preserved investigations to adjudicate selected articles. Distinguish insufficient snippets, unknown article relevance and unreviewed rows.
2. **Development evaluation.** Compare accept-all, the pinned research matcher and a versioned candidate. Separate classifier mistakes from information gaps. Preserve reasons, evidence provenance, text revisions and deferrals. Test the fallback before rollout.
3. **Freeze before testing.** Predeclare a later sample and a representative full-article audit, minimum coverage, uncertainty method, thresholds and expansion rules. Keep related versions together and development stories out of the test set. Blind reviewers to predictions. Keep targeted investigations separate from prevalence estimates.
4. **Evaluate once.** Follow the [roadmap criteria](ROADMAP.md#5-correct-ticker-relevance-in-company-feeds) for snippet classification, evidence gaps and final policy outcomes against confirmed article judgments. Resample whole articles together, respecting the design. If tuning resumes, reserve new unseen data.
5. **Verify integration and decide.** Exercise a shared article accepted for one ticker only. Check articles, aggregate counts, sentiment, summaries, direct citation lookup, empty state and earlier cutoffs in both views where applicable. Confirm ingestion tags remain unchanged and old published links resolve. Record approval or retain the existing policies with documented failure cases.
