"""Render a benchmark report for reading in the repository or an editor."""

from __future__ import annotations

from . import LANGUAGES, METRIC_DEFINITIONS


def _cell(value: object) -> str:
    return (
        " ".join(str(value).split())
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("|", "&#124;")
    )


def render_markdown(report: dict) -> str:
    lines = ["# Bilingual sentiment benchmark", "", "## Test samples", ""]
    dataset = report["dataset"]
    origin = dataset.get("data_origin", {})
    lines.extend([
        f"- Dataset `{_cell(origin.get('dataset', 'unspecified'))}`",
        f"- Source revision `{_cell(dataset.get('revision', 'unspecified'))}`",
        f"- Split seed {_cell(dataset.get('seed', 'unspecified'))}",
    ])
    for language, description in origin.get("languages", {}).items():
        language_name = {"en": "English", "vi": "Vietnamese"}.get(language, language)
        lines.append(f"- {_cell(language_name)} text. {_cell(description)}")
    lines.extend([
        "",
        "| Language | Samples | Negative | Neutral | Positive |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for language, sample in report["test_samples"].items():
        counts = [sample["label_counts"].get(label, 0) for label in report["labels"]]
        lines.append(f"| {language} | {sample['count']} | {' | '.join(map(str, counts))} |")

    table_header = [
        "| Model | Language | Samples | Macro-F1 | Accuracy | Mean ms | Median ms | P95 ms |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for result_type, heading in (("held-out", "Held-out results"), ("diagnostic", "Diagnostic results")):
        lines.extend(["", f"## {heading}", ""])
        if result_type == "diagnostic":
            lines.extend([
                "These scores are ineligible for claims about held-out performance. "
                "Training overlap and the eligibility reason are recorded below.",
                "",
            ])
        results = [result for result in report["results"] if result["result_type"] == result_type]
        if not results:
            lines.append("No results in this run.")
            continue
        lines.extend(table_header)
        for result in results:
            latency = result["latency_ms"]
            lines.append(
                f"| {_cell(result['model'])} | {result['language']} | {result['sample_count']} "
                f"| {result['macro_f1']:.4f} | {result['accuracy']:.4f} | {latency['mean']:.3f} "
                f"| {latency['median']:.3f} | {latency['p95']:.3f} |"
            )

    lines.extend(["", "## Model details", ""])
    for result in report["results"]:
        lines.extend([
            f"### {_cell(result['model'])} ({result['language']})",
            "",
            f"- Revision `{_cell(result['revision'])}`",
            f"- Hardware {_cell(result['hardware'])}",
            f"- Batch size {result['batch_size']}",
            f"- Timing method {_cell(result['timing_method'])}",
            f"- Training overlap status `{_cell(result['training_overlap_status'])}`",
        ])
        if result.get("eligibility_reason"):
            lines.append(f"- Eligibility reason {_cell(result['eligibility_reason'])}")
        lines.extend([
            "",
            "| Class | Precision | Recall | F1 | Support | Predicted |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ])
        for label, scores in result["per_class"].items():
            lines.append(
                f"| {label} | {scores['precision']:.4f} | {scores['recall']:.4f} "
                f"| {scores['f1']:.4f} | {scores['support']} | {scores['predicted_count']} |"
            )

    lines.extend(["", "## Representative errors", ""])
    for language in LANGUAGES:
        results = [result for result in report["results"] if result["language"] == language]
        if not results:
            continue
        lines.extend([f"### {'English' if language == 'en' else 'Vietnamese'}", ""])
        errors = [(result["model"], error) for result in results for error in result["errors"]]
        if not errors:
            lines.extend(["No observed errors.", ""])
            continue
        lines.extend([
            "| Model | Pair | Gold | Predicted | Text |",
            "| --- | --- | --- | --- | --- |",
        ])
        for model, error in errors:
            lines.append(
                f"| {_cell(model)} | {_cell(error['pair_id'])} | {error['gold_label']} "
                f"| {error['predicted_label']} | {_cell(error['text'])} |"
            )
        lines.append("")

    lines.extend(["## Metric definitions", ""])
    lines.extend(f"- {definition}" for definition in METRIC_DEFINITIONS.values())
    return "\n".join(lines) + "\n"
