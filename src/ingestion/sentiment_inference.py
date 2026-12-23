"""Apply FinBERT to new or edited article text and refresh ticker metadata."""
import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.ingestion.run_report import (
    PUBLISHED_MODEL, VN, append_history, finalize_report, format_markdown_summary, read_history, valid_prediction,
)
from src.ingestion.snapshot import RAW, ROOT, SNAPSHOT_PATH as OUTPUT, read_snapshot, write_json, write_snapshot

LOCAL_MODEL = ROOT / "model/finbert_fine_tuned"
REVISION = "5d87bdaec1c997dd8d8feb0750343191b06131af"


class InvalidPredictions(ValueError):
    pass


def prepare_pending(articles, previous, *, pending_out=None, edited_out=None):
    """Copy valid cached predictions and return keys whose text needs scoring."""
    pending = []
    for key, row in articles.items():
        old = previous.get(key, {})
        same_text = old.get("title") == row["title"] and old.get("summary") == row["summary"]
        if same_text and valid_prediction(old):
            for field in ("sentiment", "sentiment_score", "sentiment_model"):
                if field in old:
                    row[field] = old[field]
        else:
            pending.append(key)
            if edited_out is not None and key in previous and not same_text:
                edited_out.append(key)
    if pending_out is not None:
        pending_out.extend(pending)
    return pending


def _apply_predictions(articles, pending, classify, model_id):
    if not pending:
        return 0
    texts = [f"{articles[key]['title']}. {articles[key]['summary']}" for key in pending]
    predictions = list(classify(texts))
    if len(predictions) != len(pending):
        raise InvalidPredictions("Classifier returned the wrong number of predictions")
    normalized = []
    for prediction in predictions:
        label = prediction.get("label") if isinstance(prediction, dict) else None
        fields = {
            "sentiment": label.capitalize() if isinstance(label, str) else None,
            "sentiment_score": prediction.get("score") if isinstance(prediction, dict) else None,
            "sentiment_model": model_id,
        }
        if not valid_prediction(fields):
            raise InvalidPredictions("Classifier returned an invalid sentiment label or score")
        normalized.append(fields)
    for key, fields in zip(pending, normalized, strict=True):
        articles[key].update(fields)
    return len(pending)


def update(articles, previous, classify, model_id, *, pending_out=None, edited_out=None):
    pending = prepare_pending(articles, previous, pending_out=pending_out, edited_out=edited_out)
    return _apply_predictions(articles, pending, classify, model_id)


def _read_snapshot_ids(path):
    path = Path(path)
    ids = set()
    months = sorted(path.parent.glob(f"{path.stem}.????-??.json"))
    for file in [path, *months]:
        month = json.loads(file.read_text(encoding="utf-8"))
        if ids & month.keys():
            raise ValueError(f"Duplicate article IDs across snapshot files: {file}")
        ids.update(month.keys())
    return ids


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--published", action="store_true", help="Use the pinned public project checkpoint")
    parser.add_argument("--report", type=Path, default=None, help="Collection report JSON to finalize")
    parser.add_argument("--history", type=Path, default=None, help="JSONL history file to append report to")
    parser.add_argument("--github-summary", action="store_true", help="Append Markdown report to $GITHUB_STEP_SUMMARY")
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8")) if args.report and args.report.exists() else None
    model = PUBLISHED_MODEL if args.published else str(LOCAL_MODEL)
    model_id = f"{PUBLISHED_MODEL}@{REVISION}" if args.published else LOCAL_MODEL.name

    def classify(texts):
        import torch
        from transformers import pipeline
        on_gpu = torch.cuda.is_available()
        classifier = pipeline("text-classification", model=model,
                              revision=REVISION if args.published else None, device=0 if on_gpu else -1)
        # Group similar lengths so a long summary does not pad every short headline.
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        results = [None] * len(texts)
        for start in range(0, len(order), 256):
            batch = order[start:start + 256]
            scores = classifier([texts[i] for i in batch], batch_size=16, truncation=True, max_length=512)
            for index, score in zip(batch, scores, strict=True):
                results[index] = score
        return results

    inference_started_at = datetime.now(VN).isoformat()
    articles = {}
    raw_ids = processed_ids = None
    pending_ids = []
    edited_ids = []
    elapsed = 0.0
    cpu_elapsed = None
    failure_reason = None
    try:
        articles = read_snapshot(RAW)
        raw_ids = set(articles)
        previous = read_snapshot(OUTPUT) if OUTPUT.exists() else {}
        t0 = time.monotonic()
        cpu_start = time.process_time()
        try:
            # Release previous snapshot before importing PyTorch/loading FinBERT to reduce peak RAM.
            pending = prepare_pending(articles, previous, pending_out=pending_ids, edited_out=edited_ids)
            del previous
            count = _apply_predictions(articles, pending, classify, model_id)
        finally:
            elapsed = time.monotonic() - t0
            cpu_elapsed = time.process_time() - cpu_start
        write_snapshot(OUTPUT, articles)
        try:
            processed_ids = _read_snapshot_ids(OUTPUT)
        except ValueError:
            failure_reason = "snapshot_id_mismatch"
            raise
        if raw_ids != processed_ids:
            failure_reason = "snapshot_id_mismatch"
            raise ValueError("Raw and processed article IDs differ")
        print(f"Classified {count} articles; {len(articles)} IDs in the processed snapshot")
    except InvalidPredictions:
        failure_reason = "invalid_predictions"
        raise
    except Exception:
        failure_reason = failure_reason or "inference_failed"
        raise
    finally:
        if report is not None:
            prior_history = read_history(args.history) if args.history else []
            finalized = finalize_report(
                report, articles, pending_ids, inference_duration_s=elapsed, history=prior_history,
                raw_ids=raw_ids, processed_ids=processed_ids, edited_ids=edited_ids,
                inference_started_at=inference_started_at, failure_reason=failure_reason,
                model_checkpoint=model_id if args.published else None, inference_cpu_s=cpu_elapsed,
            )
            write_json(args.report, finalized)
            classification = finalized.get("classification", {})
            state = classification.get("state")
            if args.history and failure_reason is None and state in ("passed", "skipped"):
                append_history(args.history, finalized)
            summary_path = os.environ.get("GITHUB_STEP_SUMMARY") if args.github_summary else None
            if summary_path:
                with open(summary_path, "a", encoding="utf-8", newline="\n") as handle:
                    handle.write(format_markdown_summary(finalized) + "\n")
            if state == "failed" and failure_reason is None:
                raise ValueError(f"Classification validation failed: {classification['reason']}")


if __name__ == "__main__":
    main()
