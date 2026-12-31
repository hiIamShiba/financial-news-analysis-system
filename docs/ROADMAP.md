# Portfolio roadmap for the bilingual financial-news dashboard

> **Historical note.** Milestones 1–4 are complete and superseded by the published Cloudflare Pages website (Streamlit and ChromaDB have been retired; see [ARCHITECTURE.md](ARCHITECTURE.md) and [QUICKSTART.md](QUICKSTART.md)). Milestones 5–6 remain the open NLP evaluation work.

For collector reliability and the public System Status page, see the [production monitoring plan](MONITORING_PLAN.md) and [feature specifications](MONITORING_SPEC.md).

Build a dashboard where a reviewer can pick a company and a historical date, read the news published by then, and open the article behind each claim in the summary. Pair that demo with a reproducible English–Vietnamese sentiment evaluation. The intended audience is a hiring team for an applied AI or ML engineering role.

## Starting point

When milestones 1–4 began, the checked-in snapshot contained 33,178 articles, the indexer stored ticker membership in `affected_tickers` while the retired application filtered on `ticker`, and training splits were absent from Git. Milestones 1–4 are now complete and superseded by the Svelte website documented in [ARCHITECTURE.md](ARCHITECTURE.md).

## 1. Make historical retrieval trustworthy

Implement `get_news(ticker, as_of, limit)` and use it in the dashboard. Align the reader and writer on one index path, collection, and exact ticker-membership representation. Document how the date cutoff treats the snapshot’s timestamps, which lack timezone offsets. Order matching articles by publication time with a stable tie-breaker. Reuse the source article ID on index writes so a refresh can be retried safely. See the [ingestion guide](../src/ingestion/AGENTS.md) and [application guide](../src/app/AGENTS.md).

**Acceptance check.** Compare returned article IDs against a direct filter and sort of the processed JSON. Cover AAPL, a story tagged to two companies, a story beyond the cutoff, and BRK-B, which has zero tagged stories in this snapshot. Import the same fixture twice and verify that IDs and counts stay stable.

## 2. Reproduce the bilingual sentiment evaluation

Recover the original splits or publish a versioned replacement with its construction method. Keep an English sentence and its Vietnamese translation in the same partition. Compare TF-IDF/logistic regression with FinBERT and RoBERTa on English, and with PhoBERT on Vietnamese. Record the dataset revision, seed, label mapping, and inference hardware. The [notebook guide](../notebooks/AGENTS.md) identifies the expected inputs.

**Acceptance check.** One documented command produces macro-F1, per-class results, and inference timings. Include representative classification errors and explain the deployed model choice. The historical README scores put RoBERTa ahead of FinBERT on English macro-F1. Label Vietnamese results by the origin of the text so readers can distinguish translated examples from native reporting.

## 3. Ship a historical replay that works without API keys

Give reviewers a saved company-and-date example with dated article cards, publisher links, sentiment labels, and a short summary citing article IDs. Make the selected date visible. Every displayed quote or chart point used as evidence must respect that date. A second example should show the English and Vietnamese models scoring parallel text.

**Acceptance check.** Open the demo without credentials, move the cutoff across a known article’s publication date, and verify that both the article selection and its summary citations follow the cutoff. A reviewer can open the source for each claim. An empty selection displays the coverage gap without generating a verdict.

## 4. Package the project for a reviewer

Document a clean-checkout launch, automate the offline retrieval checks in CI, and put a hosted example or short demo recording near the top of the README. Publish the retrieval checks, model evaluation, and measured latency with their dataset version, sample size, and execution environment.

**Acceptance check.** A reviewer can launch the saved example from a fresh clone and follow the README to reproduce the headline measurements. Use those verified numbers in the CV bullet. Trading probabilities would need a separate evaluation against market outcomes before becoming a portfolio claim.

## Assigning the work

The historical parallel work plan (now retired) divided milestones 1–4 across separate retrieval, dashboard, and evaluation workstreams. The current architecture is documented in [ARCHITECTURE.md](ARCHITECTURE.md).

## Prerequisite for milestones 5 and 6

Use the [December development sample](../evaluation/data/news_2026-12-04/README.md) to settle the guide. Review all 200 article–ticker pairs from 160 articles using the headline and summary. Lock these judgments before consulting the preserved investigations or seeking additional evidence for selected articles. The AI draft and 19 disputed rows are proposals. Neither supplies human reference labels.

Freeze the rules and acceptance thresholds before inspecting final results. Evaluate both milestones on a fresh, later sample labeled without access to filter decisions or model predictions. Keep all sampled tickers for an article together. Report single-company and multi-company results separately. For feed-wide estimates, sample pairs in production proportions or account for selection probabilities at every sampling stage, including date and within-article ticker selection.

## 5. Correct ticker relevance in company feeds

**Status** — Seven policies approved. All 200 development snippets were reassessed and frozen. The [targeted investigation](../evaluation/data/news_2026-12-04/PHASE_5_1_REVIEW.md) yielded 20 determinate and seven unknown article judgments. Independent evaluation and human sign-off on the remaining draft labels are outstanding. See the [audit](MILESTONE_5_AUDIT.md) and [labeling guide](../evaluation/data/news_2026-12-04/README.md).

### 5.1 Review two kinds of evidence

For each supplied ticker, ask what the headline and summary establish and whether the underlying article actually reports a substantive company event, exposure, action or result. Store separate judgments keyed by `pair_id`. An inconclusive snippet can lead to a confirmed relevant article. Preserve that difference after review.

Investigate uncertain cases and known disputes for development. For acceptance, preselect a representative article audit across **all** snippet outcomes, including apparent negatives. Track targeted follow-ups separately. Measure unavailable evidence and selection bias before generalizing.

