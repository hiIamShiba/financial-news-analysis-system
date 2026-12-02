import hashlib
import json
import tempfile
import unittest
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from evaluation.data import prepare


def source_row(sentence, label="neutral"):
    return {"Sentence": sentence, "Sentiment": label}


class EvaluationSplitsTests(unittest.TestCase):
    def test_rejects_incomplete_or_misaligned_pairs(self):
        valid = source_row("Earnings rose")
        with self.assertRaisesRegex(ValueError, "row counts differ"):
            prepare._parse_pairs([valid], [])
        with self.assertRaisesRegex(ValueError, "vi row 0 has a missing or invalid sentiment"):
            prepare._parse_pairs([valid], [{"Sentence": "Lợi nhuận tăng"}])
        with self.assertRaisesRegex(ValueError, "missing or empty sentence"):
            prepare._parse_pairs([valid], [source_row("  ")])
        with self.assertRaisesRegex(ValueError, "Sentiments differ at source row 0"):
            prepare._parse_pairs([valid], [source_row("Lợi nhuận tăng", "positive")])

    def test_deduplicates_both_languages_and_discards_conflicting_components(self):
        pairs = [
            prepare.Pair(0, "Annual earnings", "Lợi nhuận theo năm", "neutral"),
            prepare.Pair(1, "Ａnnual  EARNINGS", "Lợi nhuận hằng năm", "neutral"),
            prepare.Pair(2, "Yearly earnings", "Lợi nhuận hằng năm", "neutral"),
            prepare.Pair(3, "Stocks rose", "Cổ phiếu tăng", "positive"),
            prepare.Pair(4, "Stocks rose", "Giá cổ phiếu tăng", "positive"),
            prepare.Pair(5, "Market up", "GIÁ CỔ PHIẾU TĂNG", "negative"),
            prepare.Pair(6, "Nasdaq", "Nasdaq", "neutral"),
            prepare.Pair(7, "Nasdaq market", "NASDAQ", "neutral"),
        ]
        retained, discarded = prepare._deduplicate(pairs)
        self.assertEqual([pair.source_index for pair in retained], [0, 6])
        self.assertEqual(discarded, {"conflicting_pairs": 3, "duplicate_pairs": 3})

    def test_preparation_is_repeatable_and_seeded(self):
        fixture = {
            language: [
                source_row(f"{language} example {label} {index}", label)
                for label in prepare.LABELS
                for index in range(20)
            ]
            for language in ("en", "vi")
        }
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            with patch.object(prepare, "_load_source", side_effect=lambda _, lang, **kw: fixture[lang]):
                rows_path, manifest_path = prepare.prepare_dataset(directory / "first", source_dir=directory)
                rows_again, manifest_again = prepare.prepare_dataset(directory / "again", source_dir=directory)
                changed_path, _ = prepare.prepare_dataset(directory / "changed", seed=13, source_dir=directory)
            rows, manifest = rows_path.read_bytes(), manifest_path.read_bytes()
            self.assertEqual(rows, rows_again.read_bytes())
            self.assertEqual(manifest, manifest_again.read_bytes())
            self.assertNotEqual(rows, changed_path.read_bytes())
            provenance = json.loads(manifest)
            self.assertEqual(provenance["seed"], 42)
            self.assertEqual(provenance["revision"], prepare.REVISION)
            self.assertEqual(provenance["data_origin"]["languages"].keys(), {"en", "vi"})
            self.assertEqual(provenance["rows_sha256"], hashlib.sha256(rows).hexdigest())
            self._assert_integrity(rows, provenance["split_counts"])

    def test_extracts_aligned_ttphong_slices_and_rejects_wrong_lengths(self):
        en_rows = [source_row(f"en-{i}") for i in range(prepare.INPUTS["en"]["source_count"])]
        vi_rows = [source_row(f"vi-{i}") for i in range(prepare.INPUTS["vi"]["source_count"])]
        en_aligned = prepare._extract_aligned_slice("en", en_rows, "en_dataset.json")
        vi_aligned = prepare._extract_aligned_slice("vi", vi_rows, "vi_dataset.json")
        self.assertEqual(len(en_aligned), prepare.PAIR_COUNT)
        self.assertEqual(len(vi_aligned), prepare.PAIR_COUNT)
        self.assertEqual(en_aligned[0]["Sentence"], "en-0")
        self.assertEqual(en_aligned[prepare.EN_PREFIX_END - 1]["Sentence"], f"en-{prepare.EN_PREFIX_END - 1}")
        self.assertEqual(en_aligned[prepare.EN_PREFIX_END]["Sentence"], f"en-{prepare.EN_SUFFIX_START}")
        self.assertEqual(en_aligned[-1]["Sentence"], f"en-{prepare.INPUTS['en']['source_count'] - 1}")
        self.assertEqual(vi_aligned[-1]["Sentence"], f"vi-{prepare.PAIR_COUNT - 1}")
        with self.assertRaisesRegex(ValueError, "must contain exactly"):
            prepare._extract_aligned_slice("en", en_rows[:-1], "en_dataset.json")

    def test_explicit_source_directory_never_downloads_and_checks_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            with patch.object(prepare, "urlopen") as fetch:
                with self.assertRaises(FileNotFoundError):
                    prepare.prepare_dataset(directory / "out", source_dir=directory)
                (directory / "en_dataset.json").write_text("[]", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "does not match the pinned SHA-256"):
                    prepare.prepare_dataset(directory / "out", source_dir=directory)
                fetch.assert_not_called()

    def test_cached_public_inputs_reproduce_reference_manifest(self):
        cache = prepare.DEFAULT_SOURCE_DIR
        if not all((cache / Path(spec["path"]).name).is_file() for spec in prepare.INPUTS.values()):
            self.skipTest("Pinned public inputs are not cached")

        reference = Path(prepare.__file__).with_name("split_manifest.json")
        with tempfile.TemporaryDirectory() as temp:
            rows_path, manifest_path = prepare.prepare_dataset(temp, source_dir=cache)
            self.assertEqual(manifest_path.read_bytes(), reference.read_bytes().replace(b"\r\n", b"\n"))
            manifest = json.loads(manifest_path.read_bytes())
            rows = rows_path.read_bytes()
            self.assertEqual(manifest["rows_sha256"], hashlib.sha256(rows).hexdigest())
            self._assert_integrity(rows, manifest["split_counts"])

    def _assert_integrity(self, rows, split_counts):
        by_pair = defaultdict(list)
        owner = {}
        counts = {split: Counter() for split in prepare.SPLITS}
        for line in rows.decode("utf-8").split("\n"):
            if not line:
                continue
            row = json.loads(line)
            by_pair[row["pair_id"]].append(row)
            normalized = prepare._normalize(row["text"])
            self.assertEqual(owner.setdefault(normalized, row["pair_id"]), row["pair_id"])
            if row["language"] == "en":
                counts[row["split"]][row["label"]] += 1
        for pair in by_pair.values():
            self.assertEqual(len(pair), 2)
            self.assertEqual({row["language"] for row in pair}, {"en", "vi"})
            self.assertEqual(pair[0]["label"], pair[1]["label"])
            self.assertEqual(pair[0]["split"], pair[1]["split"])
        self.assertEqual(counts, split_counts)


if __name__ == "__main__":
    unittest.main()
