"""Train leak-free FinBERT, RoBERTa, and PhoBERT checkpoints on the aligned ttphong split."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from evaluation.data.prepare import prepare_dataset
from evaluation.models.runners import MAX_LENGTH, _read_splits, _text_key

LABEL_ORDER = ("negative", "neutral", "positive")
LABEL2ID = {label: index for index, label in enumerate(LABEL_ORDER)}
ID2LABEL = {index: label for index, label in enumerate(LABEL_ORDER)}

MODEL_SPECS = {
    "finbert": {
        "base_model": "yiyanghkust/finbert-pretrain",
        "language": "en",
        "repo_suffix": "finbert-financial-sentiment",
        "use_fast_tokenizer": True,
        "word_segmentation": None,
        "description": (
            "FinBERT initialized from financial-domain pretraining only "
            "(`yiyanghkust/finbert-pretrain`, without prior Financial PhraseBank sentiment "
            "fine-tuning) and fine-tuned on the English training split."
        ),
    },
    "roberta": {
        "base_model": "roberta-base",
        "language": "en",
        "repo_suffix": "roberta-financial-sentiment",
        "use_fast_tokenizer": True,
        "word_segmentation": None,
        "description": (
            "RoBERTa-base initialized from `roberta-base` and fine-tuned on the English "
            "training split."
        ),
    },
    "phobert": {
        "base_model": "vinai/phobert-base",
        "language": "vi",
        "repo_suffix": "phobert-financial-sentiment",
        "use_fast_tokenizer": False,
        "word_segmentation": "pyvi.ViTokenizer.tokenize",
        "description": (
            "PhoBERT-base initialized from `vinai/phobert-base` and fine-tuned on the "
            "LLM-translated Vietnamese training split (word-segmented with `pyvi.ViTokenizer`) "
            "to evaluate translation-augmented Vietnamese sentiment modeling."
        ),
    },
}


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    path.write_text(text, encoding="utf-8")


def _dataset_card(repo_id: str, manifest: dict) -> str:
    counts = manifest["split_counts"]
    total_pairs = sum(sum(split_counts.values()) for split_counts in counts.values())
    return f"""---
license: mit
task_categories:
  - text-classification
language:
  - en
  - vi
pretty_name: Bilingual Financial Sentiment (Aligned EN-VI Splits)
configs:
  - config_name: default
    data_files:
      - split: train
        path: data/train.jsonl
      - split: validation
        path: data/validation.jsonl
      - split: test
        path: data/test.jsonl
---

# Bilingual Financial Sentiment (`{repo_id}`)

Leak-free paired English–Vietnamese financial sentiment splits derived from the exact-aligned 5,842-row Financial Sentiment block (Financial PhraseBank and FiQA headlines) in `finance-sentiment/financial-phrase-sentiment` (`raw/ttphong`, revision `{manifest["revision"]}`).

## Split construction

- **Deduplication & conflict removal:** Connected components over Unicode NFKC-normalized, casefolded, whitespace-collapsed text in either language. Removes {manifest["discarded_pair_counts"]["conflicting_pairs"]} label-conflicting pairs and {manifest["discarded_pair_counts"]["duplicate_pairs"]} duplicate pairs, retaining **{total_pairs:,} conflict-free pairs**.
- **Pair-level stratification (`seed={manifest["seed"]}`):** Every English sentence and its Vietnamese translation stay in the same partition.
- **Language origin:** English rows are published financial sentences; Vietnamese rows are LLM translations used to evaluate translation-augmented Vietnamese sentiment modeling.

| Split | Negative | Neutral | Positive | Pairs | Rows (EN + VI) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Train | {counts["train"]["negative"]} | {counts["train"]["neutral"]} | {counts["train"]["positive"]} | {sum(counts["train"].values())} | {2 * sum(counts["train"].values())} |
| Validation | {counts["validation"]["negative"]} | {counts["validation"]["neutral"]} | {counts["validation"]["positive"]} | {sum(counts["validation"].values())} | {2 * sum(counts["validation"].values())} |
| Test | {counts["test"]["negative"]} | {counts["test"]["neutral"]} | {counts["test"]["positive"]} | {sum(counts["test"].values())} | {2 * sum(counts["test"].values())} |

Exact `splits.jsonl` SHA-256: `{manifest["rows_sha256"]}`.
"""


def _model_card(repo_id: str, manifest: dict) -> str:
    val = manifest["validation_metrics"]
    seg = manifest["word_segmentation"] or "None"
    return f"""---
