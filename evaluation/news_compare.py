"""Compare the pinned English classifiers on human-labeled Finnhub article–ticker pairs."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from evaluation.models.runners import TIMING_METHOD, _load_transformer, _predict_test
from evaluation.news_sample import DATA, FIELDS, ROOT, fingerprint
from evaluation.reporting import LABELS, _measure
from src.ingestion.snapshot import write_json


def load_sample(labels, manifest):
    with labels.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if set(reader.fieldnames or ()) != set(FIELDS) or len(reader.fieldnames) != len(FIELDS):
            raise ValueError("Expected the original labels.csv column names")
        rows = list(reader)
    if len(rows) != manifest["pairs"] or fingerprint(rows) != manifest["sample_sha256"]:
        raise ValueError("Sample changed. Keep every frozen pair and its original source fields.")
    return sorted(rows, key=lambda row: row["pair_id"])


def annotations(rows):
    gold = {}
    counts = Counter()
    for row in rows:
        key = row["pair_id"]
        relevance = (row["relevance"] or "").strip().lower()
        label = (row["sentiment"] or "").strip().lower()
        if relevance == "irrelevant" and not label:
            counts["irrelevant"] += 1
        elif relevance == "relevant" and label == "unclear":
            counts["unclear"] += 1
        elif relevance == "relevant" and label in LABELS:
            counts["scored"] += 1
            gold[key] = {"label": label, "text": article_text(row)}
        else:
            raise ValueError(f"{key}: incomplete or invalid annotation. Use relevant + sentiment, "
                             "or irrelevant + blank sentiment.")
    return gold, {k: {"count": counts[k], "share": counts[k] / len(rows)}
                  for k in ("scored", "unclear", "irrelevant")}


def article_text(row):
    return f"{row['title']}. {row['summary']}"


def infer(rows, name):
    articles = {row["article_id"]: article_text(row) for row in rows}
    batch_rows = [dict(pair_id=key, language="en", text=articles[key])
                  for key in sorted(articles, key=lambda key: (len(articles[key]), key))]
    predict, details, sync = _load_transformer(name, "cpu", True, None, max_length=512)
    predictions = _predict_test(name, batch_rows, 16, predict, sync)
    metadata = {key: details[key] for key in ("repository", "revision", "hardware", "runtime_versions",
                                              "torch_num_threads", "max_length")}
    return {p["pair_id"]: p for p in predictions}, metadata


def compare(rows, gold, article_predictions):
    result = {}
    for group, members in [
        ("overall", rows),
        ("single_company", [r for r in rows if int(r["ticker_count"]) == 1]),
        ("multi_company", [r for r in rows if int(r["ticker_count"]) > 1]),
    ]:
        predictions = {r["pair_id"]: article_predictions[r["article_id"]]
                       for r in members if r["pair_id"] in gold}
        if predictions:
            metrics = _measure({key: gold[key] for key in predictions}, predictions)
            del metrics["latency_ms"]  # Timing is measured once per article, independently of labels.
            metrics["negative_recall"] = (metrics["per_class"]["negative"]["recall"]
                                          if metrics["per_class"]["negative"]["support"] else None)
            result[group] = metrics
        else:
            result[group] = {"sample_count": 0, "macro_f1": None, "negative_recall": None}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels", type=Path, default=DATA / "labels.csv")
    parser.add_argument("--manifest", type=Path, default=DATA / "manifest.json")
    parser.add_argument("--output", type=Path, default=ROOT / "build/news-comparison")
    parser.add_argument("--predict-only", action="store_true", help="Exercise inference before labeling")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    try:
        rows = load_sample(args.labels, manifest)
        gold, coverage = ({}, {}) if args.predict_only else annotations(rows)
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    report = dict(sample=manifest, timing_method=TIMING_METHOD, batch_size=16, models={})
    if not args.predict_only:
        report["annotation_coverage"] = coverage
    for model in ("finbert", "roberta"):
        predictions, metadata = infer(rows, model)
        elapsed = sum(p["latency_ms"] for p in predictions.values())
        result = dict(**metadata, article_count=len(predictions), cpu_inference_seconds=elapsed / 1000,
                      mean_ms_per_article=elapsed / len(predictions),
                      article_predictions={key: p["predicted_label"] for key, p in predictions.items()})
        if not args.predict_only:
            result["metrics"] = compare(rows, gold, predictions)
        report["models"][model] = result
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / ("predictions.json" if args.predict_only else "report.json")
    write_json(path, report, indent=2)
    print(path)
    if not args.predict_only:
        for name, model in report["models"].items():
            print(name, {k: model["metrics"]["overall"][k] for k in ("macro_f1", "negative_recall")},
                  f"{model['mean_ms_per_article']:.2f} ms/article")


if __name__ == "__main__":
    main()
