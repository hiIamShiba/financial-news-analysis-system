"""Validate benchmark inputs and summarize the paired sentiment test set."""

from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import fmean, median


LABELS = ("negative", "neutral", "positive")
LANGUAGES = ("en", "vi")
METRIC_DEFINITIONS = {
    "accuracy": "Fraction of test examples with the correct label.",
    "per_class": (
        "Precision is TP / (TP + FP), recall is TP / (TP + FN), and F1 is their "
        "harmonic mean. A zero denominator produces 0. Support is the gold count."
    ),
    "macro_f1": "Arithmetic mean of F1 over negative, neutral, and positive.",
    "latency_ms": (
        "Mean, median, and nearest-rank 95th percentile of the predictor's "
        "per-example times. See the timing method and batch size for each result."
    ),
    "representative_errors": (
        "First misclassified example by pair ID for each observed "
        "gold-to-predicted label direction."
    ),
}


def _jsonl(path: Path):
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            location = f"{path}:{line_number}"
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{location}: invalid JSON: {exc.msg}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{location}: expected an object")
            yield location, row


def _pair_key(row: dict, location: str) -> tuple[str, str]:
    pair_id = row.get("pair_id")
    language = row.get("language")
    if not isinstance(pair_id, str) or not pair_id.strip() or language not in LANGUAGES:
        raise ValueError(f"{location}: invalid pair ID or language")
    return pair_id, language


def _read_test_rows(path: Path) -> dict:
    rows = {}
    seen = set()
    for location, row in _jsonl(path):
        key = _pair_key(row, location)
        if key in seen:
            raise ValueError(f"{location}: duplicate split row for {key}")
        seen.add(key)
        if row.get("split") not in ("train", "validation", "test"):
            raise ValueError(f"{location}: invalid split")
        if row.get("label") not in LABELS:
            raise ValueError(f"{location}: invalid gold label")
        if not isinstance(row.get("text"), str) or not row["text"].strip():
            raise ValueError(f"{location}: missing text")
        if row["split"] == "test":
            rows[key] = row
    if not rows:
        raise ValueError(f"{path}: no test rows")
    return rows


def _read_metadata(path: Path, expected_groups: set[tuple[str, str]]) -> dict:
    metadata = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(metadata, list):
        raise ValueError(f"{path}: expected a list of model metadata objects")
    groups = {}
    for row in metadata:
        if not isinstance(row, dict):
            raise ValueError(f"{path}: expected a model metadata object")
        model = row.get("model")
        language = row.get("language")
        if not isinstance(model, str) or not model.strip() or language not in LANGUAGES:
            raise ValueError(f"{path}: invalid model or language")
        group = model, language
        if group in groups:
            raise ValueError(f"{path}: duplicate model metadata for {group}")
        for field in ("revision", "hardware", "timing_method", "training_overlap_status"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"{path}: missing {field} for {group}")
        if type(row.get("batch_size")) is not int or row["batch_size"] < 1:
            raise ValueError(f"{path}: invalid batch size for {group}")
        if not isinstance(row.get("held_out_eligible"), bool):
            raise ValueError(f"{path}: invalid held-out eligibility for {group}")
        groups[group] = row
    missing = expected_groups - groups.keys()
    extra = groups.keys() - expected_groups
    if missing or extra:
        raise ValueError(
            f"{path}: model metadata mismatch (missing {sorted(missing)}, extra {sorted(extra)})"
        )
    return groups


def _read_predictions(paths: list[Path], test_rows: dict, metadata: dict) -> dict:
    grouped = defaultdict(dict)
    for path in paths:
        for location, row in _jsonl(path):
            pair_id, language = key = _pair_key(row, location)
            model = row.get("model")
            if not isinstance(model, str) or (model, language) not in metadata:
                raise ValueError(f"{location}: unexpected model or language")
            if key not in test_rows:
                raise ValueError(f"{location}: unexpected prediction for non-test key {key}")
            predictions = grouped[model, language]
            if pair_id in predictions:
                raise ValueError(f"{location}: duplicate prediction for {(model, *key)}")
            if row.get("predicted_label") not in LABELS:
                raise ValueError(f"{location}: invalid predicted label")
            latency = row.get("latency_ms")
            if type(latency) not in (float, int) or not math.isfinite(latency) or latency < 0:
                raise ValueError(f"{location}: invalid or missing latency_ms")
            predictions[pair_id] = row
    return grouped


