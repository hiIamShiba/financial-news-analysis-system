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

The default replay reads the tracked processed news snapshot. Open the English and Vietnamese example below the article cards to inspect the saved predictions from the [bilingual evaluation](BENCHMARKS.md).

## Public replay deployment

The public replay and the local Python dashboard read the same processed corpus,
`data/processed/news_with_sentiment.json`. The public build groups articles by
ticker so the browser loads only the selected company's coverage. The initial
cutoff is the latest publication day. Use Next and Previous to browse all
matching articles, ten per page. The replay runs without credentials.

With Node.js 22.12 or newer, run these commands from the repository root:

```sh
cd frontend
npm ci
npm test
npm run preview
```

`npm test` builds the production site and exercises its controls. Open the local
URL printed by Vite. For a development server with live updates, run `npm run dev`.

GitHub Actions tests pull requests. On a push to `main`, the **Test and publish**
workflow waits for both the frontend walkthrough and the Python offline suite,
uploads the tested build to the existing `financial-news-replay` Pages project,
and compares each public file with the build artifact. To retry after changing
credentials, run the workflow manually on `main`.

In repository Settings → Secrets and variables → Actions, set the secret
`CLOUDFLARE_API_TOKEN` to a token with Cloudflare Pages Edit access scoped to the
hosting account. Set the variable `CLOUDFLARE_ACCOUNT_ID` to that account's ID.
[Production replay](https://financial-news-replay.pages.dev/)

Open the public URL signed out. Select AAPL and set the cutoff to May 12, 2026.
Follow a May 12 headline citation, then step back to May 11 and verify that the May 12 articles disappear.
Switch to NVDA at that same cutoff and follow a citation to its source card.
Pick a date before the displayed coverage range to view the empty state.

## 2. Offline Verification & CI Checks

To run the full offline verification suite (matching `.github/workflows/ci.yml`):

1. Install the offline CI dependencies:

   ```bash
   python -m pip install -r requirements-ci.txt
   ```

2. Parse all Python modules under `src/`, `evaluation/`, and `tests/`:

   ```bash
   python -c "import ast, pathlib; files = sorted(p for folder in ('src', 'evaluation', 'tests') for p in pathlib.Path(folder).rglob('*.py')); [ast.parse(p.read_text(encoding='utf-8-sig'), filename=str(p)) for p in files]; print('Parsed', len(files), 'modules')"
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

- **Rebuild the local ChromaDB index** from `data/processed/news_with_sentiment.json` and review full system details: see [ARCHITECTURE.md](ARCHITECTURE.md).
- **Run live analysis with Groq, Finnhub, and local FinBERT/PhoBERT models**: install `src/app/requirements.txt` and configure `.env` as documented in [ARCHITECTURE.md](ARCHITECTURE.md#full--gpu-environment-setup).
