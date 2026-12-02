# Translation augmentation

[translate.py](translate.py) reads [source.json](source.json) from its working directory. Each entry has `Sentence` and `Sentiment`. The Gemini prompt requests Vietnamese text with the original sentiment label. This pipeline prepares training examples independently of the stock-news index.

For a live run, use this directory as the working directory, its [requirements file](requirements.txt), and `GEMINI_API_KEY` as shown in [.env.example](.env.example). The script initializes its client at import time. A run writes `translated_source.json`, periodic checkpoint files, or a partial file on quota exhaustion.

Checkpoints record progress, but each invocation starts from the beginning. A short batch response only emits a warning, so a final filename does not establish full coverage. For changes to batching or retries, use a small paired input and a stubbed response. Check output count, row alignment, and sentiment preservation for success, short responses, and quota exhaustion.
