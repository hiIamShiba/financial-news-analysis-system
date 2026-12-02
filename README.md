# Financial News Analysis System

**What news about a company had been published by a particular date?** This Streamlit dashboard lets you check. Select a ticker and a cutoff date to replay the latest ten matching stories from a snapshot of **33,178 financial articles**. Follow a headline citation to its source card to inspect the publication time, publisher, original link, and FinBERT sentiment.

![Recorded AAPL historical replay showing a citation, a date change, and an English–Vietnamese prediction example](docs/media/historical-replay.gif)

In the recording, a May 12 citation opens its source card. Moving the cutoff to **May 11, 2026** changes the headlines and removes the later article from the evidence. The final view shows how FinBERT and PhoBERT scored an English sentence and its Vietnamese translation. [Open the recording](docs/media/historical-replay.gif)

## Run the demo

From the repository root, use an activated Python 3.10 virtual environment. After installing the dependencies, historical replay runs offline using the tracked snapshot and saved predictions.

```sh
python -m pip install -r requirements-demo.txt
python -m streamlit run src/app/app.py
```

Open the local URL printed by Streamlit. Start with **AAPL · May 12, 2026**, then try the previous day. Select **BRK-B** to see how the dashboard handles missing coverage. The snapshot contains articles tagged to 14 of the 15 selectable tickers. [Setup and CI instructions](docs/QUICKSTART.md)

## Bilingual sentiment benchmark

The evaluation uses **9,838 English–Vietnamese pairs** from a pinned public dataset. Preparation keeps each sentence and its translation together, removes normalized duplicates and label conflicts, then assigns 7,874 pairs to training, 982 to validation, and 982 to testing. Each row below reports scores on 982 test sentences in the indicated language.

| Model | Test language | Evaluation | Macro-F1 | Accuracy |
| --- | --- | --- | ---: | ---: |
| TF-IDF + logistic regression | English | Held-out | 0.3165 | 0.3167 |
| TF-IDF + logistic regression | Translated Vietnamese | Held-out | 0.3432 | 0.3432 |
| FinBERT | English | Diagnostic | 0.3741 | 0.4196 |
| RoBERTa | English | Diagnostic | 0.3837 | 0.4134 |
| PhoBERT | Translated Vietnamese | Diagnostic | 0.5093 | 0.5173 |

The two TF-IDF classifiers were fitted exclusively on their training partitions. The original notebook split files are unavailable, so the published transformer checkpoints may have seen examples in this replacement test set. Their scores describe checkpoint behavior on this sample. For example, FinBERT labeled **227 of 329 negative English sentences** as positive. The release rerun reproduced all five confusion matrices. [Verified results and error analysis](docs/BENCHMARKS.md) · [Machine-readable report](evaluation/reporting/results.json)

To reproduce the scores, install the pinned evaluation dependencies from the [benchmark guide](docs/BENCHMARKS.md) in a separate environment, then run the following command. The first run fetches the pinned dataset and model checkpoints.

```sh
python -m evaluation.run
```

## How it works

| Component | Implementation |
| --- | --- |
| Historical retrieval | Filters the processed JSON by exact ticker membership, includes the entire cutoff day on the snapshot’s recorded calendar, and breaks timestamp ties by article ID. An extractive summary cites up to three distinct headlines. [Application guide](src/app/AGENTS.md) |
| News ingestion | Collects Finnhub company news, merges shared stories by article ID, and labels titles and summaries with FinBERT. An optional Chroma index stores MiniLM embeddings and supports repeatable imports keyed by source ID. [Ingestion guide](src/ingestion/AGENTS.md) |
| Language evaluation | Fits a scikit-learn baseline per language and runs three revision-pinned transformer checkpoints. Outputs include per-class metrics, confusion matrices, timings, and cited dataset revisions. [Split provenance](evaluation/data/README.md) · [Original research notebooks](notebooks/AGENTS.md) |
| Optional live analysis | Uses a Finnhub quote, English FinBERT sentiment, and a Groq-generated report. Yahoo Finance history feeds the dashboard chart. For this mode, install the full app dependencies and configure `FINNHUB_API_KEY` and `GROQ_API_KEY` in a local `.env`. The CLI entry point is `python src/app/main_agent.py`. [Full app dependencies](src/app/requirements.txt) |

For the full app’s pinned CUDA 12.1 PyTorch wheels, use `python -m pip install --extra-index-url https://download.pytorch.org/whl/cu121 -r src/app/requirements.txt` in its own environment. For component ownership, offline checks, and development entry points, see the [repository guide](AGENTS.md).

The [release checklist](docs/RELEASE.md) records the walkthrough and benchmark verification.

Developed for an Industrial NLP course. Market analysis is for educational use.
