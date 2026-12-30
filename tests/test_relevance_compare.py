import csv
import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from evaluation import relevance_compare as bench
from evaluation.relevance_policies import ACCEPT, CANDIDATE, METHOD_VERSION, decide


class RelevanceTests(unittest.TestCase):
    def test_policy_inputs_and_fallback(self):
        for title, ticker, action, final in [
            ("Meta acquires a startup", "META", "keep", "keep"),
            ("A metaphor for growth", "META", "exclude", "exclude"),
            ("Former Apple executive joins rival", "AAPL", "defer", "keep"),
            ("Warren Buffett issues a warning", "BRK-B", "defer", "exclude"),
            ("WMT earnings this week", "WMT", "keep", "keep"),
            ("Company news for Monday", "WMT", "defer", "exclude"),
        ]:
            with self.subTest(title=title):
                result = decide(ticker, title, "")
                self.assertEqual(result[ACCEPT]["action"], "keep")
                self.assertEqual(result[CANDIDATE]["action"], action)
                self.assertEqual(result[CANDIDATE]["final"], final)
                if action == "defer":
                    self.assertEqual(final, result[METHOD_VERSION]["final"])

    def test_score_denominators(self):
        def pair(i, label, action, final):
            return {"pair_id": str(i), "snippet": label,
                    "decisions": {"fixture": {"action": action, "final": final}}}

        rows = [pair(1, "relevant", "keep", "keep"), pair(2, "irrelevant", "keep", "keep"),
                pair(3, "relevant", "defer", "exclude"), pair(4, "insufficient", "exclude", "exclude")]
        early = bench.score(rows, "fixture", "snippet", "action")
        self.assertEqual(early["coverage"], 2 / 3)
        self.assertEqual(early["recall"], 1)
        self.assertEqual(early["precision"], .5)
        self.assertEqual(early["f1"], 2 / 3)
        self.assertEqual(early["counts"]["insufficient"]["exclude"], 1)
        final = bench.score(rows, "fixture", "snippet", "final")
        self.assertEqual(final["errors"], ["2", "3"])
        self.assertEqual(final["recall"], .5)
        self.assertIsNone(bench.score(rows[:1], "fixture", "snippet", "final")["removal"])

    def test_gaps_exclude_missing_evidence(self):
        result = bench.gaps([dict(snippet=s, article=a) for s, a in [
            ("insufficient", "relevant"), ("irrelevant", "relevant"), ("relevant", "relevant"),
            ("insufficient", "unknown"), ("irrelevant", "unreviewed")]])
        self.assertEqual(result["reviewed"], 4)
        self.assertEqual(result["known"], 3)
        self.assertEqual(result["reversals"], 1)
        self.assertEqual(result["resolved"], 1)
        self.assertEqual(result["hidden_relevant"], 2)
        self.assertEqual(result["gap_rate_among_known"], 2 / 3)

    def test_frozen_input_integrity_and_order(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for name in ("manifest.json", "benchmark.json", "labels.csv",
                         "snippet_review.csv", "article_review.csv"):
                shutil.copyfile(bench.DATA / name, directory / name)
            path = directory / "snippet_review.csv"
            sheet = list(bench.read_sheet(directory, path.name).values())

            def write():
                with path.open("w", encoding="utf-8", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=sheet[0].keys())
                    writer.writeheader()
                    writer.writerows(reversed(sheet))

            write()
            self.assertEqual(bench.load_inputs(directory), bench.load_inputs())
            sheet[0]["review_notes"] += " changed"
            write()
            with self.assertRaisesRegex(ValueError, "Frozen snippet"):
                bench.load_inputs(directory)
            sheet.append(sheet[0])
            write()
            with self.assertRaisesRegex(ValueError, "Duplicate pair"):
                bench.load_inputs(directory)

    def test_offline_reports(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp)
            bench.run(output)
            report = json.loads((output / "report.json").read_text(encoding="utf-8"))
            with (output / "decisions.csv").open(encoding="utf-8", newline="") as stream:
                decisions = list(csv.DictReader(stream))
            self.assertEqual(len(decisions), 600)
            self.assertEqual(len({(d["pair_id"], d["policy"]) for d in decisions}), 600)
            self.assertEqual(report["rollout"], "not_evaluated")
            groups = report["groups"]
            self.assertEqual(groups["origin/recovered"]["gaps"]["pairs"], 1)
            self.assertEqual(groups["origin/presumed_direct"]["gaps"]["pairs"], 199)
            self.assertEqual(groups["overall"]["articles"], 160)
            self.assertEqual(groups["overall"]["gaps"]["hidden_relevant"], 18)
            for policy in groups["overall"]["policies"].values():
                self.assertEqual(policy["final_snippets"]["eligible"], 175)
                self.assertEqual(policy["final_articles"]["eligible"], 20)
                self.assertEqual(policy["final_articles"]["coverage"], 1)
            self.assertEqual(report["decisions_sha256"],
                             "fb0e89a3a365a425e6b36ea1b30e277531b5b55eac87cffb666582061e1a0bce")
            self.assertEqual(groups["overall"]["policies"][CANDIDATE]["deferred"], 17)
            files = ("summary.md", "decisions.csv", "report.json")
            first = [(output / f).read_bytes() for f in files]
            bench.run(output)
            self.assertEqual(first, [(output / f).read_bytes() for f in files])
