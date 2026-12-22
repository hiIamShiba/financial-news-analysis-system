# Financial News Analysis System

[Company Research](https://financial-news-replay.pages.dev/) · [Archive Replay](https://financial-news-replay.pages.dev/?view=replay) · [System Status](https://financial-news-replay.pages.dev/?view=status)

Market Desk combines daily financial news, FinBERT sentiment predictions and company research for 15 US securities.

- **Company Research** shows saved market observations, a cited news brief and a validated assessment for the selected session. The live quote loads separately.
- **Archive Replay** filters the article archive by company, publication cutoff and sentiment. Headline citations link to article cards and publisher sources.
- **System Status** shows collection progress, publication checks, incidents and model output from the independent status feed.

See the [architecture guide](docs/ARCHITECTURE.md) for the data pipeline and the [quickstart](docs/QUICKSTART.md) for local development.

## Sentiment Evaluation

The ingestion pipeline classifies English articles with **FinBERT**. Separately, the benchmark below compares English classifiers against a Vietnamese **PhoBERT** track built to test whether LLM-translated data can train a Vietnamese financial sentiment model.

All five models are evaluated strictly **held-out** on **4,800 conflict-free English–Vietnamese sentence pairs** (`3,842` train / `479` validation / `479` test) published at [PhongTuThe/bilingual-financial-sentiment](https://huggingface.co/datasets/PhongTuThe/bilingual-financial-sentiment). Each transformer was fine-tuned from scratch on `train`, selected on `validation` by macro-F1 (without touching `test`), and verified against the exact split SHA-256 via `training_manifest.json`. Each row reports metrics on 479 held-out test sentences in the indicated language:

| Model | Base checkpoint | Test language | Evaluation | Macro-F1 | Accuracy | P95 ms (CPU) |
| --- | --- | --- | --- | ---: | ---: | ---: |
| TF-IDF + logistic regression | — | English | Held-out | 0.7230 | 0.7808 | 0.039 |
| TF-IDF + logistic regression | — | Translated Vietnamese | Held-out | 0.7758 | 0.8205 | 0.054 |
| FinBERT | `yiyanghkust/finbert-pretrain` | English | Held-out | 0.7839 | 0.8413 | 20.501 |
| RoBERTa | `roberta-base` | English | Held-out | 0.8129 | 0.8539 | 22.969 |
| PhoBERT | `vinai/phobert-base` | Translated Vietnamese | Held-out | 0.8548 | 0.8873 | 22.320 |

Every transformer outperforms its language's TF-IDF baseline by **+6.1 to +9.0 macro-F1 points**. Note that FinBERT is initialized from `yiyanghkust/finbert-pretrain` (financial-domain pretraining only, without prior Financial PhraseBank sentiment fine-tuning) so all three transformers are leak-free on this split. See [docs/BENCHMARKS.md](docs/BENCHMARKS.md) for dataset audit findings, training hyperparameters, error analysis, and reproduction steps, or inspect [evaluation/reporting/results.json](evaluation/reporting/results.json).

### Published Models & Dataset

| Resource | Role | Hugging Face |
| --- | --- | --- |
| Bilingual Financial Sentiment Splits | Leak-free EN–VI train/val/test splits (`seed=42`) | [PhongTuThe/bilingual-financial-sentiment](https://huggingface.co/datasets/PhongTuThe/bilingual-financial-sentiment) |
| FinBERT (English) | Leak-free fine-tuned financial BERT | [PhongTuThe/finbert-financial-sentiment](https://huggingface.co/PhongTuThe/finbert-financial-sentiment) |
| RoBERTa (English) | Highest-scoring English transformer | [PhongTuThe/roberta-financial-sentiment](https://huggingface.co/PhongTuThe/roberta-financial-sentiment) |
| PhoBERT (Vietnamese) | Translation-augmented Vietnamese experiment | [PhongTuThe/phobert-financial-sentiment](https://huggingface.co/PhongTuThe/phobert-financial-sentiment) |

## Quickstart

With Node.js 22.12 or newer, run the following from the repository root.

```sh
cd frontend
npm ci
npm test
npm run preview
```

Open the URL printed by Vite. Saved research and the archive work without provider credentials. Live quotes need a Finnhub key and System Status needs access to its public feed.

### Reproduce the Sentiment Benchmark

Install the pinned evaluation dependencies listed in [docs/BENCHMARKS.md](docs/BENCHMARKS.md) in a separate environment, then run:

```sh
python -m evaluation.run
```

## Project Structure

```text
.
├── frontend/           # Svelte views, quote endpoint and website tests
├── deploy/             # Cloud Run collector and status Workers
├── data/               # News snapshots, security catalog, research and fixtures
├── docs/               # Architecture, quickstart, operations and benchmarks
├── evaluation/         # Dashboard checks and bilingual evaluation
├── notebooks/          # Training experiments
├── src/
│   ├── app/            # Market sessions, company briefs and research publication
│   ├── augmentation/   # English-to-Vietnamese translation pipeline
│   └── ingestion/      # Collection, FinBERT labeling, monitoring and recovery
└── tests/              # Offline Python regression tests
```

---

*Developed for an Industrial NLP research project. All market analysis outputs are for educational purposes only and do not constitute financial advice.*
