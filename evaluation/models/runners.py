"""Train the bilingual baseline and run frozen sentiment classifiers."""

import hashlib
import json
import os
import platform
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

MODEL_LANGUAGES = {
    "tfidf": ("en", "vi"),
    "finbert": ("en",),
    "roberta": ("en",),
    "phobert": ("vi",),
}
CHECKPOINTS = {
    "finbert": (
        "PhongTuThe/finbert-financial-sentiment",
        "5d87bdaec1c997dd8d8feb0750343191b06131af",
    ),
    "roberta": (
        "PhongTuThe/roberta-financial-sentiment",
        "9e2d5d97c89a0e4d3bd8aedfcef436f4dafbbcef",
    ),
    "phobert": (
        "PhongTuThe/phobert-financial-sentiment",
        "6b5b71c511d5e6de7ba9d9ca1b153b403ff46f8d",
    ),
}
LABELS = frozenset({"negative", "neutral", "positive"})
MAX_LENGTH = 256
TIMING_METHOD = (
    "perf_counter wall-clock for each batch after one untimed warm-up batch. "
    "Includes preprocessing, inference, and label decoding. CUDA is synchronized "
    "before and after prediction. Each row records elapsed batch milliseconds "
    "divided by the actual batch size. Excludes fitting, model loading, and file I/O."
)


def decode_jsonl(data: bytes) -> list[dict]:
    return [json.loads(line) for line in data.decode("utf-8").split("\n") if line.strip()]


def _read_splits(data: bytes) -> list[dict]:
    rows = decode_jsonl(data)
    pair_splits = {}
    observed = set()
    for row in rows:
        pair_id, language = row["pair_id"], row["language"]
        split, text, label = row["split"], row["text"], row["label"]
        if (
            not isinstance(pair_id, str) or not pair_id
            or language not in {"en", "vi"}
            or split not in {"train", "validation", "test"}
            or not isinstance(text, str) or not text.strip()
            or label not in LABELS
        ):
            raise ValueError(f"Invalid split row: {row!r}")
        if (pair_id, language) in observed:
            raise ValueError(f"Duplicate split row: {pair_id}/{language}")
        observed.add((pair_id, language))
        if pair_splits.setdefault(pair_id, split) != split:
            raise ValueError(f"Pair {pair_id} crosses splits")
    return rows