license: mit
base_model: {manifest["base_model"]}
language:
  - {manifest["language"]}
tags:
  - financial-sentiment
  - text-classification
datasets:
  - {manifest["dataset_repo"]}
---

# {repo_id}

{MODEL_SPECS[manifest["model"]]["description"]}

## Provenance & Leakage Control

- **Base model:** `{manifest["base_model"]}`
- **Dataset:** `{manifest["dataset_repo"]}` (revision `{manifest["dataset_revision"]}`)
- **Split SHA-256:** `{manifest["split_sha256"]}`
- **Training split:** `train` only ({manifest["train_count"]} examples)
- **Model selection split:** `validation` only ({manifest["validation_count"]} examples; best checkpoint selected by validation macro-F1)
- **Held-out test split:** `test` (never loaded during training or model selection)
- **Word segmentation:** `{seg}`
- **Label mapping:** `0: negative`, `1: neutral`, `2: positive`

## Validation Metrics (Best Checkpoint)

| Metric | Value |
| --- | ---: |
| Validation Macro-F1 | {val["eval_macro_f1"]:.4f} |
| Validation Accuracy | {val["eval_accuracy"]:.4f} |
| Validation Loss | {val["eval_loss"]:.4f} |

See `training_manifest.json` in this repository for exact hyperparameters and split hashes.
"""


def _publish_dataset(
    api,
    namespace: str,
    split_path: Path,
    manifest_path: Path,
    staging_dir: Path,
) -> tuple[str, str]:
    repo_id = f"{namespace}/bilingual-financial-sentiment"
    rows = _read_splits(split_path.read_bytes())
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    staging_dir.mkdir(parents=True, exist_ok=True)
    for split_name in ("train", "validation", "test"):
        split_rows = [row for row in rows if row["split"] == split_name]
        _write_jsonl(staging_dir / "data" / f"{split_name}.jsonl", split_rows)
    (staging_dir / "splits.jsonl").write_bytes(split_path.read_bytes())
    (staging_dir / "split_manifest.json").write_bytes(manifest_path.read_bytes())
    (staging_dir / "README.md").write_text(_dataset_card(repo_id, manifest), encoding="utf-8")

    api.create_repo(repo_id=repo_id, repo_type="dataset", exist_ok=True)
    commit = api.upload_folder(
        folder_path=str(staging_dir),
        repo_id=repo_id,
        repo_type="dataset",
        commit_message="Upload leak-free aligned EN-VI financial sentiment splits (seed 42)",
    )
    return repo_id, commit.oid


def _train_one(
    name: str,
    rows: list[dict],
    split_sha256: str,
    output_dir: Path,
    *,
    seed: int,
    epochs: int,
    batch_size: int,
    learning_rate: float,
    dataset_repo: str,
    dataset_revision: str,
    namespace: str | None,
    push_to_hub: bool,
    api=None,
) -> dict:
    import numpy as np
    import torch
    import torch.nn as nn
    from sklearn.metrics import accuracy_score, f1_score
    from sklearn.utils.class_weight import compute_class_weight
    from transformers import (
        AutoModelForSequenceClassification,
        AutoTokenizer,
        DataCollatorWithPadding,
        EarlyStoppingCallback,
        Trainer,
        TrainingArguments,
        set_seed,
    )

    spec = MODEL_SPECS[name]
    language = spec["language"]
    train_rows = [row for row in rows if row["language"] == language and row["split"] == "train"]
    val_rows = [row for row in rows if row["language"] == language and row["split"] == "validation"]
    if not train_rows or not val_rows:
        raise ValueError(f"Missing train/validation rows for {name}/{language}")

    train_keys = {_text_key(row["text"]) for row in train_rows}
    if any(_text_key(row["text"]) in train_keys for row in val_rows):
        raise ValueError(f"Text overlap between train and validation for {name}/{language}")

    set_seed(seed)
    segment = None
    if spec["word_segmentation"] == "pyvi.ViTokenizer.tokenize":
        from pyvi import ViTokenizer

        segment = ViTokenizer.tokenize

    def prep_text(text: str) -> str:
        return segment(text) if segment is not None else text

    tokenizer = AutoTokenizer.from_pretrained(
        spec["base_model"], use_fast=spec["use_fast_tokenizer"]
    )
    train_texts = [prep_text(row["text"]) for row in train_rows]
    val_texts = [prep_text(row["text"]) for row in val_rows]
    train_labels = [LABEL2ID[row["label"]] for row in train_rows]
    val_labels = [LABEL2ID[row["label"]] for row in val_rows]

    train_enc = tokenizer(train_texts, truncation=True, max_length=MAX_LENGTH)
    val_enc = tokenizer(val_texts, truncation=True, max_length=MAX_LENGTH)

    class EncodedDataset(torch.utils.data.Dataset):
        def __init__(self, encodings: dict, labels: list[int]):
            self.encodings = encodings
            self.labels = labels

        def __len__(self) -> int:
            return len(self.labels)

        def __getitem__(self, idx: int) -> dict:
            item = {key: val[idx] for key, val in self.encodings.items()}
            item["labels"] = self.labels[idx]
            return item

    train_ds = EncodedDataset(train_enc, train_labels)
    val_ds = EncodedDataset(val_enc, val_labels)

    class_weights = compute_class_weight(
        class_weight="balanced",
        classes=np.arange(len(LABEL_ORDER)),
        y=np.array(train_labels),
    )
    weight_tensor = torch.tensor(class_weights, dtype=torch.float32)

    class WeightedTrainer(Trainer):
        def compute_loss(self, model, inputs, return_outputs=False, **kwargs):
            labels = inputs.pop("labels")
            outputs = model(**inputs)
            logits = outputs.logits
            loss_fct = nn.CrossEntropyLoss(weight=weight_tensor.to(logits.device))
            loss = loss_fct(logits.view(-1, model.config.num_labels), labels.view(-1))
            return (loss, outputs) if return_outputs else loss

    def compute_metrics(eval_pred):
        logits, labels = eval_pred
        preds = np.argmax(logits, axis=-1)
        return {
            "accuracy": float(accuracy_score(labels, preds)),
            "macro_f1": float(f1_score(labels, preds, average="macro")),
        }

    model = AutoModelForSequenceClassification.from_pretrained(
        spec["base_model"],
        num_labels=len(LABEL_ORDER),
        id2label=ID2LABEL,
        label2id=LABEL2ID,
    )

    work_dir = output_dir / "checkpoints" / name
    export_dir = output_dir / "export" / name
    use_fp16 = torch.cuda.is_available()
    training_args = TrainingArguments(
        output_dir=str(work_dir),
        learning_rate=learning_rate,
        weight_decay=0.01,
        warmup_ratio=0.1,
        lr_scheduler_type="cosine",
        per_device_train_batch_size=batch_size,
        per_device_eval_batch_size=max(32, batch_size),
        num_train_epochs=epochs,
        fp16=use_fp16,
        eval_strategy="epoch",
        save_strategy="epoch",
        save_total_limit=2,
        load_best_model_at_end=True,
        metric_for_best_model="macro_f1",
        greater_is_better=True,
        logging_strategy="epoch",
        seed=seed,
        data_seed=seed,
        report_to="none",
        dataloader_num_workers=0,
    )

    trainer = WeightedTrainer(
        model=model,
        args=training_args,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        processing_class=tokenizer,
        data_collator=DataCollatorWithPadding(tokenizer=tokenizer),
        compute_metrics=compute_metrics,
        callbacks=[EarlyStoppingCallback(early_stopping_patience=2)],
    )

    print(f"\n=== Training {name} ({language}) from {spec['base_model']} on {'CUDA' if use_fp16 else 'CPU'} ===")
    trainer.train()
    val_metrics = trainer.evaluate()
    print(
        f"[{name}] Best validation macro_f1={val_metrics['eval_macro_f1']:.4f}, "
        f"accuracy={val_metrics['eval_accuracy']:.4f}, loss={val_metrics['eval_loss']:.4f}"
    )

    export_dir.mkdir(parents=True, exist_ok=True)
    trainer.model.save_pretrained(export_dir, safe_serialization=True)
    tokenizer.save_pretrained(export_dir)

    repo_id = f"{namespace}/{spec['repo_suffix']}" if namespace else spec["repo_suffix"]
    training_manifest = {
        "schema_version": 1,
        "model": name,
        "language": language,
        "base_model": spec["base_model"],
        "dataset_repo": dataset_repo,
        "dataset_revision": dataset_revision,
        "split_sha256": split_sha256,
        "trained_splits": ["train"],
        "selection_splits": ["validation"],
        "held_out_splits": ["test"],
        "train_count": len(train_rows),
        "validation_count": len(val_rows),
        "seed": seed,
        "max_length": MAX_LENGTH,
        "word_segmentation": spec["word_segmentation"],
        "id2label": {str(k): v for k, v in ID2LABEL.items()},
        "hyperparameters": {
            "learning_rate": learning_rate,
            "weight_decay": 0.01,
            "warmup_ratio": 0.1,
            "lr_scheduler_type": "cosine",
            "batch_size": batch_size,
            "max_epochs": epochs,
            "early_stopping_patience": 2,
            "class_weight": "balanced",
            "fp16": use_fp16,
        },
        "validation_metrics": {
            "eval_macro_f1": float(val_metrics["eval_macro_f1"]),
            "eval_accuracy": float(val_metrics["eval_accuracy"]),
            "eval_loss": float(val_metrics["eval_loss"]),
        },
    }
    (export_dir / "training_manifest.json").write_text(
        json.dumps(training_manifest, indent=2) + "\n", encoding="utf-8"
    )
    (export_dir / "README.md").write_text(_model_card(repo_id, training_manifest), encoding="utf-8")

    revision = None
    if push_to_hub:
        api.create_repo(repo_id=repo_id, repo_type="model", exist_ok=True)
        commit = api.upload_folder(
            folder_path=str(export_dir),
            repo_id=repo_id,
            repo_type="model",
            commit_message=f"Upload leak-free {name} checkpoint trained on {dataset_repo} (seed {seed})",
        )
        revision = commit.oid
        print(f"[{name}] Pushed to https://huggingface.co/{repo_id} @ {revision}")

    if torch.cuda.is_available():
        del trainer, model
        torch.cuda.empty_cache()

    return {
        "model": name,
        "language": language,
        "base_model": spec["base_model"],
        "repository": repo_id if push_to_hub else None,
        "revision": revision,
        "export_dir": str(export_dir),
        "validation_metrics": training_manifest["validation_metrics"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("build/train_run"))
    parser.add_argument("--source-dir", type=Path, help="directory of verified local raw/ttphong inputs")
    parser.add_argument("--models", choices=tuple(MODEL_SPECS), nargs="+", default=list(MODEL_SPECS))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--learning-rate", type=float, default=2e-5)
    parser.add_argument("--push-to-hub", action="store_true")
    parser.add_argument("--namespace", help="Hugging Face username or org (defaults to logged-in user)")
    parser.add_argument("--skip-dataset-push", action="store_true")
    args = parser.parse_args(argv)
    if len(set(args.models)) != len(args.models):
        parser.error("Duplicate model names in --models are not allowed.")
    if args.epochs < 1:
        parser.error("--epochs must be positive.")
    if args.batch_size < 1:
        parser.error("--batch-size must be positive.")

    split_path, manifest_path = prepare_dataset(
        args.output_dir / "data", seed=args.seed, source_dir=args.source_dir
    )
    split_bytes = split_path.read_bytes()
    split_sha256 = hashlib.sha256(split_bytes).hexdigest()
    rows = _read_splits(split_bytes)

    api = None
    namespace = args.namespace
    dataset_repo = "local/bilingual-financial-sentiment"
    dataset_revision = split_sha256
    if args.push_to_hub:
        from huggingface_hub import HfApi

        api = HfApi()
        who = api.whoami()
        namespace = namespace or who["name"]
        print(f"Authenticated on Hugging Face as: {namespace}")
        if not args.skip_dataset_push:
            dataset_repo, dataset_revision = _publish_dataset(
                api, namespace, split_path, manifest_path, args.output_dir / "dataset_hub"
            )
            print(f"Published dataset: https://huggingface.co/datasets/{dataset_repo} @ {dataset_revision}")
        else:
            dataset_repo = f"{namespace}/bilingual-financial-sentiment"

    results = []
    for name in args.models:
        results.append(
            _train_one(
                name,
                rows,
                split_sha256,
                args.output_dir,
                seed=args.seed,
                epochs=args.epochs,
                batch_size=args.batch_size,
                learning_rate=args.learning_rate,
                dataset_repo=dataset_repo,
                dataset_revision=dataset_revision,
                namespace=namespace,
                push_to_hub=args.push_to_hub,
                api=api,
            )
        )

    summary = {
        "namespace": namespace,
        "dataset_repo": dataset_repo,
        "dataset_revision": dataset_revision,
        "split_sha256": split_sha256,
        "models": results,
    }
    summary_path = args.output_dir / "training_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"\nTraining summary written to {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
