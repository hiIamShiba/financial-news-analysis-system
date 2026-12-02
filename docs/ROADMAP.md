# Portfolio roadmap for the bilingual financial-news dashboard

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

The four milestones describe outcomes. The [parallel work plan](PARALLEL_PLAN.md) divides them into nine agent assignments with shared interfaces, file ownership, acceptance checks, and merge dependencies. Use that plan to dispatch work. The historical demo and the model evaluation can proceed independently and meet at release.
