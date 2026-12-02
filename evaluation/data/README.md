# Bilingual evaluation data

The replacement benchmark uses the English and Vietnamese files under `raw/ttphong` in the project's public Hugging Face dataset at revision `7e1c64281eb867f817116a7db7b9363bce9e9425`. The notebook train/test files are absent from Git and the public dataset history provides no original partition manifest. The results for this replacement measure performance on a new split. [Pinned contributor files](https://huggingface.co/datasets/finance-sentiment/financial-phrase-sentiment/tree/7e1c64281eb867f817116a7db7b9363bce9e9425/raw/ttphong)

The `raw/ttphong` files combine two blocks: a 5,842-row Financial Sentiment block (Financial PhraseBank and FiQA headlines) and an 11,931-row Twitter block matching [source.json](../../src/augmentation/source.json). In `en_dataset.json` (17,773 rows), the Financial Sentiment block sits at `[0:4050]` and `[15981:17773]`, while in `vi_dataset.json` (17,683 rows) it sits contiguously at `[0:5842]`. All 5,842 sentiment labels agree in order, and spot checks across positions 0, 500, 1500, 2500, 3500, 4049, 4050, 4200, 4800, 5200, 5600, and 5841 confirm 1-to-1 translation alignment. The separate 11,931-row Twitter block (`en[4050:15981]`, `vi[5842:]`) is excluded because 90 translated rows were dropped during batch translation. `raw/ctky` is excluded for the same reason (100 dropped rows, binary labels only). `raw/ndanh` (10,038 rows) is excluded because audit checks showed near-random label assignment across strong sentiment words (for example, `"layoff"` is split 213 positive / 235 negative / 217 neutral, and a held-out TF-IDF baseline scored ~0.32–0.34 macro-F1). [Paired upload](https://huggingface.co/datasets/finance-sentiment/financial-phrase-sentiment/commit/39cf6cdaa22a809caadb36fbcabdecbdd6a3402a)

The Vietnamese rows are LLM translations of the English source. In this project, the English news dashboard uses FinBERT on English articles, while the Vietnamese PhoBERT track tests whether translation-augmented data can train a sentiment classifier. Interpret Vietnamese scores as performance on translated input; native Vietnamese financial reporting requires its own labeled evaluation set.

## Prepare

From the repository root, run with Python 3.10 or later.

```sh
python -m evaluation.data.prepare --output-dir evaluation-output/data
```

The first run downloads the two pinned files into the ignored `evaluation/data/.source-cache/` directory. Subsequent runs with the cache populated use local files. For an explicitly offline run, pass `--source-dir` with a folder containing both `en_dataset.json` and `vi_dataset.json`. Input byte hashes are checked every run. You can also download the inputs directly and keep their original basenames. [English input](https://huggingface.co/datasets/finance-sentiment/financial-phrase-sentiment/resolve/7e1c64281eb867f817116a7db7b9363bce9e9425/raw/ttphong/en_dataset.json) · [Vietnamese input](https://huggingface.co/datasets/finance-sentiment/financial-phrase-sentiment/resolve/7e1c64281eb867f817116a7db7b9363bce9e9425/raw/ttphong/vi_dataset.json)

```sh
python -m evaluation.data.prepare --source-dir evaluation/data/.source-cache --output-dir evaluation-output/data
python -m unittest discover -s tests -p test_eval_splits.py
```

Preparation writes `splits.jsonl` and `split_manifest.json`. A pair ID records the zero-based position in the aligned 5,842-row block, starting at `ttphong-00000`. Empty text, missing labels, and label disagreements stop preparation. Every row has `pair_id`, `language`, `text`, `label`, and `split`.

Before partitioning, the script groups pairs that share text in either language, including duplicate chains. The comparison uses Unicode NFKC normalization, case folding, and whitespace collapsing. It keeps the lowest source index in each single-label group and discards conflicting groups in full. This removes 14 duplicate pairs and 1,028 pairs with label conflicts (a known artifact in the 5,842-row Financial Sentiment compilation where identical sentences appear under multiple labels), leaving 4,800 conflict-free pairs. The rule addresses normalized exact repeats. Related wording and translation quality still affect interpretation of the benchmark.

Within each class, the script ranks pairs by a SHA-256 hash of the seed and pair ID and assigns roughly 80% to train, 10% to validation, and 10% to test. English and Vietnamese stay together. The seed-42 reference manifest records the output checksum and the following counts, in pairs. Each pair contributes one row per language. [Seed-42 manifest](split_manifest.json)

| Split | Negative | Neutral | Positive | Pairs |
| --- | ---: | ---: | ---: | ---: |
| Train | 278 | 2,084 | 1,480 | 3,842 |
| Validation | 34 | 260 | 185 | 479 |
| Test | 34 | 260 | 185 | 479 |

Use train for fitting, validation for model selection, and test for the final report. Checkpoint provenance needs a separate review because a published model may have trained on rows that are now in the replacement test split.
