# Portfolio release verification

Verified on December 2, 2026, from a fresh worktree of integrated commit `3f1832e` using Python 3.10.11 on Windows. This document records the evidence behind the README and the suggested CV wording.

- [x] **Demo launch.** Started Streamlit from the checkout root using the demo runtime without credentials, a local Chroma index, or model weights in the checkout.
- [x] **Browser walkthrough.** Recorded AAPL on May 12, opened the cited article, selected May 11, and confirmed the later article disappeared. Opened the bilingual example and verified that it displayed the saved prediction text in both languages. [Recording](media/historical-replay.gif)
- [x] **Corpus size.** Counted 33,178 distinct article IDs and 14 tagged tickers in the processed snapshot.
- [x] **Benchmark reproduction.** Ran two full CPU evaluations on the aligned 5,842-row `raw/ttphong` Financial Sentiment block (4,800 conflict-free pairs; 479 test pairs per language) after rejecting `raw/ndanh` for near-random label noise. Both runs matched the committed dataset manifest, checkpoint or baseline revision, sample counts, confusion matrices, macro-F1, and accuracy. The regenerated dashboard example matched the tracked JSON. Timing varies by run. [Benchmark procedure](BENCHMARKS.md) · [Results](../evaluation/reporting/results.json)
- [x] **Offline regression suite.** Ran unittest discovery using the CI dependencies. The complete evaluation command separately verified the pinned source inputs.
- [x] **Evidence labels.** The README identifies that English FinBERT powers the news dashboard, that PhoBERT tests translation-augmented Vietnamese training, and that the three published transformer checkpoints have unknown training overlap with the replacement split.

## Suggested CV bullet

Built a Streamlit dashboard for point-in-time retrieval and article-level citations across 33,178 financial news stories. Audited and rebuilt a reproducible English–Vietnamese sentiment benchmark over 4,800 conflict-free paired examples (catching and excluding a corrupted 10k-row slice), with per-class error analysis and evaluation of three transformer checkpoints.
