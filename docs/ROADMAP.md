# Portfolio roadmap for the bilingual financial-news dashboard

> **Historical note.** Milestones 1–4 are complete and superseded by the published Cloudflare Pages website (Streamlit and ChromaDB have been retired; see [ARCHITECTURE.md](ARCHITECTURE.md) and [QUICKSTART.md](QUICKSTART.md)). Milestones 5–6 remain the open NLP evaluation work.

For collector reliability and the proposed public System Status page, see the [production monitoring plan](MONITORING_PLAN.md) and [feature specifications](MONITORING_SPEC.md).

Build a dashboard where a reviewer can pick a company and a historical date, read the news published by then, and open the article behind each claim in the summary. Pair that demo with a reproducible English–Vietnamese sentiment evaluation. The intended audience is a hiring team for an applied AI or ML engineering role.

## Starting point

The checked-in snapshot contains 33,178 articles. The indexer stores ticker membership in `affected_tickers`, while the application filters on `ticker` and falls back to an unrestricted search. Its results have no guaranteed publication order. The project also has four research notebooks and historical benchmark scores, but the training splits and saved evaluation outputs are absent from Git. The milestones below are proposed work.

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

The [parallel work plan](PARALLEL_PLAN.md) divides milestones 1–4 into nine agent assignments with shared interfaces, file ownership, acceptance checks, and merge dependencies. The historical demo and the model evaluation can proceed independently and meet at release.

## Prerequisite for milestones 5 and 6

Implementation starts after the project owner reviews the 200 draft article–ticker labels and settles the labeling guide. The sample covers 160 articles. The draft marks 109 pairs irrelevant, 19 relevant with unclear sentiment, and 72 relevant with positive, neutral, or negative sentiment. Use the reviewed sample for development. Its examples have already informed the proposed rules. [Draft labels](../evaluation/data/news_2026-12-04/labels_ai_draft.csv) · [Labeling guide](../evaluation/data/news_2026-12-04/README.md)

Freeze the rules and acceptance thresholds before inspecting final results. Evaluate both milestones on a fresh, later sample labeled without access to filter decisions or model predictions. Keep all sampled tickers for an article together. Report single-company and multi-company results separately. For feed-wide estimates, sample in production proportions or weight each group by its share of the feed.

## 5. Correct ticker relevance in company feeds

**Specification**

Decide relevance for each Finnhub article–ticker pair using the headline and summary available at publication. A substantive company event, exposure, action, or result qualifies. A former employer in an executive biography or a broad sector move alone is insufficient. An explicit statement that an outage had no material impact on a company qualifies as relevant with neutral sentiment.

Compare the current baseline of accepting every supplied tag with a first candidate that matches whole ticker symbols, company names, and versioned aliases for products or subsidiaries. Use development errors to decide which rules to refine. Preserve the supplied tag and store the decision, reason, and method version per pair. Apply approved decisions consistently to article selection, sentiment aggregates, summaries, and citations. This milestone evaluates the tags Finnhub supplied.

**Expected result**

A before-and-after table shows relevant pairs retained and hidden, and irrelevant pairs removed and retained. Include counts, rates, uncertainty intervals, and examples of each kind of error. A reviewer can see how many useful stories the filter would hide for the reduction in unrelated stories.

**Definition of done**

- [ ] Freeze the reviewed labels, evaluation sample, alias list, and rule version. One documented offline command reproduces the baseline and candidate results.
- [ ] Evaluate the proposed rollout criteria on the fresh sample. Retain at least **95% of human-confirmed relevant pairs** and remove at least **50% of human-confirmed irrelevant pairs**. Report both denominators and the single-company and multi-company breakdowns.
- [ ] Exercise replay with a story accepted for one ticker and rejected for another. Only the accepted ticker receives the story, its sentiment contribution, and its citation. A ticker with no qualifying stories displays the empty state.
- [ ] Record the rollout decision. Enable filtering if both criteria pass and the error review supports rollout. Otherwise keep decisions in review-only mode and document the failure cases.

## 6. Select the English sentiment model for daily inference

**Specification**

Compare the pinned FinBERT and RoBERTa checkpoints on every human-confirmed relevant pair in the fresh sample, including pairs rejected by the relevance filter. Score positive, neutral, and negative labels. Report irrelevant and unclear counts separately. Target at least 30 reviewed examples per scored class. If a class falls short, add predeclared date windows and label every sampled pair before examining model scores.

Use identical headline-plus-summary text, a 512-token limit, CPU hardware, article order, and batches of 16. Predict once per distinct article and compare that prediction with each eligible ticker label. Rank models by macro-F1. Report per-class support and F1, negative recall, confusion matrices, and results for single-company and multi-company stories. Estimate a paired 95% interval for the macro-F1 difference by resampling whole articles.

Measure warm CPU inference time per distinct article over three timed runs per model. Use the median run and observed daily article volumes to estimate typical and high-volume collection times. Set the daily inference budget from observed job headroom before running the comparison.

**Expected result**

A reproducible scorecard supports a deployment decision and shows where the remaining errors arise. Highlight articles whose eligible tickers received opposite human labels, since each model emits one sentiment per article. Alongside the model-only scores, report the fraction of all human-relevant pairs with clear sentiment that the system both retained and classified correctly.

**Definition of done**

- [ ] One documented offline command produces the scores, timings, error examples, class counts, sample and checkpoint revisions, hardware, and runtime versions.
- [ ] Apply the proposed switch criteria. RoBERTa must improve macro-F1 by at least **0.02 absolute**, with the paired 95% interval entirely above zero. Negative recall may fall by at most **0.05 absolute**, and expected daily inference time must fit the agreed budget.
- [ ] Record the decision to switch to RoBERTa, retain FinBERT, or retain FinBERT pending more labels. Identify the evidence or constraint that determined the outcome.
- [ ] If switching, verify the selected checkpoint through the daily inference entry point. Document how existing predictions will be versioned or refreshed and verify that each stored prediction identifies the model that produced it.
