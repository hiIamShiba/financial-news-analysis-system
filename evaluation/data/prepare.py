"""Build reproducible bilingual replacement splits from a pinned public upload."""

import argparse
import hashlib
import json
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen


DATASET = "finance-sentiment/financial-phrase-sentiment"
REVISION = "7e1c64281eb867f817116a7db7b9363bce9e9425"
UPLOAD_REVISION = "39cf6cdaa22a809caadb36fbcabdecbdd6a3402a"
HUB_URL = f"https://huggingface.co/datasets/{DATASET}"
DEFAULT_SOURCE_DIR = Path(__file__).resolve().parent / ".source-cache"
INPUTS = {
    "en": {
        "path": "raw/ttphong/en_dataset.json",
        "sha256": "dd042a9478ecaf69aaa37d7b4e2bd3f69840e24b2b0500a7bc0b33990a469832",
        "source_count": 17_773,
    },
    "vi": {
        "path": "raw/ttphong/vi_dataset.json",
        "sha256": "aff242a29561959bc22a8a4cdba7bf2ad0fd132d1777d68b92405cf1caf509e6",
        "source_count": 17_683,
    },
}
# raw/ttphong combines the 5,842-row Financial Sentiment block with an 11,931-row
# Twitter block (src/augmentation/source.json). In the English file the Twitter
# block sits at indices [4050:15981]; in the Vietnamese file it follows the full
# 5,842-row Financial Sentiment block at [5842:] and has 90 dropped rows.
EN_PREFIX_END = 4_050
EN_SUFFIX_START = 15_981
PAIR_COUNT = 5_842
LABELS = ("negative", "neutral", "positive")
SPLITS = ("train", "validation", "test")


@dataclass(frozen=True)
class Pair:
    source_index: int
    en: str
    vi: str
    label: str

    @property
    def pair_id(self) -> str:
        return f"ttphong-{self.source_index:05d}"


def _check_digest(data: bytes, expected: str, source: str) -> None:
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"{source} does not match the pinned SHA-256")


def _extract_aligned_slice(language: str, rows: list[dict], source: str) -> list[dict]:
    expected_count = INPUTS[language]["source_count"]
    if not isinstance(rows, list) or len(rows) != expected_count:
        raise ValueError(f"{source} must contain exactly {expected_count} rows")
    if language == "en":
        aligned = rows[:EN_PREFIX_END] + rows[EN_SUFFIX_START:]
    else:
        aligned = rows[:PAIR_COUNT]
    if len(aligned) != PAIR_COUNT:
        raise ValueError(f"{source} aligned slice must contain exactly {PAIR_COUNT} rows")
    return aligned


def _load_source(source_dir: Path, language: str, *, download: bool) -> list[dict]:
    spec = INPUTS[language]
    path = source_dir / Path(spec["path"]).name
    if path.is_file() or not download:
        data = path.read_bytes()
    else:
        url = f'{HUB_URL}/resolve/{REVISION}/{spec["path"]}'
        with urlopen(url, timeout=60) as response:
            data = response.read()
        _check_digest(data, spec["sha256"], url)
        source_dir.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=source_dir, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(data)
        try:
            temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)
    _check_digest(data, spec["sha256"], str(path))
    rows = json.loads(data.decode("utf-8-sig"))
    return _extract_aligned_slice(language, rows, str(path))


def _parse_pairs(english: list[dict], vietnamese: list[dict]) -> list[Pair]:
    if len(english) != len(vietnamese):
        raise ValueError("English and Vietnamese row counts differ")

    pairs = []
    for index, (en_row, vi_row) in enumerate(zip(english, vietnamese)):
        for language, row in (("en", en_row), ("vi", vi_row)):
            if not isinstance(row, dict):
                raise ValueError(f"{language} row {index} must be an object")
            if row.get("Sentiment") not in LABELS:
                raise ValueError(f"{language} row {index} has a missing or invalid sentiment")
            if not isinstance(row.get("Sentence"), str) or not row["Sentence"].strip():
                raise ValueError(f"{language} row {index} has a missing or empty sentence")
        if en_row["Sentiment"] != vi_row["Sentiment"]:
            raise ValueError(f"Sentiments differ at source row {index}")
        pairs.append(Pair(index, en_row["Sentence"], vi_row["Sentence"], en_row["Sentiment"]))
    return pairs


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _deduplicate(pairs: list[Pair]) -> tuple[list[Pair], dict[str, int]]:
    """Use connected components so duplicate text in either language cannot bridge splits."""
    keys_by_index = [{_normalize(pair.en), _normalize(pair.vi)} for pair in pairs]
    indices_by_key = defaultdict(list)
    for index, keys in enumerate(keys_by_index):
        for key in keys:
            indices_by_key[key].append(index)

    visited = set()
    unique = []
    discarded = {"conflicting_pairs": 0, "duplicate_pairs": 0}
    for index, pair in enumerate(pairs):
        if index in visited:
            continue
        pending = [index]
        visited.add(index)
        labels = set()
        size = 0
        while pending:
            current = pending.pop()
            labels.add(pairs[current].label)
            size += 1
            for key in keys_by_index[current]:
                for neighbor in indices_by_key.pop(key, []):
                    if neighbor not in visited:
                        visited.add(neighbor)
                        pending.append(neighbor)

        if len(labels) == 1:
            unique.append(pair)
            discarded["duplicate_pairs"] += size - 1
        else:
            discarded["conflicting_pairs"] += size

    return unique, discarded


