# Quickstart: Clean Offline Demo & CI Verification

This guide covers launching the offline historical demo and running the CI verification suite from a fresh checkout without API keys, local model checkpoints, GPU packages, or a populated `data/chroma_db` directory.

## 1. Clean Offline Demo Launch

Prerequisites: Python **3.10+** and `pip`.

1. Clone the repository and enter the project root:

   ```bash
   git clone <your-repo-url>
   cd financial-news-analysis-system
   ```

2. Create and activate a virtual environment:

   - **macOS / Linux:**

     ```bash
     python -m venv .venv
     source .venv/bin/activate
     ```

   - **Windows (PowerShell):**

     ```powershell
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     ```

3. Install the minimal offline demo dependencies (no PyTorch, CUDA wheels, or provider SDKs required):

   ```bash
   python -m pip install --upgrade pip
   python -m pip install -r requirements-demo.txt
   ```

4. Launch the Streamlit application from the repository root with no `.env` or API keys configured:

   ```bash
   python -m streamlit run src/app/app.py
   ```

> **Note:** The credential-free historical replay mode reads directly from `data/processed/news_with_sentiment.json` once the Historical Demo workstream (`A + C + D`) is merged onto your branch. On the standalone infrastructure branch before that merge, `src/app/app.py` still reflects the base live entrypoint.

## 2. Offline Verification & CI Checks

To run the full offline verification suite (matching `.github/workflows/ci.yml`):

1. Install the offline CI dependencies:

   ```bash
   python -m pip install -r requirements-ci.txt
   ```

2. Parse all Python modules under `src/` and `tests/`:

   ```bash
   python -c "import ast, pathlib; files = sorted(list(pathlib.Path('src').rglob('*.py')) + list(pathlib.Path('tests').rglob('*.py'))); [ast.parse(p.read_text(encoding='utf-8-sig'), filename=str(p)) for p in files]; print('Parsed', len(files), 'modules')"
   ```

3. Verify article ID consistency across the two tracked JSON snapshots:

   ```bash
   python -c "import json, pathlib; load = lambda p: json.loads(pathlib.Path(p).read_text(encoding='utf-8')); raw = load('data/raw/bert_news_db.json'); processed = load('data/processed/news_with_sentiment.json'); assert raw.keys() == processed.keys(), 'Article IDs differ'; print(len(raw), 'matching article IDs')"
   ```

4. Discover and run all offline unit tests:

   ```bash
   python -m unittest discover -s tests -p "test_*.py" -v
   ```

## 3. Optional Full / GPU / Chroma Workflows

- **Rebuild the local ChromaDB index** from `data/processed/news_with_sentiment.json`: see [src/ingestion/AGENTS.md](../src/ingestion/AGENTS.md).
- **Run live analysis with Groq, Finnhub, and local FinBERT/PhoBERT models**: install `src/app/requirements.txt` and configure `.env` as documented in [README.md](../README.md).
