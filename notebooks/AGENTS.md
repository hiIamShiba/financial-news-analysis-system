# Research notebooks

For the reproducible replacement evaluation, start with the [bilingual benchmark](../docs/BENCHMARKS.md). It documents the single-command run, dataset provenance, and measured scores.

| Notebook | Experiment | Expected split files |
| --- | --- | --- |
| [Baseline](Baseline.ipynb) | English and Vietnamese TF-IDF with logistic regression | Both languages |
| [FinBERT](FinBERT_train.ipynb) | English classifier initialized from ProsusAI/finbert | English |
| [RoBERTa](RoBERTa-base_train.ipynb) | English roberta-base classifier | English |
| [PhoBERT](PhoBERT_train.ipynb) | Vietnamese classifier initialized from vinai/phobert-base | Vietnamese |

English runs expect `en_train.json` and `en_test.json`. Vietnamese runs expect `vi_train.json` and `vi_test.json`. PhoBERT also reads an absolute `/content/vi_test.json` path during evaluation. The split files are absent from Git. The [translation input](../src/augmentation/source.json) is source material, and the [processed news snapshot](../data/processed/news_with_sentiment.json) contains model predictions.

The committed notebooks have no saved cell outputs. The [README](../README.md) records historical scores. For a new benchmark, record the dataset revision, split construction, seed, label mapping, and metric averaging alongside the result. Keep an original sentence and its translation in the same partition when constructing parallel splits. Check where validation data is used during model selection before reporting a held-out test score.
