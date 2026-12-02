# Application

[app.py](app.py) opens the historical replay by default. From the repo root, run `python -m streamlit run src/app/app.py` in an environment with Streamlit 1.57.0 installed. The replay reads the tracked processed snapshot. It runs without provider credentials, a local Chroma index, or model downloads. The dashboard's live analysis action and the interactive CLI both call `run_financial_agent_analysis` in [main_agent.py](main_agent.py).

| Change | Follow this path |
| --- | --- |
| Historical evidence | [news_store.py](news_store.py) selects snapshot articles by exact ticker membership and inclusive calendar day. [replay_summary.py](replay_summary.py) extracts up to three cited headlines. [replay_ui.py](replay_ui.py) links each citation to its article card and displays the stored sentiment. |
| Live sentiment | [sentiment_analyzer.py](sentiment_analyzer.py) calls the same selector with today's date, reclassifies the selected texts with [model_manager.py](model_manager.py), and returns a report string plus news rows. [retrieve_database.py](retrieve_database.py) is a standalone Chroma utility. |
| Quote or chart | [get_stock_price.py](get_stock_price.py) supplies the Finnhub quote to the live agent. [get_stock_trend.py](get_stock_trend.py) supplies 45 days of Yahoo Finance history to [live_ui.py](live_ui.py). |
| Report structure | The prompt and JSON parser live in [main_agent.py](main_agent.py). Success returns `agent_analysis` and `source_news`. The UI and CLI consume different fields from the same result. Check both when editing the schema. |
| Language support | Live analysis uses English FinBERT. Historical replay displays the saved parallel predictions when the evaluation workstream supplies `evaluation/examples/parallel.json`. The file contract is in the [parallel plan](../../docs/PARALLEL_PLAN.md). |

## Retrieval checks

Run `python -m unittest discover -s tests -p "test_*.py" -v` from the repo root. The replay tests cover cutoff boundaries, string-ID tie ordering, multi-ticker stories, source links, and the BRK-B empty state. The UI checks exercise the date control with provider imports blocked. To verify manually, select AAPL on May 12, 2026, open a headline citation, then move the date back a day and check that May 12 stories disappear.
