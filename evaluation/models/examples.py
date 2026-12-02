"""Export the English and Vietnamese predictions for one parallel test pair."""

import hashlib
import json
from pathlib import Path

from .runners import LABELS, _read_splits, decode_jsonl


def write_parallel_example(
    split_path: Path,
    prediction_dir: Path,
    output_path: Path,
    *,
    pair_id: str | None = None,
) -> None:
    """Save a test pair with the FinBERT and PhoBERT predictions from a run."""
    split_data = split_path.read_bytes()
    split_hash = hashlib.sha256(split_data).hexdigest()
    test = {
        (row["pair_id"], row["language"]): row["text"]
        for row in _read_splits(split_data)
        if row["split"] == "test"
    }
    english = {identifier for identifier, language in test if language == "en"}
    vietnamese = {identifier for identifier, language in test if language == "vi"}
    paired_ids = english & vietnamese
    if pair_id is None:
        if not paired_ids:
            raise ValueError("No parallel test pairs are available")
        pair_id = min(paired_ids)
    if pair_id not in paired_ids:
        raise ValueError(f"{pair_id!r} is not a parallel test pair")

    metadata = json.loads((prediction_dir / "metadata.json").read_text(encoding="utf-8"))
    example = []
    for model, language in (("finbert", "en"), ("phobert", "vi")):
        entries = [
            row for row in metadata
            if row["model"] == model and row["language"] == language
        ]
        if len(entries) != 1:
            raise ValueError(f"Expected one metadata entry for {model}/{language}")
        entry = entries[0]
        revision = entry.get("revision")
        if not isinstance(revision, str) or not revision:
            raise ValueError(f"Expected a revision for {model}/{language}")
        if entry.get("split_sha256") != split_hash:
            raise ValueError(f"Split contents differ from the {model} prediction run")
        prediction_data = (prediction_dir / f"{model}.jsonl").read_bytes()
        if entry.get("prediction_sha256") != hashlib.sha256(prediction_data).hexdigest():
            raise ValueError(f"Prediction file differs from the {model} run metadata")
        predictions = [
            row["predicted_label"]
            for row in decode_jsonl(prediction_data)
            if (row["pair_id"], row["language"], row["model"]) == (pair_id, language, model)
        ]
        if len(predictions) != 1 or predictions[0] not in LABELS:
            raise ValueError(f"Expected one valid {model} prediction for {pair_id}/{language}")
        example.append({
            "language": language,
            "text": test[(pair_id, language)],
            "model": model,
            "revision": revision,
            "predicted_label": predictions[0],
        })

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(example, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
