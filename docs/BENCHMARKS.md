# Bilingual sentiment benchmark

## Measured results

Each row covers 479 test sentences in one language from the aligned `raw/ttphong` Financial Sentiment block. Two full CPU runs produced identical confusion matrices. The figures below use the second run. Times are amortized milliseconds per example within a batch of 16.

| Model | Language | Evidence | Macro-F1 | Accuracy | P95 ms |
| --- | --- | --- | ---: | ---: | ---: |
| TF-IDF + logistic regression | English | Held-out | 0.7230 | 0.7808 | 0.037 |
| TF-IDF + logistic regression | Translated Vietnamese | Held-out | 0.7758 | 0.8205 | 0.047 |
| FinBERT | English | Diagnostic | 0.9099 | 0.9457 | 53.998 |
| RoBERTa | English | Diagnostic | 0.9157 | 0.9374 | 47.711 |
| PhoBERT | Translated Vietnamese | Diagnostic | 0.9453 | 0.9582 | 55.837 |

Both held-out TF-IDF baselines confirm strong learnable sentiment signal in the aligned `raw/ttphong` pairs (0.7230 English and 0.7758 Translated Vietnamese macro-F1), showing that translation preserved sentiment polarity on this corpus. The three transformer checkpoints score 0.91–0.95 macro-F1 on this replacement test split, but because the original notebook train/test splits are unavailable in Git and `raw/ttphong` was part of the merged training corpus, those transformer scores are **diagnostic only** and likely inflated by training-set overlap. Representative disagreements highlight genuine financial-NLP ambiguities: on `ttphong-00714` (`$TRIP maintains Neutral rating at JP Morgan- PT cut $61 from $66`), the gold label is `neutral`, while FinBERT, RoBERTa, PhoBERT, and Vietnamese TF-IDF all predicted `negative` due to the price-target cut; on `ttphong-01619` (`$PLUG Closed short position. Small gain. Not interested in options expiring worthless`), RoBERTa and PhoBERT misread short-selling jargon as `negative`. [Full results](../evaluation/reporting/results.json)

FinBERT remains the deployed English classifier for the 33,178-article English news corpus. RoBERTa scored slightly higher on diagnostic macro-F1, while FinBERT had higher diagnostic accuracy; unknown checkpoint overlap prevents a generalization-based choice between them. The Vietnamese PhoBERT track is not used on the English news dashboard—it was designed specifically to test whether LLM-translated data can train a Vietnamese financial sentiment model. Evaluating PhoBERT on native Vietnamese reporting still requires a separately labeled native Vietnamese test set.

## Reproduce

Run from the repository root with Python 3.10 or newer. Install the benchmark runtime in your Python environment.

```sh
python -m pip install scikit-learn==1.7.2 torch==2.8.0 transformers==4.46.3 pyvi==0.1.1 sentencepiece==0.2.1
```

One command prepares the split, fits TF-IDF/logistic regression for each language, runs FinBERT and RoBERTa on English and PhoBERT on Vietnamese, and writes the reports.

```sh
python -m evaluation.run --example evaluation/examples/parallel.json
```

The first run fetches public data and pinned transformer checkpoints. It uses CPU inference and a batch size of 16 by default. Run with `--device cuda` in a CUDA-enabled PyTorch environment, or use `--models tfidf` for the two baselines. For an offline invocation, supply the two verified source files with `--source-dir PATH` and use `--local-files-only` for cached checkpoints or `--checkpoint MODEL=PATH` for local checkpoint directories. The local input filenames are `en_dataset.json` and `vi_dataset.json`. Reported latencies depend on hardware, batch size, and runtime.

The default output directory is `build/benchmark`.

| File | Contents |
| --- | --- |
| `report.md` | Separate held-out and diagnostic scores, test counts, timings, per-class scores, and representative errors |
| `report.json` | Full-precision metrics, confusion matrices, model provenance, and the dataset manifest |
| `data/splits.jsonl` | Reconstructed rows with pair IDs and train, validation, or test assignments |
| `data/split_manifest.json` | Source revision, input hashes, language origins, seed, and split counts |
| `predictions/*.jsonl`, `predictions/metadata.json` | Per-example predictions and timings alongside model revisions, inference hardware, and training overlap status |

The published run used Python 3.10.11 on Windows, an Intel Core i5-14600KF, and CPU inference. We set `OMP_NUM_THREADS=6`, `MKL_NUM_THREADS=6`, `OPENBLAS_NUM_THREADS=1`, and `TOKENIZERS_PARALLELISM=false`. To reproduce it from populated caches, use `python -m evaluation.run --source-dir evaluation/data/.source-cache --local-files-only --device cpu --batch-size 16 --example evaluation/examples/parallel.json`. The dashboard example uses the first parallel test pair by ID so its selection is independent of either model's prediction. [Saved example](../evaluation/examples/parallel.json)

## Dataset and split

The replacement split uses the 5,842-row Financial Sentiment block (Financial PhraseBank and FiQA headlines) recovered by exact positional alignment from `raw/ttphong` in the [financial-phrase-sentiment dataset](https://huggingface.co/datasets/finance-sentiment/financial-phrase-sentiment/tree/7e1c64281eb867f817116a7db7b9363bce9e9425/raw/ttphong). The original notebook split files are unavailable in this repository. We explicitly excluded `raw/ndanh` after an audit showed near-random label noise across strong sentiment words (causing even a held-out TF-IDF baseline to score ~0.32–0.34 macro-F1), and excluded the separate 11,931-row Twitter block in `raw/ttphong` because 90 translated rows were dropped during batch translation. The Vietnamese set contains LLM translations of the English source sentences and evaluates translation-augmented training; native Vietnamese reporting requires its own evaluation.

With seed 42, the replacement has 3,842 training pairs, 479 validation pairs, and 479 test pairs. Each language’s test set contains 34 negative, 260 neutral, and 185 positive examples. Preparation groups normalized duplicates found in either language and partitions by pair. It removes 1,028 conflicting pairs and 14 same-label duplicates from 5,842 source pairs. The split manifest records the exact source hashes and split method.

## Metrics and eligibility

For each model and language, the report joins predictions and gold labels on pair ID and language. It requires exactly one prediction per test example. It rejects duplicate and missing predictions, predictions for rows outside the test split, unrecognized labels, and invalid timings.

Macro-F1 gives equal weight to the F1 of each of the three classes. Per-class precision and recall use predicted and gold class counts respectively. A zero denominator yields zero. The confusion matrix uses gold labels for rows and predictions for columns. Each error table shows one example with the first pair ID for each observed gold-to-predicted label direction.

Timing begins after one warm-up batch and includes preprocessing, inference, and label decoding. Each prediction inherits the measured wall-clock time for its batch divided by the number of predictions in that batch. The report gives the mean, median, and nearest-rank 95th percentile of these per-row values. Loading, fitting, and writing outputs are outside the timing window. Batch averages characterize throughput at the measured batch size. For single-example timing, use `--batch-size 1`.

TF-IDF is trained on the designated training split and qualifies for held-out claims. The published FinBERT, RoBERTa, and PhoBERT checkpoints have unresolved training and model-selection overlap with the replacement test split. The English checkpoint matches the app's FinBERT repository. The model manager also has a Vietnamese loader under a different repository ID from the evaluated PhoBERT checkpoint. [Model manager](../src/app/model_manager.py)
