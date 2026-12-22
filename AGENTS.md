# Working in this repository

The published website uses Svelte and a Python data pipeline. Start in the directory that owns the behavior you want to change. Paths and commands in this file assume the repository root.

| Task | Start here |
| --- | --- |
| Portfolio milestones, acceptance checks, or the first implementation tasks | [Development roadmap](docs/ROADMAP.md) |
| Website views and research publication | [Application guide](src/app/AGENTS.md) |
| Finnhub collection and offline sentiment labeling | [Ingestion guide](src/ingestion/AGENTS.md) |
| English-to-Vietnamese translation and checkpoints | [Augmentation guide](src/augmentation/AGENTS.md) |
| Baselines, model training, splits, or benchmark reproduction | [Notebook guide](notebooks/AGENTS.md) |
| Installing and launching the app | [Offline quickstart](docs/QUICKSTART.md) |

The website reads published research and news files, requests quotes through a Pages Function and reads a separate status feed. The Python publisher calls the LLM. The training corpus contains labeled sentences. The news corpus contains articles and model predictions. Keep that distinction when evaluating models or describing results.

## Offline checks

These commands run with the Python standard library. The first parses the source without importing modules that initialize clients or start collection. The second verifies the article IDs agree across the two tracked snapshots.

```sh
python -c "import ast, pathlib; files = list(pathlib.Path('src').rglob('*.py')); [ast.parse(p.read_text(encoding='utf-8-sig'), filename=str(p)) for p in files]; print('Parsed', len(files), 'modules')"
python -c "from src.ingestion.snapshot import read_snapshot as load; raw = load('data/raw/bert_news_db.json'); processed = load('data/processed/news_with_sentiment.json'); assert raw.keys() == processed.keys(), 'Article IDs differ'; print(len(raw), 'matching article IDs')"
```

Run `npm test` in `frontend/` to build and exercise all three views. From the repository root, install the dependencies in `requirements-ci.txt` and run `python -m unittest discover -s tests -v` to exercise the offline CI suite. For a behavior change, exercise the affected entry point or use a small fixture that covers the changed contract. Report which checks ran and whether models, the local index, or live providers were involved.

## Library documentation

Use Context7 MCP for questions about libraries, frameworks, SDKs, APIs, CLI tools, and cloud services, including syntax, configuration, setup, migrations, porting, and library-specific debugging. Prefer it over web search for library documentation. General programming questions and code-only refactors, debugging, or reviews independent of a library or platform API do not need a lookup.

1. Start with `resolve-library-id` using the library name and the documentation question, unless the user supplies an exact `/org/project` ID.
2. Choose by name match, relevance, snippet coverage, source reputation, and benchmark score. Try alternate names or queries for poor matches. Use a version-specific ID when the user specifies a version.
3. Call `query-docs` with the selected ID and one specific question per concept. Combine concepts when their interaction is the question.
4. Base the answer on the retrieved documentation.
