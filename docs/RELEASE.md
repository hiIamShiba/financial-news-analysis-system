# Portfolio release verification

Verified on December 2, 2026, from a fresh worktree of integrated commit `3f1832e` using Python 3.10.11 on Windows. This document records the evidence behind the README and the suggested CV wording.

- [x] **Demo launch.** Started Streamlit from the checkout root using the demo runtime without credentials, a local Chroma index, or model weights in the checkout.
- [x] **Browser walkthrough.** Recorded AAPL on May 12, opened the cited article, selected May 11, and confirmed the later article disappeared. Opened the bilingual example and verified that it displayed the saved prediction text in both languages. [Recording](media/historical-replay.gif)
- [x] **Corpus size.** Counted 33,178 distinct article IDs and 14 tagged tickers in the processed snapshot.
- [x] **Benchmark reproduction.** Ran the full CPU evaluation with the pinned source files and checkpoints cached locally. All five model/language groups matched the committed dataset manifest, checkpoint or baseline revision, sample counts, confusion matrices, macro-F1, and accuracy. The regenerated dashboard example matched the tracked JSON. Timing varies by run. [Benchmark procedure](BENCHMARKS.md) · [Results](../evaluation/reporting/results.json)
- [x] **Offline regression suite.** Ran unittest discovery using the CI dependencies. The clean checkout skipped the optional cached-source test. The complete evaluation command separately verified the pinned source inputs.
- [x] **Evidence labels.** The README identifies translated Vietnamese, the replacement split, and the unknown training overlap for the three published checkpoints.

## Suggested CV bullet

Built a Streamlit dashboard for point-in-time retrieval and article-level citations across 33,178 financial news stories. Developed a reproducible English–Vietnamese sentiment benchmark over 9,838 paired examples, with duplicate checks, per-class error analysis, and evaluation of three transformer checkpoints.
