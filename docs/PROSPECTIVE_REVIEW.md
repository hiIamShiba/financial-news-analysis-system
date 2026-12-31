# Phase 5.4 · Prospective ticker relevance evaluation

The [frozen protocol](RELEVANCE_FREEZE.md) governs this study. The freeze landed in `1c7182e` and direct capture in `ea69a01`. The push date alone does not start the study. The first successful capture recorded in the tracked history establishes the first full UTC day to include. Older snapshots have no reliable first-sweep provenance.

## Check the collection window

Run from the repository root with an up-to-date copy of the raw archive and collection history. The commands use local files only. No provider, index, model or service is required.

```sh
python -m evaluation.prospective_review status
```

- `awaiting_first_capture` means the local history lacks a completed capture with successful classification or a valid skip. Check the next scheduled snapshot for `direct_capture.version = 1`.
- `collecting` reports an inclusive UTC start and exclusive end. A run belongs to its UTC start day. For example, if capture first finishes on December 31 UTC, January 1–30 is the window, with preparation possible from January 31 UTC.
- `incomplete` means the closed window has missing run days. Check for stale local history, collection incidents or missing markers. Preserve the original dates. Do not substitute historical tags or silently restart the study.
- `ready` allows preparation. The next step also checks exact observed counts, first-text digests, tag consistency and population size.

## Freeze the population and separate the packets

```sh
python -m evaluation.prospective_review prepare
```

The coordinator directory defaults to `build/relevance-prospective/`. Use the same `--directory PATH` at every stage if storing reviews elsewhere. Keep a private backup outside disposable build outputs. Preparation refuses to replace an existing directory.

The sampler uses the pinned first observation and direct tags. It rejects inconsistent text or counts, ignores legacy and peer-only records, and excludes development IDs, duplicate URLs and normalized headlines. The earliest observed duplicate wins, breaking ties by ID. This deterministic check can miss syndicated rewrites and merge repeated headlines. Inspect the population for leakage before review. Document any issue without choosing replacements after viewing results.

The manifest fingerprints the eligible population and selected pairs. The first 400 distinct stories in frozen hash order supply every direct target. The sampler stops if fewer than 400 are eligible. Later ticker additions and recovery tags cannot enter the sample. All stages recheck the population against the manifest.

Give each reviewer only their own `snippet_a.csv` or `snippet_b.csv` and the [approved rules](../evaluation/data/news_2026-12-04/README.md#approved-policies--revision-1). Do not provide prior judgments, article evidence or model results. Import UTF-8 CSV fields as text, preserving IDs and source strings. Fill snippet relevance and sentiment, reviewer identifier, ISO review date and notes. Leave sentiment blank except for relevant rows. Distinct reviewer IDs are checked per pair. Independence and access separation require human coordination.

## Resolve disagreements before article investigation

```sh
python -m evaluation.prospective_review articles
```

Conflicts in relevance or sentiment generate a separate `adjudicate.csv` containing only disputed snippets. Complete that packet under the same rules and rerun the command. The workflow locks the two submissions and adjudications before creating `articles.csv`, which contains no prior judgments. Never edit the locked submissions after this step.

Review every selected pair, including apparent negatives. Record the source type, matching URL, evidence date when known, reviewer, date and a short rationale. Use `unknown` when access, version or evidence is inadequate. A missing mention in a partial excerpt does not establish irrelevance. Resolve disputed sources before scoring. The evidence is retrospective ground truth only. There is no secondary prediction stage.

## Score once

```sh
python -m evaluation.prospective_review score
```

The private `results/` directory contains `summary.md`, `report.json` and `decisions.csv`. Results include four policies, per-pair reasons, article-cluster intervals, missing evidence by publisher and candidate action, group coverage, evidence gaps and error IDs. Keep the scored data out of further tuning. The command refuses to overwrite results.

An inconclusive result means support or coverage is inadequate. A failed result misses a threshold. Even when both thresholds pass, the result remains pending owner and evidence-bias review. Review errors and evidence availability across publishers, groups and actions. No command enables production filtering.

For an offline rehearsal, run `python -m unittest discover -s tests -p test_prospective_review.py -v`. Fixtures exercise sampling, independent packets, conflicting judgments, locking and withholding. Their scores have no bearing on the release decision.
