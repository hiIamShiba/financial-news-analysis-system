# Financial News Analysis System

[Open the public financial news replay](https://financial-news-replay.pages.dev/) · Compare dated announcements from Apple, Microsoft, NVIDIA, Amazon, and Alphabet.

An end-to-end financial NLP platform that combines a **33,178-article FinBERT-labeled news corpus**, point-in-time historical replay with article-level citations, an optional live LLM analysis agent, and a reproducible English–Vietnamese sentiment benchmark.

**Tech stack:** Python 3.10 · PyTorch · Hugging Face Transformers (FinBERT, RoBERTa, PhoBERT) · scikit-learn · ChromaDB · Streamlit · Groq (Llama 3.3 70B) · Finnhub · Yahoo Finance

![Recorded AAPL historical replay showing a citation, a date change, and an English–Vietnamese prediction example](docs/media/historical-replay.gif)

*Historical replay demo: inspecting a cited May 12, 2026 AAPL story, stepping back to May 11 to verify cutoff filtering, and viewing a parallel English/Vietnamese sentiment prediction.*

## Key Highlights

- **Point-in-time retrieval without lookahead leakage:** Exact ticker-membership filtering and calendar-day cutoffs over 33,178 tracked articles with deterministic tie-breaking and clickable headline-to-source citations.
- **Offline-first demo & CI suite:** Launch the full historical replay dashboard with zero API keys or GPU dependencies, backed by automated unit tests for retrieval, summary citations, ChromaDB idempotency, and evaluation integrity.
- **Live agentic analysis (optional):** Combines Finnhub quotes, 30-day Yahoo Finance history, FinBERT sentiment, and Groq Llama 3.3 70B structured financial reasoning via Streamlit or CLI.
- **Audited bilingual evaluation:** Single-command benchmark comparing held-out TF-IDF baselines against revision-pinned FinBERT, RoBERTa, and PhoBERT checkpoints with per-class metrics, confusion matrices, and latency measurements.

## System Architecture

```mermaid
flowchart LR
    A["Finnhub News<br/>(33,178 articles)"] --> B["FinBERT Labeling<br/>& Deduplication"]
    B --> C["Processed Snapshot<br/>& Optional ChromaDB"]
    C --> D["Offline Historical Replay<br/>(Streamlit + Citations)"]
    C --> E["Live Analysis Agent<br/>(Finnhub + Yahoo + Groq)"]
    F["Parallel EN–VI Corpus<br/>(4,800 clean pairs)"] --> G["Reproducible Benchmark<br/>(TF-IDF, FinBERT, RoBERTa, PhoBERT)"]
```

For detailed module responsibilities, ChromaDB indexing, and GPU/live-mode setup, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Sentiment Evaluation

The news dashboard classifies English articles with **FinBERT**. Separately, the benchmark below compares English classifiers against a Vietnamese **PhoBERT** track built to test whether LLM-translated data can train a Vietnamese financial sentiment model.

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

The [public replay quickstart](docs/QUICKSTART.md#public-replay-deployment) builds
a static Svelte app for Cloudflare Pages with five-company coverage,
headline citations, and links to the original announcements.
The recorded walkthrough above uses the larger local research snapshot.

### 1. Offline Historical Replay (No API Keys)

Requires Python 3.10+ in an activated virtual environment:

```sh
python -m pip install -r requirements-demo.txt
python -m streamlit run src/app/app.py
```

Open the local URL printed by Streamlit. Start with **AAPL · May 12, 2026**, move the cutoff back to **May 11, 2026** to see citations and cards update, or select **BRK-B** to inspect missing-coverage handling. See [docs/QUICKSTART.md](docs/QUICKSTART.md) for full setup and CI commands.

### 2. Reproduce the Sentiment Benchmark

Install the pinned evaluation dependencies listed in [docs/BENCHMARKS.md](docs/BENCHMARKS.md) in a separate environment, then run:

```sh
python -m evaluation.run
```

### 3. Live Analysis Mode (Optional)

To enable real-time quotes, 30-day trend charts, and Groq LLM reports, install `src/app/requirements.txt`, configure `FINNHUB_API_KEY` and `GROQ_API_KEY` in `.env`, and switch the sidebar to **Live analysis** (or run `python src/app/main_agent.py`). See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#full--gpu-environment-setup) for CUDA setup details.

## Project Structure

```text
.
├── data/               # Tracked raw and FinBERT-labeled news snapshots (33,178 articles)
├── docs/               # Architecture, benchmarks, quickstart, and demo media
├── evaluation/         # Reproducible split preparation, model runners, and verified reports
├── notebooks/          # Training notebooks for Baseline, FinBERT, RoBERTa, and PhoBERT
├── src/
│   ├── app/            # Streamlit replay/live UI, point-in-time store, and Groq CLI agent
│   ├── augmentation/   # English-to-Vietnamese Gemini translation pipeline
│   └── ingestion/      # Finnhub news collection, FinBERT labeling, and ChromaDB indexing
└── tests/              # Offline unit and Streamlit UI regression tests
```

---

*Developed for an Industrial NLP research project. All market analysis outputs are for educational purposes only and do not constitute financial advice.*
