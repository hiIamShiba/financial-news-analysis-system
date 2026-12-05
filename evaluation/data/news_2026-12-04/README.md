# Label the daily news sample

Open [labels.csv](labels.csv) as UTF-8. When using a spreadsheet, import the source columns as text so dates and IDs keep their original formatting. Sorting whole rows is fine. Save as UTF-8 CSV. Edit only `relevance` and `sentiment`.

Judge the named ticker using only the headline and summary shown. A ticker tag alone is insufficient evidence of relevance. Apply the following rules independently on each row, including when the same article appears twice.

| What the text says about the target company | relevance | sentiment |
| --- | --- | --- |
| No substantive connection to the company | irrelevant | leave blank |
| Favorable development, such as winning a contract | relevant | positive |
| Unfavorable development, such as losing a contract | relevant | negative |
| Factual update with no directional implication, such as announcing a meeting date | relevant | neutral |
| Implications conflict or the available text is insufficient to judge direction | relevant | unclear |

For example, if a customer transfers an existing order from company A to company B, label A negative and B positive when both implications are supported by the text. Judge the evidence available at publication without using subsequent stock moves.

## Sample design

The raw Finnhub snapshot at Git revision `669383ef821b501167314bb6889922b5f1fdaa6d` supplies the 30 calendar days from November 5 through December 4, 2026, inclusive. The sampler uses stored publication dates, sorts article IDs, shuffles within dates using seed 42, and cycles through publication days separately for single-company and multi-company stories. It draws 120 single-company stories and 40 multi-company stories. For each multi-company story it randomly chooses two distinct tagged tickers. The shuffled 200 rows cover 160 articles, 15 tickers and five publishers. Publisher and ticker frequencies follow the draw. The overall score describes this date-balanced sample with its fixed multi-company share.

The manifest fingerprints the original source columns independently of annotations and row order. Future collection runs do not change the frozen CSV. To recreate the blank sample at the source revision using the current sampler and that revision's raw data, run from the repository root into a fresh directory:

```sh
python -m evaluation.news_sample --through 2026-12-04 --output build/news-sample-copy
```

## Compare the models

Use the benchmark environment described in [BENCHMARKS.md](../../../docs/BENCHMARKS.md) with the pinned English checkpoints cached locally. To populate a new machine's cache while connected, install the documented torch and transformers versions, then run:

```sh
python -c "from evaluation.models.runners import CHECKPOINTS, _load_transformer; [_load_transformer(n, 'cpu', False, None) for n in ('finbert', 'roberta')]"
```

After labeling all 200 rows, run from the repository root:

```sh
python -m evaluation.news_compare
```

The command checks the frozen sample and annotations, runs both pinned models from the local cache and writes `build/news-comparison/report.json`. Use `--labels PATH` for a labeled copy. To verify model availability before labeling, add `--predict-only`. This writes a separate predictions file. Keep model outputs closed while labeling.

Both models receive identical headline-plus-summary strings with a 512-token limit. Each processes the 160 distinct articles in the same length-sorted batches of 16 on CPU. Timings measure elapsed inference after warm-up, including tokenization and decoding. They exclude loading, disk I/O and warm-up. The report records runtime versions, device details and checkpoint revisions.

Macro-F1 averages the three sentiment classes using the benchmark's zero-denominator rule. Negative recall is undefined when there are no negative examples. Read the class counts alongside the overall, single-company and multi-company scores. Coverage gives the share of all pairs marked irrelevant or unclear. Each eligible pair receives its article's prediction, allowing differently labeled tickers in a shared article to expose a limitation of article-level scoring. Inspect the example errors and relative CPU cost before choosing a deployed model.