def _partition(pairs: list[Pair], seed: int) -> dict[str, list[Pair]]:
    by_label = {label: [] for label in LABELS}
    for pair in pairs:
        by_label[pair.label].append(pair)

    def sort_key(pair: Pair) -> tuple[str, str]:
        digest = hashlib.sha256(f"{seed}:{pair.pair_id}".encode("utf-8")).hexdigest()
        return digest, pair.pair_id

    partitions = {split: [] for split in SPLITS}
    for label, examples in by_label.items():
        if len(examples) < 3:
            raise ValueError(f"At least three distinct pairs are required for label {label}")
        ranked = sorted(examples, key=sort_key)
        held_out_size = max(1, len(ranked) // 10)
        partitions["train"].extend(ranked[2 * held_out_size:])
        partitions["validation"].extend(ranked[:held_out_size])
        partitions["test"].extend(ranked[held_out_size:2 * held_out_size])
    return partitions


def prepare_dataset(
    output_dir: str | Path,
    *,
    seed: int = 42,
    source_dir: str | Path | None = None,
) -> tuple[Path, Path]:
    """Write splits.jsonl and split_manifest.json and return their paths.

    Passing source_dir requires predownloaded, checksum-verified files and never
    uses the network. The default caches pinned public downloads on first use.
    """
    cache = DEFAULT_SOURCE_DIR if source_dir is None else Path(source_dir)
    english = _load_source(cache, "en", download=source_dir is None)
    vietnamese = _load_source(cache, "vi", download=source_dir is None)
    source_pairs = _parse_pairs(english, vietnamese)
    pairs, discarded = _deduplicate(source_pairs)
    partitions = _partition(pairs, seed)

    lines = []
    split_counts = {}
    for split, examples in partitions.items():
        counts = dict.fromkeys(LABELS, 0)
        for pair in sorted(examples, key=lambda item: item.source_index):
            counts[pair.label] += 1
            for language, sentence in (("en", pair.en), ("vi", pair.vi)):
                row = {
                    "pair_id": pair.pair_id,
                    "language": language,
                    "text": sentence,
                    "label": pair.label,
                    "split": split,
                }
                lines.append(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
        split_counts[split] = counts

    rows = ("\n".join(lines) + "\n").encode("utf-8")
    manifest = {
        "revision": REVISION,
        "seed": seed,
        "data_origin": {
            "dataset": DATASET,
            "hub_url": HUB_URL,
            "inputs": INPUTS,
            "paired_upload_revision": UPLOAD_REVISION,
            "languages": {
                "en": (
                    "Published English financial sentences from the 5,842-row Financial Sentiment "
                    "block in raw/ttphong (Financial PhraseBank and FiQA headlines)."
                ),
                "vi": (
                    "LLM-translated Vietnamese sentences paired with the English source. "
                    "Evaluates translation-augmented training rather than native Vietnamese reporting."
                ),
            },
            "pairing": (
                "Exact positional alignment of the 5,842-row Financial Sentiment block inside "
                "raw/ttphong: English indices [0:4050] + [15981:17773] paired with Vietnamese "
                "indices [0:5842]. All 5,842 sentiment labels agree in order and spot checks "
                "across the range confirm translation alignment. The separate 11,931-row Twitter "
                "block (English [4050:15981], Vietnamese [5842:]) is excluded because 90 translated "
                "rows were dropped during batch translation. raw/ndanh is excluded because its "
                "labels are near-random across sentiment words."
            ),
            "label_origin": "Sentiment strings published with each source row.",
        },
        "method": {
            "version": 2,
            "pair_id": "ttphong- followed by the zero-padded zero-based index in the aligned 5,842-row block",
            "duplicate_handling": (
                "Connect pairs sharing NFKC-normalized, casefolded, whitespace-collapsed "
                "text in either language. Retain the first source pair in each same-label "
                "component and discard all pairs in mixed-label components."
            ),
            "partition": (
                "Replacement split stratified by label. Rank each label by SHA-256 of "
                "seed:pair_id, then pair_id. Use the first floor(n/10) pairs for validation, "
                "the next floor(n/10) for test, and the rest for train. "
                "Validation and test each receive at least one pair per label."
            ),
        },
        "source_pair_count": len(source_pairs),
        "discarded_pair_counts": discarded,
        "split_counts": split_counts,
        "rows_sha256": hashlib.sha256(rows).hexdigest(),
    }

    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    rows_path = output / "splits.jsonl"
    manifest_path = output / "split_manifest.json"
    rows_path.write_bytes(rows)
    manifest_path.write_bytes((json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return rows_path, manifest_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--source-dir", type=Path, help="Use existing pinned JSON files without network access")
    args = parser.parse_args()
    try:
        rows_path, manifest_path = prepare_dataset(args.output_dir, seed=args.seed, source_dir=args.source_dir)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Dataset preparation failed: {exc}\n")
    print(rows_path)
    print(manifest_path)


if __name__ == "__main__":
    main()
