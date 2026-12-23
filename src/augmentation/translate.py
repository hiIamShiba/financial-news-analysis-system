"""Translate English financial sentences into Vietnamese using Gemini with validation and checkpoint resume."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT = BASE_DIR / "source.json"
DEFAULT_OUTPUT = BASE_DIR / "translated_source.json"
DEFAULT_MODEL = "gemini-3.1-flash-lite-preview"
DEFAULT_BATCH_SIZE = 30
SLEEP_TIME = 1

PROMPT = """
You are a professional financial translator with strong expertise in finance, economics, and business terminology.

Your task is to translate a JSON dataset from English to Vietnamese.

Input format:
[
  {
    "Sentence": "...",
    "Sentiment": "positive | negative | neutral"
  }
]

Requirements:
- Translate "Sentence" into fluent Vietnamese with correct financial terminology.
- Preserve meaning, tone, nuance.
- Keep "Sentiment" unchanged.
- Return valid JSON ONLY.
- No explanation, no extra text.
"""


def load_json(path: Path | str):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_json(data, path: Path | str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def chunk_data(data, batch_size: int):
    for i in range(0, len(data), batch_size):
        yield data[i : i + batch_size]


def validate_translated_batch(batch: list[dict], translated) -> tuple[bool, str | None]:
    """Ensure translated output preserves row count, order, non-empty text, and exact sentiment labels."""
    if not isinstance(translated, list):
        return False, "output_not_list"
    if len(translated) != len(batch):
        return False, f"count_mismatch:{len(translated)}!={len(batch)}"
    for idx, (src, dst) in enumerate(zip(batch, translated)):
        if not isinstance(dst, dict):
            return False, f"row_{idx}_not_dict"
        sentence = dst.get("Sentence")
        if not isinstance(sentence, str) or not sentence.strip():
            return False, f"row_{idx}_empty_sentence"
        if dst.get("Sentiment") != src.get("Sentiment"):
            return False, f"row_{idx}_sentiment_mismatch"
    return True, None


def get_client():
    from dotenv import load_dotenv
    from google import genai

    load_dotenv()
    return genai.Client()


def translate_batch(batch: list[dict], *, client, model: str = DEFAULT_MODEL, max_retries: int = 3, sleep_fn=time.sleep):
    from google.genai import types

    last_error = "unknown"
    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model=model,
                contents=[
                    f"Translate the following JSON:\n{json.dumps(batch, ensure_ascii=False, indent=2)}"
                ],
                config=types.GenerateContentConfig(
                    system_instruction=PROMPT,
                    temperature=0.0,
                    top_p=0.95,
                    max_output_tokens=65536,
                    response_mime_type="application/json",
                ),
            )
            translated = json.loads(response.text)
            ok, reason = validate_translated_batch(batch, translated)
            if ok:
                return translated
            last_error = reason or "validation_failed"
            print(f"-> Validation failed (attempt {attempt + 1}/{max_retries}): {last_error}")
        except json.JSONDecodeError:
            last_error = "json_decode_error"
            print(f"-> Invalid JSON response (attempt {attempt + 1}/{max_retries})")
        except Exception as exc:
            error_msg = str(exc).lower()
            if "429" in error_msg or "quota" in error_msg:
                raise RuntimeError("QUOTA_EXHAUSTED") from exc
            last_error = f"api_error:{type(exc).__name__}"
            print(f"-> API error (attempt {attempt + 1}/{max_retries}): {exc}")

        if attempt < max_retries - 1:
            sleep_fn(2)

    raise RuntimeError(f"BATCH_FAILED:{last_error}")


def run_translation(
    input_path: Path,
    output_path: Path,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    model: str = DEFAULT_MODEL,
    client=None,
    translate_fn=None,
    sleep_fn=time.sleep,
) -> int:
    if not input_path.is_file():
        print(f"Input file not found: {input_path}")
        return 1
    if batch_size < 1:
        print("--batch-size must be positive")
        return 1

    data = load_json(input_path)
    checkpoint_path = output_path.with_name(f"{output_path.stem}_checkpoint.json")
    partial_path = output_path.with_name(f"{output_path.stem}_partial.json")

    results: list[dict] = []
    if checkpoint_path.is_file():
        cached = load_json(checkpoint_path)
        if isinstance(cached, list) and len(cached) <= len(data):
            ok, reason = validate_translated_batch(data[: len(cached)], cached)
            if ok:
                results = cached
                print(f"Resuming from checkpoint with {len(results)}/{len(data)} rows.")
            else:
                print(f"Ignoring invalid checkpoint ({reason}); starting fresh.")

    if len(results) >= len(data):
        save_json(results, output_path)
        checkpoint_path.unlink(missing_ok=True)
        partial_path.unlink(missing_ok=True)
        print(f"All {len(results)} rows already translated; saved {output_path}")
        return 0

    if translate_fn is None:
        active_client = client if client is not None else get_client()
        translate_fn = lambda batch: translate_batch(batch, client=active_client, model=model, sleep_fn=sleep_fn)

    total_samples = len(data)
    start_idx = len(results)
    batch_num = 0

    for batch in chunk_data(data[start_idx:], batch_size):
        batch_num += 1
        print(f"\nProcessing batch {batch_num} ({len(batch)} samples; offset {len(results)}/{total_samples})")
        try:
            translated = translate_fn(batch)
        except RuntimeError as exc:
            if results:
                save_json(results, partial_path)
                save_json(results, checkpoint_path)
                print(f"Saved partial checkpoint ({len(results)}/{total_samples}) to {partial_path}")
            print(f"Stopping early ({exc}); refusing to write incomplete final file.")
            return 1

        ok, reason = validate_translated_batch(batch, translated)
        if not ok:
            if results:
                save_json(results, partial_path)
                save_json(results, checkpoint_path)
                print(f"Saved partial checkpoint ({len(results)}/{total_samples}) to {partial_path}")
            print(f"Batch validation failed ({reason}); refusing to drop rows.")
            return 1

        results.extend(translated)
        print(f"-> Progress: {len(results)}/{total_samples} samples")

        if batch_num % 5 == 0 and len(results) < total_samples:
            save_json(results, checkpoint_path)
            print(f"-> Saved checkpoint: {checkpoint_path}")

        if len(results) < total_samples:
            sleep_fn(SLEEP_TIME)

    save_json(results, output_path)
    checkpoint_path.unlink(missing_ok=True)
    partial_path.unlink(missing_ok=True)
    print(f"\nSaved complete translation ({len(results)}/{total_samples}): {output_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    args = parser.parse_args(argv)
    return run_translation(
        args.input,
        args.output,
        batch_size=args.batch_size,
        model=args.model,
    )


if __name__ == "__main__":
    raise SystemExit(main())
