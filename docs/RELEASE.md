# Portfolio release verification

> **Historical record.** This document captures the December 2, 2026 Streamlit/ChromaDB milestone prior to the Cloudflare Pages rewrite. For the current website and offline checks, follow the [quickstart](QUICKSTART.md) and [architecture guide](ARCHITECTURE.md).

Verified on December 2, 2026, from a fresh worktree of integrated commit `3f1832e` using Python 3.10.11 on Windows. This document records the evidence behind the README and the suggested CV wording.

- [x] **Demo launch.** Started Streamlit from the checkout root using the demo runtime without credentials, a local Chroma index, or model weights in the checkout.
- [x] **Browser walkthrough.** Recorded AAPL on May 12, opened the cited article, selected May 11, and confirmed the later article disappeared. Opened the bilingual example and verified that it displayed the saved prediction text in both languages. (The original Streamlit recording `media/historical-replay.gif` was retired with Streamlit.)
- [x] **Corpus size.** Counted 33,178 distinct article IDs and 14 tagged tickers in the processed snapshot.
- [x] **Benchmark reproduction.** Re-trained leak-free FinBERT (`yiyanghkust/finbert-pretrain`), RoBERTa (`roberta-base`), and PhoBERT (`vinai/phobert-base`) checkpoints on the aligned `raw/ttphong` train/val split (3,842 / 479 pairs) on RTX 3060, published the splits and models under `PhongTuThe/*` on Hugging Face, and ran two full CPU evaluations on the 479 held-out test pairs per language. Both runs verified `held-out` eligibility via `training_manifest.json` and matched all five confusion matrices, macro-F1 (TF-IDF 0.7230 EN / 0.7758 VI; FinBERT 0.7839; RoBERTa 0.8129; PhoBERT 0.8548), accuracy, and the regenerated dashboard example. [Benchmark procedure](BENCHMARKS.md) · [Results](../evaluation/reporting/results.json)
- [x] **Offline regression suite.** Ran unittest discovery using the CI dependencies. The complete evaluation command separately verified the pinned source inputs.
- [x] **Evidence labels.** All five benchmark runs are verified `held-out` (`excluded_by_design`); README distinguishes English news deployment from the translated-Vietnamese PhoBERT experiment.

## Suggested CV bullet

Built a point-in-time financial news dashboard and live LLM analysis pipeline over 33,178 FinBERT-labeled articles. Audited and rebuilt a leak-free 4,800-pair English–Vietnamese financial sentiment benchmark (excluding a corrupted 10k-row slice), fine-tuned and published FinBERT (0.784 held-out macro-F1), RoBERTa (0.813), and translated-Vietnamese PhoBERT (0.855) on Hugging Face, beating TF-IDF baselines by +6.1 to +9.0 macro-F1 points.
