# Website quickstart and offline checks

## Public replay deployment

The [published website](https://financial-news-replay.pages.dev/) and the local preview use the same Svelte application. The build reads the security catalog, the published research indexes and their referenced bundles (excluding superseded bundles kept on disk for rollback), and the base and monthly files in `data/processed/`. Archive Replay loads the selected company's coverage and applies the cutoff in the browser.

With Node.js 22.12 or newer, run these commands from the repository root:

```sh
cd frontend
npm ci
npm test
npm run preview
```

`npm test` builds the production site and exercises its controls. Open the local
URL printed by Vite. For a development server with live updates, run `npm run dev`.

With Google Chrome installed, run `npm run test:browser` after `npm test` to
check the built archive at mobile widths and reload a historical citation.
The browser tests serve the built files locally and run in CI before publication.

GitHub Actions tests pull requests. On a push to `main`, the **Test and publish**
workflow waits for both the frontend walkthrough and the Python offline suite,
uploads the tested build to the existing `financial-news-replay` Pages project,
and compares each public file with the build artifact. To retry after changing
credentials, run the workflow manually on `main`.

In repository Settings → Secrets and variables → Actions, set the secret
`CLOUDFLARE_API_TOKEN` to a token with Cloudflare Pages Edit access scoped to the
hosting account. Set the variable `CLOUDFLARE_ACCOUNT_ID` to that account's ID.
[Production replay](https://financial-news-replay.pages.dev/)

Open the public URL signed out. Check that Company Research displays a saved session and its citations even when live quotes are unavailable. Open System Status and check the observation time and publication stage. In Archive Replay, select AAPL and set the cutoff to May 12, 2026.
Follow a May 12 headline citation, then step back to May 11 and verify that the May 12 articles disappear.
Switch to NVDA at that same cutoff and follow a citation to its source card.
Pick a date before the displayed coverage range to view the empty state.

## Offline Python checks

Use Python 3.10 in an activated virtual environment at the repository root. These checks mirror the Python job in [CI](../.github/workflows/ci.yml).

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
   python -c "from src.ingestion.snapshot import read_snapshot as load; raw = load('data/raw/bert_news_db.json'); processed = load('data/processed/news_with_sentiment.json'); assert raw.keys() == processed.keys(), 'Article IDs differ'; print(len(raw), 'matching article IDs')"
   ```

4. Discover and run all offline unit tests:

   ```bash
   python -m unittest discover -s tests -p "test_*.py" -v
   ```

## Data updates

Website development does not require a collection run or a model download. For scheduled collection and research publication see the [ingestion guide](../src/ingestion/AGENTS.md) and [Cloud Run setup](CLOUD_RUN_SETUP.md). The [observer guide](MONITORING_OBSERVER.md) describes the independent System Status feed.
