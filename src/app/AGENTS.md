# Application

Both user-facing entry points call `run_financial_agent_analysis` in [main_agent.py](main_agent.py). [app.py](app.py) initializes a cached English model and renders the Streamlit UI. Running `main_agent.py` directly starts the interactive CLI. See the [root README](../../README.md) for launch commands.

| Change | Follow this path |
| --- | --- |
| News selection and sentiment | [sentiment_analyzer.py](sentiment_analyzer.py) retrieves Chroma documents, calls [model_manager.py](model_manager.py), and returns a report string plus news rows. [retrieve_database.py](retrieve_database.py) is a separate utility. |
| Quote or chart | [get_stock_price.py](get_stock_price.py) supplies the Finnhub quote to the agent. [get_stock_trend.py](get_stock_trend.py) supplies Yahoo Finance history to the dashboard alone. The UI requests 45 days and labels the chart 30 days. |
| Report structure | The prompt and JSON parser live in [main_agent.py](main_agent.py). Success returns `agent_analysis` and `source_news`. The UI and CLI consume different fields from the same result. Check both when editing the schema. |
| Language support | Both entry points instantiate English FinBERT. The model manager can load PhoBERT for Vietnamese. Passing a language argument to retrieval does not switch the loaded model. |

## Retrieval checks

The reader opens `./chroma_db` relative to the process working directory and takes the first collection. Its exact filter uses `ticker`. The [indexer](../ingestion/chroma_ingestion.py) writes collection `financial_news` and stores `affected_tickers` as comma-separated text. The semantic fallback has no ticker restriction or publication-date ordering. Launching from the correct directory resolves only the path.

For changes to “latest news”, derive expected articles from the processed JSON with exact membership in the ticker list, sorted by `pubDate` descending. Include a multi-ticker article and a no-coverage case. In the checked-in snapshot, AAPL has matches and BRK-B has none. Exercise the empty-news and provider-error paths too. The current agent can pass error text into the LLM and still produce a report.
