"""Prepare the bilingual splits, run inference, and write a benchmark report."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from evaluation.reporting import build_report
from evaluation.reporting.markdown import render_markdown


def _checkpoint_paths(
    overrides: list[str], models: list[str], parser: argparse.ArgumentParser
) -> dict[str, Path]:
    checkpoints = {}
    for item in overrides:
        model, separator, path = item.partition("=")
        if not separator or model == "tfidf" or model not in models or not path:
            parser.error("--checkpoint requires MODEL=PATH for a selected transformer model")
        if model in checkpoints:
            parser.error(f"duplicate --checkpoint for {model}")
        checkpoints[model] = Path(path)
    return checkpoints


def main(argv: list[str] | None = None) -> int:
    from evaluation.models import MODEL_LANGUAGES, run_predictions, write_parallel_example

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("build/benchmark"))
    parser.add_argument(
        "--models", choices=tuple(MODEL_LANGUAGES), nargs="+", default=list(MODEL_LANGUAGES)
    )
    parser.add_argument("--seed", type=int, default=42, help="split preparation seed")
    parser.add_argument("--source-dir", type=Path, help="directory of verified local dataset inputs")
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--device", default="cpu", help="inference device, for example cpu or cuda")
    parser.add_argument("--local-files-only", action="store_true", help="load transformer checkpoints locally")
    parser.add_argument("--checkpoint", action="append", default=[], metavar="MODEL=PATH")
    parser.add_argument("--example", type=Path, help="export a parallel FinBERT/PhoBERT prediction for the dashboard")
    args = parser.parse_args(argv)
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    if len(set(args.models)) != len(args.models):
        parser.error("--models must contain distinct model names")
    if args.example and not {"finbert", "phobert"}.issubset(args.models):
        parser.error("--example requires both finbert and phobert")
    checkpoints = _checkpoint_paths(args.checkpoint, args.models, parser)

    from evaluation.data.prepare import prepare_dataset

    try:
        split_path, manifest_path = prepare_dataset(
            args.output_dir / "data", seed=args.seed, source_dir=args.source_dir
        )
        prediction_paths, metadata_path = run_predictions(
            split_path,
            args.output_dir / "predictions",
            models=args.models,
            batch_size=args.batch_size,
            device=args.device,
            local_files_only=args.local_files_only,
            checkpoint_paths=checkpoints,
        )
        expected_groups = {
            (model, language) for model in args.models for language in MODEL_LANGUAGES[model]
        }
        report = build_report(split_path, manifest_path, prediction_paths, metadata_path, expected_groups)
        report_json = args.output_dir / "report.json"
        report_markdown = args.output_dir / "report.md"
        report_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report_markdown.write_text(render_markdown(report), encoding="utf-8")
        if args.example:
            write_parallel_example(split_path, metadata_path.parent, args.example)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"Benchmark failed: {exc}\n")
    print(f"Benchmark reports written to {report_markdown} and {report_json}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
