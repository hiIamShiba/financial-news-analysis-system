# Bilingual evaluation data

The replacement benchmark uses the English and Vietnamese files under `raw/ndanh` in the project's public Hugging Face dataset at revision `7e1c64281eb867f817116a7db7b9363bce9e9425`. The notebook train/test files are absent from Git and the public dataset history provides no original partition manifest. The results for this replacement measure performance on a new split. [Pinned contributor files](https://huggingface.co/datasets/finance-sentiment/financial-phrase-sentiment/tree/7e1c64281eb867f817116a7db7b9363bce9e9425/raw/ndanh)

Both contributor files were uploaded together and contain 10,038 rows. All sentiment labels agree in order. Spot checks of the English and Vietnamese text at zero-based positions 0, 5, 154, 537, 867, 1326, 1946, 2275, 3485, 4600, 5117, 6291, 7152, 8243, 9930, and 10037 support recovering pairs by position. The upload contains no pair IDs or alignment specification, and translation equivalence was checked on a sample. The top-level files and the other contributor sets have unequal language counts and lack a usable cross-language key, so this benchmark uses only the `ndanh` contributor data. [Paired upload](https://huggingface.co/datasets/finance-sentiment/financial-phrase-sentiment/commit/73a320b8f2c05c4048138da2bbc172d56b3701c9)

The Vietnamese rows are translations. The project README describes LLM translation for its bilingual dataset, while the public contributor upload lacks a subset-specific account of the translation method, English text origin, and labeling method. Some English entries describe implausible company events. Treat both text and labels as published benchmark examples and interpret Vietnamese scores as performance on translated input.

## Prepare

From the repository root, run with Python 3.10 or later.

```sh
python -m evaluation.data.prepare --output-dir evaluation-output/data
```

The first run downloads the two pinned files into the ignored `evaluation/data/.source-cache/` directory. Subsequent runs with the cache populated use local files. For an explicitly offline run, pass `--source-dir` with a folder containing both `eng_dataset.json` and `vie_dataset.json`. Input byte hashes are checked every run. You can also download the inputs directly and keep their original basenames. [English input](https://huggingface.co/datasets/finance-sentiment/financial-phrase-sentiment/resolve/7e1c64281eb867f817116a7db7b9363bce9e9425/raw/ndanh/eng_dataset.json) · [Vietnamese input](https://huggingface.co/datasets/finance-sentiment/financial-phrase-sentiment/resolve/7e1c64281eb867f817116a7db7b9363bce9e9425/raw/ndanh/vie_dataset.json)

```sh
python -m evaluation.data.prepare --source-dir evaluation/data/.source-cache --output-dir evaluation-output/data
python -m unittest discover -s tests -p test_eval_splits.py
```

Preparation writes `splits.jsonl` and `split_manifest.json`. A pair ID records the source position, starting at `ndanh-00000`. Empty text, missing labels, and label disagreements stop preparation. Every row has `pair_id`, `language`, `text`, `label`, and `split`.

Before partitioning, the script groups pairs that share text in either language, including duplicate chains. The comparison uses Unicode NFKC normalization, case folding, and whitespace collapsing. It keeps the lowest source index in each single-label group and discards conflicting groups in full. This removes 21 duplicate pairs and 179 pairs with label conflicts. The rule addresses normalized exact repeats. Related wording and translation quality still affect interpretation of the benchmark.

Within each class, the script ranks pairs by a SHA-256 hash of the seed and pair ID and assigns roughly 80% to train, 10% to validation, and 10% to test. English and Vietnamese stay together. The seed-42 reference manifest records the output checksum and the following counts, in pairs. Each pair contributes one row per language. [Seed-42 manifest](split_manifest.json)

| Split | Negative | Neutral | Positive | Pairs |
| --- | ---: | ---: | ---: | ---: |
| Train | 2,636 | 2,616 | 2,622 | 7,874 |
| Validation | 329 | 326 | 327 | 982 |
| Test | 329 | 326 | 327 | 982 |

Use train for fitting, validation for model selection, and test for the final report. Checkpoint provenance needs a separate review because a published model may have trained on rows that are now in the replacement test split.