### 5.2 Compare policies on development data

**Implemented offline.** Run `python -m evaluation.relevance_compare` from the repository root. The [development scorecard](RELEVANCE_BENCHMARK.md) documents the inputs, candidate, fallback, limitations and regression checks. Both text matchers retained only 5 of 19 relevant pairs in the targeted article audit. The candidate remains evaluation-only.

Compare accepting every tag, the deployed Company Research matcher (`capped_news.v1`) and a versioned candidate on identical pairs. Separate direct Finnhub tags from recovered or uncertain associations. Record keep, exclude or defer, with reason, rule version, original tag and text revision. Keep full-article evidence out of the snippet classifier.

### 5.3 Refine and freeze the candidate

**Frozen for evaluation.** Run `python -m evaluation.relevance_refine`. The [Phase 5.3 scorecard and prospective protocol](RELEVANCE_FREEZE.md) cover the candidate, fallback comparison, review costs and independent sample design. Secondary review is disabled. The candidate has no approval for production.

Use reviewed errors to refine symbol, name and alias matching. Assess secondary review for deferred pairs based on volume, evidence availability and cost. Predeclare the fallback for missing or late evidence. Benchmark any secondary stage separately using only information available by the decision time. Never use human reference labels as predictions. Freeze the policy, guide, sampling design and thresholds before examining final results.

### 5.4 Evaluate on a fresh blind sample

The [prospective workflow](PROSPECTIVE_REVIEW.md) checks the first successful direct capture and the 30-day window before preparing independent review sheets. Run `python -m evaluation.prospective_review status` on the latest collector snapshot. The development scores cannot authorize rollout.

| Question | Report |
| --- | --- |
| How well does the matcher use snippets? | Compare with decisive snippet labels. Report precision, recall and F1 for relevant pairs, deferrals by class and handling of `insufficient` separately. Show coverage for metrics restricted to decided predictions. |
| How often does fuller evidence matter? | Cross-tabulate both judgments. Separate reversals from resolved uncertainty and quantify hidden relevant stories. Report review coverage and unknown counts. Use the representative audit for prevalence estimates. |
| Does the final policy protect useful news? | Compare final keep/exclude outcomes with human-confirmed article relevance. Count relevant kept and hidden, irrelevant removed and retained. Include resolved deferrals and report fallback usage. Unresolved policy outcomes block approval. |

**Proposed rollout criteria** — On the representative article audit, retain at least **95% of human-confirmed relevant pairs** and remove at least **50% of human-confirmed irrelevant pairs**. Include pairs with insufficient snippets. Exclude unknown and unreviewed article labels from both denominators and disclose their counts. Predeclare minimum coverage and sample sizes. Inadequate or systematically biased coverage makes the result inconclusive. Snippet scores alone cannot approve rollout.

### 5.5 Definition of done

- [ ] Freeze both reviewed label sets, source revisions, sampling and review selection rules, alias list, policy and fallback. One offline command reproduces both baselines, candidate results and evidence-gap analysis.
- [ ] Report both denominators, error examples and 95% intervals accounting for article clustering and sample design. Break down single- and multi-company stories, direct and recovered tags, and targeted versus representative reviews.
- [ ] Verify a story kept for one ticker and excluded for another, a deferred case with unavailable evidence and an empty feed. Check article selection, sentiment contributions, summaries and citations at the original cutoff in both views where applicable.
- [ ] Record the release decision. Require both article-based criteria and satisfactory error review. Otherwise preserve current behavior and document unresolved risks.

## 6. Select the English sentiment model for daily inference

**Specification**

Compare the pinned FinBERT and RoBERTa checkpoints on the fresh sample, including pairs rejected by the filter. For headline-plus-summary scoring, require human-confirmed snippet relevance and clear snippet sentiment (positive, neutral or negative). Report irrelevant, insufficient and unclear cases separately. Highlight article-confirmed relevant pairs that lack sufficient snippet evidence as a coverage gap. Keep full-text-only sentiment out of the targets. Target at least 30 reviewed examples per scored class. If a class falls short, add predeclared date windows and label every sampled pair before examining model scores.

Use identical headline-plus-summary text, a 512-token limit, CPU hardware, article order, and batches of 16. Predict once per distinct article and compare that prediction with each eligible ticker label. Rank models by macro-F1. Report per-class support and F1, negative recall, confusion matrices, and results for single-company and multi-company stories. Estimate a paired 95% interval for the macro-F1 difference by resampling whole articles.

Measure warm CPU inference time per distinct article over three timed runs per model. Use the median run and observed daily article volumes to estimate typical and high-volume collection times. Set the daily inference budget from observed job headroom before running the comparison.

**Expected result**

A reproducible scorecard supports a deployment decision and shows where the remaining errors arise. Highlight articles whose eligible tickers received opposite human labels, since each model emits one sentiment per article. Alongside the model-only scores, report the fraction of all human-relevant pairs with clear sentiment that the system both retained and classified correctly.

**Definition of done**

- [ ] One documented offline command produces the scores, timings, error examples, class counts, sample and checkpoint revisions, hardware, and runtime versions.
- [ ] Apply the proposed switch criteria. RoBERTa must improve macro-F1 by at least **0.02 absolute**, with the paired 95% interval entirely above zero. Negative recall may fall by at most **0.05 absolute**, and expected daily inference time must fit the agreed budget.
- [ ] Record the decision to switch to RoBERTa, retain FinBERT, or retain FinBERT pending more labels. Identify the evidence or constraint that determined the outcome.
- [ ] If switching, verify the selected checkpoint through the daily inference entry point. Document how existing predictions will be versioned or refreshed and verify that each stored prediction identifies the model that produced it.
