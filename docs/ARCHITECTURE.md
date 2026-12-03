# System Architecture & Technical Details

This document covers the internal architecture, ingestion pipeline, vector indexing, live analysis mode, and environment configuration for the Financial News Analysis System.

## End-to-End Architecture

```mermaid
flowchart LR
    subgraph Ingestion["Offline Ingestion & Indexing"]
        FH["Finnhub Company News API"] --> CN["collect_news.py<br/>Deduplicate by article ID"]
        CN --> SI["sentiment_inference.py<br/>English FinBERT labeling"]
        SI --> JSON["data/processed/<br/>news_with_sentiment.json"]
        JSON --> CI["chroma_ingestion.py<br/>MiniLM embeddings"]
        CI --> CH["ChromaDB Vector Index<br/>(optional)"]
    end

    subgraph App["Streamlit Dashboard & CLI (src/app/)"]
        JSON --> NS["news_store.py<br/>Point-in-time retrieval"]
        NS --> RUI["replay_ui.py<br/>Offline historical replay<br/>+ article citations"]
        NS --> LIVE["main_agent.py / live_ui.py<br/>Finnhub quote + Yahoo trend<br/>+ FinBERT + Groq Llama 3.3"]
    end

    subgraph Eval["Bilingual Evaluation (evaluation/)"]
        HF["Hugging Face Dataset<br/>raw/ttphong (4,800 pairs)"] --> PREP["prepare.py<br/>Dedup & stratified split"]
        PREP --> RUN["runners.py<br/>TF-IDF, FinBERT, RoBERTa, PhoBERT"]
        RUN --> REP["results.json &<br/>parallel.json"]
    end

    REP -.-> RUI
```

## Components

### 1. Historical Retrieval & Extractive Summary (`src/app/`)

- **`news_store.py`**: Implements `get_news(ticker, as_of, limit=10)` over the base and monthly files in `data/processed/`. Filters by exact membership in `affected_tickers`, includes the full cutoff calendar day on the snapshot's recorded timestamps without lookahead leakage, and sorts latest-first with deterministic article-ID tie-breaking.
- **`replay_summary.py`**: Builds a concise extractive summary from up to three distinct headlines, attaching source article IDs so every claim links directly to its underlying article card.
- **`replay_ui.py`**: Renders the offline historical replay view, date selector, cited article cards (publication timestamp, publisher, original URL, FinBERT sentiment score), empty-state handling for uncovered tickers (e.g. `BRK-B` on January 1, 2026), and the expandable English–Vietnamese parallel prediction preview from `evaluation/examples/parallel.json`.

### 2. News Ingestion & ChromaDB Indexing (`src/ingestion/`)

- **`collect_news.py`**: Pulls company news from Finnhub across the 15 tracked tickers and merges multi-ticker articles by source article ID into the base and monthly files in `data/raw/`.
- **`sentiment_inference.py`**: Runs offline English FinBERT classification on article titles and summaries, producing matching monthly and base files in `data/processed/` with identical article IDs.
- **`chroma_ingestion.py`**: Optionally indexes the processed snapshot into a local ChromaDB collection using `all-MiniLM-L6-v2` embeddings. Writes are keyed by source article ID so re-imports are idempotent and stale ticker memberships are cleared cleanly.

### 3. Live Analysis Mode (`src/app/`)

Live analysis combines historical news retrieval with real-time market data and LLM synthesis:

- **Market data**: Real-time stock quotes from Finnhub (`get_stock_price.py`) and 30-day price history from Yahoo Finance (`get_stock_trend.py`).
- **Sentiment inference**: On-demand FinBERT classification via `model_manager.py` and `sentiment_analyzer.py`.
- **Reasoning agent**: `main_agent.py` calls Groq (`llama-3.3-70b-versatile`) with a structured financial analysis prompt grounded in Event Study Theory (Fama) and Financial Sentiment Theory (Tetlock).
- **Entry points**: Switch the Streamlit sidebar to **Live analysis** (`live_ui.py`), or run the CLI directly with `python src/app/main_agent.py`.

### 4. Translation Augmentation & Evaluation (`src/augmentation/`, `evaluation/`, `notebooks/`)

- **`src/augmentation/translate.py`**: Translates English financial sentences (`source.json`) into Vietnamese via the Gemini API while preserving sentiment labels, saving periodic checkpoints.
- **`evaluation/`**: Reproducible leak-free training (`python -m evaluation.train`) and single-command held-out benchmark (`python -m evaluation.run`) that downloads checksum-verified source files, constructs leak-free paired splits (`prepare.py`), trains held-out TF-IDF baselines and evaluates revision-pinned transformer checkpoints verified via `training_manifest.json` (`runners.py`), and exports full metrics, confusion matrices, per-batch timings, and representative errors (`reporting/`). See [BENCHMARKS.md](BENCHMARKS.md) and [evaluation/data/README.md](../evaluation/data/README.md).
- **`notebooks/`**: Original Colab/Kaggle training notebooks for the TF-IDF baseline, FinBERT, RoBERTa, and PhoBERT checkpoints.

## Full & GPU Environment Setup

The offline demo requires only `requirements-demo.txt`. To run **Live analysis** or local model inference:

1. Create a separate Python 3.10 virtual environment and install the full application dependencies:

   ```sh
   python -m pip install -r src/app/requirements.txt
   ```

   For CUDA 12.1 PyTorch wheels on Windows/Linux GPUs:

   ```sh
   python -m pip install --extra-index-url https://download.pytorch.org/whl/cu121 -r src/app/requirements.txt
   ```

2. Create a `.env` file in the repository root (or `src/app/.env`):

   ```env
   FINNHUB_API_KEY=your_finnhub_api_key
   GROQ_API_KEY=your_groq_api_key
   ```

3. Launch either the dashboard (`python -m streamlit run src/app/app.py` → **Live analysis**) or the CLI (`python src/app/main_agent.py`).
