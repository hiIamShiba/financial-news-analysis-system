# December 4 development sample

Use this sample to refine definitions. Reserve a later blind sample for the [Milestone 5 evaluation](../../../docs/ROADMAP.md#5-correct-ticker-relevance-in-company-feeds). Each row describes one article and one target company. Judge the same story separately for each ticker.

## Review files

| File | Role |
| --- | --- |
| [Snippet review](snippet_review.csv) | Frozen development judgments. See the [review record](PHASE_5_1_REVIEW.md) and [owner decisions](phase_5_1_flags.csv). |
| [Article review](article_review.csv) | Second pass for selected pairs. Record the article finding and its evidence independently. |
| [Frozen source](labels.csv) and [manifest](manifest.json) | Original sample and source fingerprint. Leave unchanged. |
| [AI draft](labels_ai_draft.csv) and [19 disputed pairs](labels_to_decide.csv) | Historical proposals. Even the `final_*` columns require owner review. |
| [Original full-article investigation](labels_to_decide_full_article.csv) and [extended investigation](labels_to_decide_full_article_codex.csv) | Preserve both evidence records. Use them in the second pass to locate sources, compare interpretations and resolve gaps. |

Import CSV as UTF-8, keeping identifiers and source text as text. Join on `pair_id`, never line number. Keep each pair exactly once per sheet. Leave identifiers and snippet text unchanged. Record the reviewer, ISO date (`YYYY-MM-DD`) and a short explanation in `review_notes`. Blank relevance means unreviewed in either sheet.

## Pass 1 · What can the snippet establish?

Open only the snippet sheet. Use the headline and summary available at publication. Avoid article text, previous proposals, filter decisions, model outputs and subsequent market moves. Recognize established company aliases using the frozen guide. A ticker tag alone gives no evidence of a substantive connection.

| `snippet_relevance` | Decision rule | Example |
| --- | --- | --- |
| `relevant` | The text establishes a company action, event, result or exposure. | The company guaranteed a loan or explicitly reported no material impact from an outage. |
| `irrelevant` | The text makes the company's role clearly incidental or establishes an unrelated subject. | The only connection is a new director's former employer. |
| `insufficient` | The available text cannot settle the connection. State what is missing. | A truncated roundup lists tickers without developments, or a pricing story leaves affected drugmakers unnamed. |

A sector move or comparison alone does not establish relevance. Distinguish an explicit passing comparison from an incomplete account of possible exposure. If the evidence cannot distinguish these, select `insufficient`.

Fill `snippet_sentiment` only for `relevant` pairs. Use `positive` for favorable developments, `negative` for adverse ones, `neutral` for facts with no directional implication (including explicit no-impact statements), and `unclear` for conflicting or uncertain implications. A company can be clearly involved even when direction is unclear. Leave sentiment blank for both other relevance labels.

Lock the completed snippet sheet and guide revision before opening the investigations. Record any prior exposure to the cases. Use fresh blinded reviewers for acceptance. Preserve the first pass even if later evidence changes the conclusion.

## Approved policies · revision 1

Apply these seven rules independently for each target in both passes. Only the evidence available to that pass can support its judgment.

1. **Calendars and watchlists.** A scheduled earnings announcement is relevant and neutral. A bare watchlist or roundup without a specific development is insufficient. An explicit trade or rating is evidence.
2. **Share classes.** Include issuer-wide developments across classes, including changes in underlying valuation. Keep prices, targets, volume and voting rights tied to their class. A class-specific event needs a demonstrated connection to another class to qualify there.
3. **Executives.** Require a business implication. Leadership changes qualify. Personal events and general market advice alone do not. Flag ambiguous warnings or remarks that could describe an executive's company role as insufficient. A broad rally alone gives no direction to a leadership change.
4. **Indirect connections.** Exclude incidental benchmarks, former employers, marketplace hosts, platform use and investor descriptors. Where the text suggests a specific exposure but leaves the connection unresolved, use insufficient. A substantial identified commercial commitment can establish relevance without establishing revenue.
5. **Research and commentary.** Include substantive company profiles, stock analysis and explicit assessments of performance. Exclude generic participant lists and a research provider merely commenting on other subjects. An industry forecast alone cannot establish company growth.
6. **Investor actions and returns.** Include explicit trades, attributable rally or decline leadership, and company-specific historical returns. Preserve the historical horizon in the rationale. Score the direction conveyed, without assuming future returns. Use unclear for conflicting positions or missing transaction details that could reverse the interpretation.
7. **Strategic developments.** A factual acquisition, project or planned workload is neutral without a stated directional implication. A quantified workload using Nvidia GPUs establishes commercial use, not incremental Nvidia sales. Require evidence of benefit or harm for positive or negative sentiment. Use unclear when competing signals or a consequential missing qualification prevent judging direction. An unknown future payoff alone does not make a factual announcement unclear.

## Pass 2 · What does the article establish?

For development, prioritize insufficient snippets, disputed cases and potential misses. For acceptance, also draw a representative audit across all snippet classes independently of filter predictions. Set `review_reason` to `representative`, `targeted` or `both` before inspecting the article. Keep the original sampling designation if a case also becomes interesting later.

1. Match the original story by publisher, headline, date and version. Use the preserved investigations to find the original or a verified equivalent syndication. Recheck the evidence before approving a proposal. Related reporting or a later correction cannot establish what this article said at publication.
2. Record `evidence_source` as `original`, `syndication`, `partial`, `related_only` or `unavailable`. Record the source URL when available and the evidence publication date in `evidence_available_on` when known. Keep the review date separate. Explain version checks, access limitations and the supporting passage in your own words.
3. Set `article_relevance` to `relevant` for a substantive connection or `irrelevant` when sufficient coverage establishes only incidental or absent involvement. A verified passage can demonstrate relevance. A missing mention in a partial extract cannot establish irrelevance. Use `unknown` for unavailable, unrelated-only, conflicting or inadequate evidence. Never copy a snippet label into an unverified article row.
4. Document disagreements and the owner's resolution with evidence. Preserve both historical investigations, including their differing sentiment assessments. Never revise snippet sentiment based on full-text findings.

## Compare the two judgments

Derive `evidence_gap` after joining the locked sheets. Do not manually enter a third verdict.

| Snippet | Article | Gap | Interpretation |
| --- | --- | --- | --- |
| Relevant or irrelevant | Same decisive label | `no` | Agreement |
| Relevant or irrelevant | Opposite decisive label | `yes` | Reversal. Review whether missing context or a labeling error explains it. |
| Insufficient | Relevant or irrelevant | `yes` | Fuller evidence resolves uncertainty. |
| Any | Unknown or unreviewed | `unknown` | Keep unsuccessful reviews separate from unselected cases. |

For example, the snippet for `143848996/LLY` discusses drugmakers without naming Lilly. A first-pass judgment of `insufficient` can coexist with `relevant` if the matching article confirms Lilly's exposure. This illustrates the rule and leaves the actual review open.

For the gap rate, divide confirmed gaps by pairs with a completed snippet judgment and a decisive article finding. Report reversals and resolved uncertainty separately, along with review attempts, unknowns and unreviewed counts. Count hidden relevance when a relevant article had an insufficient or irrelevant snippet. Report actual filter misses separately using the final keep/exclude action. Use representative cases (including `both` once) and design weights for population estimates. The 19 targeted cases alone cannot estimate prevalence.

Before sign-off, verify each sheet against the source pair IDs and tickers, check snippet text and allowed values, and freeze separate digests of the sorted reviews with guide version, reviewer and date. The source fingerprint does not protect review fields.

## Sample design

The raw Finnhub snapshot at Git revision `669383ef821b501167314bb6889922b5f1fdaa6d` supplies the 30 calendar days from November 5 through December 4, 2026, inclusive. The sampler uses stored publication dates, sorts article IDs, shuffles within dates using seed 42, and cycles through publication days separately for single-company and multi-company stories. It draws 120 single-company stories and 40 multi-company stories. For each multi-company story it randomly chooses two distinct tagged tickers. The shuffled 200 rows cover 160 articles, 15 tickers and five publishers. Publisher and ticker frequencies follow the draw. The overall score describes this date-balanced sample with its fixed multi-company share.

One pair has headline recovery evidence. The sampler draws from all stored associations. For an exact, read-only reproduction check from the repository root with the source commit available locally, run

```sh
python -m evaluation.audit_news_sample --source
```

Omit `--source` in a shallow checkout to check the tracked files and draft disagreements only. Running `evaluation.news_sample` against a newer archive with the same end date can produce a different sample.

## Legacy sentiment comparison

The following instructions apply only to a separate, complete binary-label copy of the original schema. The current `news_compare` command cannot ingest the two review sheets or represent `insufficient`. Do not recode insufficient evidence as irrelevant to run it. The revised Milestone 6 evaluation needs an explicit adapter and separate coverage reporting.

Use the benchmark environment described in [BENCHMARKS.md](../../../docs/BENCHMARKS.md) with the pinned English checkpoints cached locally. To populate a new machine's cache while connected, install the documented torch and transformers versions, then run:

```sh
python -c "from evaluation.models.runners import CHECKPOINTS, _load_transformer; [_load_transformer(n, 'cpu', False, None) for n in ('finbert', 'roberta')]"
```

For an existing binary-label copy, run from the repository root with its path supplied explicitly.

```sh
python -m evaluation.news_compare --labels PATH
```

The command checks the frozen sample and annotations, runs both pinned models from the local cache and writes `build/news-comparison/report.json`. Use `--labels PATH` for a labeled copy. To verify model availability before labeling, add `--predict-only`. This writes a separate predictions file. Keep model outputs closed while labeling.

Both models receive identical headline-plus-summary strings with a 512-token limit. Each processes the 160 distinct articles in the same length-sorted batches of 16 on CPU. Timings measure elapsed inference after warm-up, including tokenization and decoding. They exclude loading, disk I/O and warm-up. The report records runtime versions, device details and checkpoint revisions.

Macro-F1 averages the three sentiment classes using the benchmark's zero-denominator rule. Negative recall is undefined when there are no negative examples. Read the class counts alongside the overall, single-company and multi-company scores. Coverage gives the share of all pairs marked irrelevant or unclear. Each eligible pair receives its article's prediction, allowing differently labeled tickers in a shared article to expose a limitation of article-level scoring. Inspect the example errors and relative CPU cost before choosing a deployed model.
