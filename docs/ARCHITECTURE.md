# System architecture

## Published website

[Market Desk](../frontend/src/App.svelte) serves three Svelte views from Cloudflare Pages. Pages serves the tested static build and the live quote function. Data collection and assessment generation run separately.

```mermaid
flowchart LR
    FH["Finnhub company news"] --> CN["Daily collection"]
    CN --> SI["FinBERT scoring"]
    SI --> JSON["Processed news snapshots"]
    JSON --> V["Website build"]
    JSON --> PUB["Research publisher"]
    Y["Yahoo Finance session history"] --> PUB
    G["Groq assessment"] --> PUB
    PUB --> R["Public research bundles and indexes"]
    R --> V
    V --> REPLAY["Archive Replay"]
    V --> CR["Company Research"]
    Q["Finnhub quote via Pages Function"] --> CR
    OBS["Independent observer"] --> W["Status Worker"]
    W --> ST["System Status"]
```

### Company Research

[The publisher](../src/app/publish_research.py) builds each session from [market observations](../src/app/dashboard_market.py) and a [company news brief](../src/app/company_brief.py). [Assessment validation](../src/app/assessment_pipeline.py) checks evidence and separates public and private results. The website reads indexes and reports under `data/published/research/v1/`; the build validates all files in that directory but emits only `index.json` and the indexed bundles into the static site while keeping immutable bundles and `.history.json` on disk for rollback. A live quote from [the Pages Function](../frontend/functions/api/quote.js) is independent of the saved session.

### Archive Replay

[The collector](../src/ingestion/collect_news.py) merges articles by source ID and [sentiment inference](../src/ingestion/sentiment_inference.py) scores new and edited English texts. The [build](../frontend/vite.config.js) groups the processed files by ticker and month. [ReplayView.svelte](../frontend/src/lib/ReplayView.svelte) filters these files by inclusive publication date and sentiment, then links headline citations to the corresponding cards.

Citation URLs store the ticker, cutoff, sentiment and one-based page number alongside the article ID. Older links carry only the ID. For those links, the browser loads a lookup file by ID suffix and opens the article on its publication day under its alphabetically first ticker, with all sentiments included.

### System Status

[The observer](MONITORING_OBSERVER.md) reads scheduler, collection and publication evidence. It publishes a validated snapshot through a separate Worker. [SystemStatus.svelte](../frontend/src/lib/SystemStatus.svelte) displays that evidence and checks its expiry. The other views can load when the status feed is unavailable.

### Development and deployment

Start with the [website quickstart](QUICKSTART.md). [Cloud Run setup](CLOUD_RUN_SETUP.md) describes the daily job and model cache. The [ingestion guide](../src/ingestion/AGENTS.md) covers local updates. The [publication workflow](../.github/workflows/ci.yml) checks the website, Workers and Python pipeline before deployment.

## Translation augmentation and evaluation (`src/augmentation/`, `evaluation/`, `notebooks/`)

- **`src/augmentation/translate.py`**: Translates English financial sentences (`source.json`) into Vietnamese via the Gemini API while preserving sentiment labels, saving periodic checkpoints.
- **`evaluation/`**: Reproducible leak-free training (`python -m evaluation.train`) and single-command held-out benchmark (`python -m evaluation.run`) that downloads checksum-verified source files, constructs leak-free paired splits (`prepare.py`), trains held-out TF-IDF baselines and evaluates revision-pinned transformer checkpoints verified via `training_manifest.json` (`runners.py`), and exports full metrics, confusion matrices, per-batch timings, and representative errors (`reporting/`). See [BENCHMARKS.md](BENCHMARKS.md) and [evaluation/data/README.md](../evaluation/data/README.md).
- **`notebooks/`**: Original Colab/Kaggle training notebooks for the TF-IDF baseline, FinBERT, RoBERTa, and PhoBERT checkpoints.