def _measure(gold: dict, predictions: dict) -> dict:
    confusion = {label: dict.fromkeys(LABELS, 0) for label in LABELS}
    errors = {}
    for pair_id in sorted(gold):
        row = gold[pair_id]
        label = row["label"]
        predicted = predictions[pair_id]["predicted_label"]
        confusion[label][predicted] += 1
        if label != predicted and (label, predicted) not in errors:
            errors[label, predicted] = {
                "pair_id": pair_id,
                "text": row["text"],
                "gold_label": label,
                "predicted_label": predicted,
            }

    per_class = {}
    for label in LABELS:
        true_positives = confusion[label][label]
        support = sum(confusion[label].values())
        predicted_count = sum(counts[label] for counts in confusion.values())
        f1_denominator = support + predicted_count
        per_class[label] = {
            "precision": true_positives / predicted_count if predicted_count else 0.0,
            "recall": true_positives / support if support else 0.0,
            "f1": 2 * true_positives / f1_denominator if f1_denominator else 0.0,
            "support": support,
            "predicted_count": predicted_count,
        }

    latencies = sorted(row["latency_ms"] for row in predictions.values())
    return {
        "sample_count": len(gold),
        "accuracy": sum(confusion[label][label] for label in LABELS) / len(gold),
        "macro_f1": fmean(scores["f1"] for scores in per_class.values()),
        "per_class": per_class,
        "confusion": confusion,
        "latency_ms": {
            "mean": fmean(latencies),
            "median": median(latencies),
            "p95": latencies[math.ceil(0.95 * len(latencies)) - 1],
        },
        "errors": [errors[key] for key in sorted(errors)],
    }


def build_report(
    split_path: Path,
    manifest_path: Path,
    prediction_paths: list[Path],
    metadata_path: Path,
    expected_groups: set[tuple[str, str]],
) -> dict:
    """Join every requested model's predictions to all test rows in its language."""
    if not expected_groups:
        raise ValueError("expected at least one model and language")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"{manifest_path}: expected a split manifest object")
    test_rows = _read_test_rows(split_path)
    metadata = _read_metadata(metadata_path, expected_groups)
    predictions = _read_predictions(prediction_paths, test_rows, metadata)
    gold_by_language = defaultdict(dict)
    for (pair_id, language), row in test_rows.items():
        gold_by_language[language][pair_id] = row

    results = []
    for group in sorted(expected_groups, key=lambda group: (group[1], group[0])):
        model, language = group
        gold = gold_by_language[language]
        if not gold:
            raise ValueError(f"no test rows for {model}/{language}")
        missing = gold.keys() - predictions[group].keys()
        if missing:
            examples = ", ".join(sorted(missing)[:5])
            raise ValueError(f"missing {len(missing)} predictions for {model}/{language}: {examples}")

        model_metadata = metadata[group]
        known_disjoint = model_metadata["training_overlap_status"] == "excluded_by_design"
        held_out_eligible = model_metadata["held_out_eligible"] and known_disjoint
        model_result = {
            **model_metadata,
            "held_out_eligible": held_out_eligible,
            "result_type": "held-out" if held_out_eligible else "diagnostic",
        }
        if not known_disjoint and model_metadata["held_out_eligible"]:
            model_result["eligibility_reason"] = "Training overlap was not established as excluded."
        results.append({**model_result, **_measure(gold, predictions[group])})

    return {
        "schema_version": 1,
        "dataset": manifest,
        "split": "test",
        "labels": list(LABELS),
        "metric_definitions": METRIC_DEFINITIONS,
        "test_samples": {
            language: {
                "count": len(rows),
                "label_counts": {
                    label: sum(row["label"] == label for row in rows.values())
                    for label in LABELS
                },
            }
            for language, rows in sorted(gold_by_language.items())
        },
        "results": results,
    }