def _text_key(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _fit_tfidf(language: str, training: list[dict], test: list[dict]) -> tuple:
    if {row["label"] for row in training} != LABELS:
        raise ValueError(f"TF-IDF needs all three training labels for {language}")
    training_text = {_text_key(row["text"]) for row in training}
    if any(_text_key(row["text"]) in training_text for row in test):
        raise ValueError(f"TF-IDF train/test text overlap for {language}")

    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline

    vectorizer_params = {"ngram_range": (1, 2), "max_features": 10000, "sublinear_tf": True}
    classifier_params = {"class_weight": "balanced", "max_iter": 1000, "random_state": 42}
    model = make_pipeline(
        TfidfVectorizer(**vectorizer_params),
        LogisticRegression(**classifier_params),
    )
    examples = [(row["pair_id"], row["text"], row["label"]) for row in training]
    model.fit([text for _, text, _ in examples], [label for _, _, label in examples])
    sklearn_version = version("scikit-learn")
    fit_info = json.dumps(
        [language, sklearn_version, vectorizer_params, classifier_params, examples],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    details = {
        "revision": "sha256:" + hashlib.sha256(fit_info.encode("utf-8")).hexdigest(),
        "hardware": _cpu_hardware(),
        "device": "cpu",
        "held_out_eligible": True,
        "training_overlap_status": "excluded_by_design",
        "eligibility_reason": (
            "Fitted only to this language's designated training rows. Train/test "
            "pair IDs and normalized texts are disjoint."
        ),
        "training_count": len(training),
        "vectorizer": vectorizer_params,
        "classifier": classifier_params,
        "runtime_versions": {"scikit-learn": sklearn_version},
    }
    return model.predict, details


def _cpu_hardware() -> str:
    return f"CPU ({platform.processor() or platform.machine()}, {os.cpu_count()} logical CPUs)"


def _local_revision(path: Path) -> str:
    if not path.is_dir():
        raise ValueError(f"Checkpoint directory does not exist: {path}")
    fingerprint = hashlib.sha256()
    for file in sorted(path.iterdir()):
        if not file.is_file():
            continue
        digest = hashlib.sha256()
        with file.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        fingerprint.update(file.name.encode("utf-8") + b"\0" + digest.digest())
    return "sha256:" + fingerprint.hexdigest()


def _sentiment_labels(id2label: dict) -> dict:
    labels = {int(index): str(label).strip().lower() for index, label in id2label.items()}
    if set(labels) != {0, 1, 2} or set(labels.values()) != LABELS:
        raise ValueError(f"Checkpoint needs an explicit three-class sentiment mapping: {id2label}")
    return labels


def _load_training_manifest(
    repository: str, revision: str, local_files_only: bool, path: Path | None
) -> dict | None:
    if path is not None:
        manifest_file = path / "training_manifest.json"
        if not manifest_file.is_file():
            return None
        return json.loads(manifest_file.read_text(encoding="utf-8"))
    try:
        from huggingface_hub import hf_hub_download

        downloaded = hf_hub_download(
            repo_id=repository,
            filename="training_manifest.json",
            revision=revision,
            local_files_only=local_files_only,
        )
        return json.loads(Path(downloaded).read_text(encoding="utf-8"))
    except Exception as exc:
        import sys
        print(
            f"Warning: could not load training_manifest.json for {repository}@{revision}: {type(exc).__name__}",
            file=sys.stderr,
        )
        return None


def _held_out_eligibility(
    manifest: dict | None, name: str, language: str, split_hash: str
) -> dict:
    if (
        isinstance(manifest, dict)
        and manifest.get("model") == name
        and manifest.get("language") == language
        and manifest.get("split_sha256") == split_hash
        and manifest.get("trained_splits") == ["train"]
        and manifest.get("selection_splits") == ["validation"]
        and "test" in (manifest.get("held_out_splits") or [])
    ):
        result = {
            "held_out_eligible": True,
            "training_overlap_status": "excluded_by_design",
            "eligibility_reason": (
                f"Verified via training_manifest.json: trained on train ({manifest.get('train_count')}) "
                f"and selected on validation ({manifest.get('validation_count')}) for split "
                f"{split_hash[:12]}; test split was never loaded during training."
            ),
        }
        if manifest.get("base_model"):
            result["base_model"] = manifest["base_model"]
        return result
    return {
        "held_out_eligible": False,
        "training_overlap_status": "unknown",
        "eligibility_reason": (
            "The checkpoint's original training and model-selection examples are "
            "unavailable, so overlap with the replacement test split is unverified."
        ),
    }


def _load_transformer(name: str, device_name: str, local_files_only: bool, path: Path | None,
                      *, max_length: int = MAX_LENGTH) -> tuple:
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    device = torch.device(device_name)
    if device.type not in {"cpu", "cuda"}:
        raise ValueError(f"Unsupported inference device: {device}")
    if device.type == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA requested but unavailable")

    repository, revision = CHECKPOINTS[name]
    source = repository
    options = {"local_files_only": local_files_only, "revision": revision}
    if path is not None:
        source = str(path)
        revision = _local_revision(path)
        options = {"local_files_only": True}

    tokenizer = AutoTokenizer.from_pretrained(source, use_fast=name != "phobert", **options)
    model, loading_info = AutoModelForSequenceClassification.from_pretrained(
        source, use_safetensors=True, output_loading_info=True, **options
    )
    if any(loading_info.get(key) for key in ("missing_keys", "mismatched_keys", "error_msgs")):
        raise ValueError(f"Incomplete classification checkpoint: {name}: {loading_info}")
    model.to(device).eval()
    labels = _sentiment_labels(model.config.id2label)
    segment = None
    if name == "phobert":
        from pyvi import ViTokenizer

        segment = ViTokenizer.tokenize

    def predict(texts: list[str]) -> list[str]:
        if segment is not None:
            texts = [segment(text) for text in texts]
        encoded = tokenizer(
            texts, padding=True, truncation=True, max_length=max_length, return_tensors="pt"
        ).to(device)
        with torch.inference_mode():
            indices = model(**encoded).logits.argmax(dim=-1).tolist()
        return [labels[index] for index in indices]

    hardware = torch.cuda.get_device_name(device) if device.type == "cuda" else _cpu_hardware()
    runtime_versions = {package: version(package) for package in ("torch", "transformers")}
    if segment is not None:
        runtime_versions["pyvi"] = version("pyvi")
    manifest = _load_training_manifest(repository, revision, local_files_only, path)
    details = {
        "repository": repository if path is None else None,
        "revision": revision,
        "hardware": hardware,
        "device": str(device),
        "held_out_eligible": False,
        "training_overlap_status": "unknown",
        "eligibility_reason": (
            "The checkpoint's original training and model-selection examples are "
            "unavailable, so overlap with the replacement test split is unverified."
        ),
        "_training_manifest": manifest,
        "id2label": labels,
        "max_length": max_length,
        "word_segmentation": "pyvi.ViTokenizer.tokenize" if segment is not None else None,
        "runtime_versions": runtime_versions,
        "torch_num_threads": torch.get_num_threads(),
    }

    def synchronize() -> None:
        if device.type == "cuda":
            torch.cuda.synchronize(device)

    return predict, details, synchronize


def _predict_test(
    name: str,
    test: list[dict],
    batch_size: int,
    predict: Callable[[list[str]], Sequence[str]],
    synchronize: Callable[[], None] | None = None,
) -> list[dict]:
    predict([row["text"] for row in test[:batch_size]])
    results = []
    for start in range(0, len(test), batch_size):
        batch = test[start:start + batch_size]
        texts = [row["text"] for row in batch]
        if synchronize is not None:
            synchronize()
        start_time = perf_counter()
        labels = list(predict(texts))
        if synchronize is not None:
            synchronize()
        latency_ms = (perf_counter() - start_time) * 1000 / len(batch)
        if len(labels) != len(batch) or any(label not in LABELS for label in labels):
            raise ValueError(f"Invalid prediction batch for {name}: {labels}")
        results.extend(
            {
                "pair_id": row["pair_id"],
                "language": row["language"],
                "model": name,
                "predicted_label": label,
                "latency_ms": latency_ms,
            }
            for row, label in zip(batch, labels)
        )
    return results


def run_predictions(
    split_path: Path,
    output_dir: Path,
    *,
    models: Sequence[str] | None = None,
    batch_size: int = 16,
    device: str = "cpu",
    local_files_only: bool = False,
    checkpoint_paths: Mapping[str, Path] | None = None,
) -> tuple[list[Path], Path]:
    """Write per-model test predictions and run metadata. Paths identify this run's files."""
    names = tuple(MODEL_LANGUAGES) if models is None else tuple(models)
    if not names or set(names) - MODEL_LANGUAGES.keys() or len(names) != len(set(names)):
        raise ValueError(f"Select distinct model names from {', '.join(MODEL_LANGUAGES)}")
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    paths = {} if checkpoint_paths is None else checkpoint_paths
    if set(paths) - CHECKPOINTS.keys():
        raise ValueError("Checkpoint paths are only supported for transformer models")

    split_data = split_path.read_bytes()
    rows = _read_splits(split_data)
    split_hash = hashlib.sha256(split_data).hexdigest()
    test_by_language = {
        language: sorted(
            (row for row in rows if row["language"] == language and row["split"] == "test"),
            key=lambda row: row["pair_id"],
        )
        for language in ("en", "vi")
    }
    required_languages = {language for name in names for language in MODEL_LANGUAGES[name]}
    if any(not test_by_language[language] for language in required_languages):
        raise ValueError("Selected models require at least one test row in each supported language")

    outputs = {}
    metadata = []
    for name in names:
        predictions = []
        model_metadata = []
        for language in MODEL_LANGUAGES[name]:
            test = test_by_language[language]
            if name == "tfidf":
                train = sorted(
                    (row for row in rows if row["language"] == language and row["split"] == "train"),
                    key=lambda row: row["pair_id"],
                )
                predict, details = _fit_tfidf(language, train, test)
                synchronize = None
            else:
                predict, details, synchronize = _load_transformer(
                    name, device, local_files_only, paths.get(name)
                )
                details = dict(details)
                training_manifest = details.pop("_training_manifest", None)
                if training_manifest is not None:
                    details.update(_held_out_eligibility(training_manifest, name, language, split_hash))
            predictions.extend(_predict_test(name, test, batch_size, predict, synchronize))
            model_metadata.append({
                "model": name,
                "language": language,
                "batch_size": batch_size,
                "timing_method": TIMING_METHOD,
                "split_sha256": split_hash,
                **details,
            })
        data = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in predictions)
        output_bytes = data.encode("utf-8")
        outputs[output_dir / f"{name}.jsonl"] = output_bytes
        prediction_hash = hashlib.sha256(output_bytes).hexdigest()
        metadata.extend(
            {**entry, "prediction_sha256": prediction_hash} for entry in model_metadata
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    for path, output_bytes in outputs.items():
        path.write_bytes(output_bytes)
    metadata_path = output_dir / "metadata.json"
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return list(outputs), metadata_path
