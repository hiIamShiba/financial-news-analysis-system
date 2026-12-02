# Bilingual sentiment benchmark

## Measured results

Each row covers 982 test sentences in one language. Two full CPU runs produced identical confusion matrices. The figures below use the second run. Times are amortized milliseconds per example within a batch of 16.

| Model | Language | Evidence | Macro-F1 | Accuracy | P95 ms |
| --- | --- | --- | ---: | ---: | ---: |
| TF-IDF + logistic regression | English | Held-out | 0.3165 | 0.3167 | 0.029 |
| TF-IDF + logistic regression | Translated Vietnamese | Held-out | 0.3432 | 0.3432 | 0.040 |
| FinBERT | English | Diagnostic | 0.3741 | 0.4196 | 39.354 |
| RoBERTa | English | Diagnostic | 0.3837 | 0.4134 | 41.132 |
| PhoBERT | Translated Vietnamese | Diagnostic | 0.5093 | 0.5173 | 12.334 |

The test set has nearly equal class counts, and both held-out baselines scored close to one-third macro-F1. English FinBERT assigned positive sentiment to 227 of 329 negative examples and to 201 of 326 neutral examples. On pair `ndanh-00477`, the published negative label accompanies a headline that only names Microsoft earnings and the publisher. Both baselines predicted neutral. The brief text makes the intended polarity difficult to infer. The report includes the corresponding sentence pairs and confusion matrices for inspecting such disagreements. [Full results](../evaluation/reporting/results.json)

FinBERT remains the live English classifier. RoBERTa scored slightly higher on diagnostic macro-F1, while FinBERT had higher diagnostic accuracy. Unknown checkpoint overlap prevents a generalization-based choice between them. PhoBERT's score measures translated text; a decision about using it on native Vietnamese reporting needs a separately labeled native sample.

## Reproduce

Run from the repository root with Python 3.10 or newer. Install the benchmark runtime in your Python environment.

```sh
python -m pip install scikit-learn==1.7.2 torch==2.8.0 transformers==4.46.3 pyvi==0.1.1 sentencepiece==0.2.1
```

One command prepares the split, fits TF-IDF/logistic regression for each language, runs FinBERT and RoBERTa on English and PhoBERT on Vietnamese, and writes the reports.

```sh
python -m evaluation.run --example evaluation/examples/parallel.json
```

The first run fetches public data and pinned transformer checkpoints. It uses CPU inference and a batch size of 16 by default. Run with `--device cuda` in a CUDA-enabled PyTorch environment, or use `--models tfidf` for the two baselines. For an offline invocation, supply the two verified source files with `--source-dir PATH` and use `--local-files-only` for cached checkpoints or `--checkpoint MODEL=PATH` for local checkpoint directories. The local input filenames are `eng_dataset.json` and `vie_dataset.json`. Reported latencies depend on hardware, batch size, and runtime.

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

The replacement split uses the paired English and Vietnamese files published together in the [financial-phrase-sentiment dataset](https://huggingface.co/datasets/finance-sentiment/financial-phrase-sentiment/tree/7e1c64281eb867f817116a7db7b9363bce9e9425/raw/ndanh). The original notebook split files are unavailable in this repository. English is the published source text and its original collection method is undocumented. The Vietnamese set contains translations of those English sentences. It provides evidence about performance on translated financial text. Native Vietnamese reporting requires its own evaluation.

With seed 42, the replacement has 7,874 training pairs, 982 validation pairs, and 982 test pairs. Each language’s test set contains 329 negative, 326 neutral, and 327 positive examples. Preparation groups normalized duplicates found in either language and partitions by pair. It removes 179 conflicting pairs and 21 same-label duplicates from 10,038 source pairs. The split manifest records the exact source hashes and split method.

## Metrics and eligibility

For each model and language, the report joins predictions and gold labels on pair ID and language. It requires exactly one prediction per test example. It rejects duplicate and missing predictions, predictions for rows outside the test split, unrecognized labels, and invalid timings.

Macro-F1 gives equal weight to the F1 of each of the three classes. Per-class precision and recall use predicted and gold class counts respectively. A zero denominator yields zero. The confusion matrix uses gold labels for rows and predictions for columns. Each error table shows one example with the first pair ID for each observed gold-to-predicted label direction.

Timing begins after one warm-up batch and includes preprocessing, inference, and label decoding. Each prediction inherits the measured wall-clock time for its batch divided by the number of predictions in that batch. The report gives the mean, median, and nearest-rank 95th percentile of these per-row values. Loading, fitting, and writing outputs are outside the timing window. Batch averages characterize throughput at the measured batch size. For single-example timing, use `--batch-size 1`.

TF-IDF is trained on the designated training split and qualifies for held-out claims. The published FinBERT, RoBERTa, and PhoBERT checkpoints have unresolved training and model-selection overlap with the replacement test split. The English checkpoint matches the app's FinBERT repository. The model manager also has a Vietnamese loader under a different repository ID from the evaluated PhoBERT checkpoint. [Model manager](../src/app/model_manager.py)
