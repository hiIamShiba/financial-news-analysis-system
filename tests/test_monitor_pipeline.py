"""Replay stage evidence when a refresh cannot update Git history."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


ENTRY = Path(__file__).resolve().parents[1] / "deploy/cloud-run/collect.py"
SPEC = importlib.util.spec_from_file_location("monitored_collector", ENTRY)
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)


class PipelineEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.checkout = root / "checkout"
        self.remote = root / "origin.git"
        self.checkout.mkdir()
        self.git("init", "-b", "main")
        self.git("init", "--bare", str(self.remote))
        self.git("remote", "add", "origin", str(self.remote))
        self.write(".gitignore", ".finnhub-cache/\n")
        self.write("data/raw/bert_news_db.json", "{}\n")
        self.write("data/processed/news_with_sentiment.json", "{}\n")
        self.write("data/raw/finnhub_through.txt", "2026-12-13\n")
        self.write(collector.HISTORY, '{"seed": true}\n')
        self.git("add", ".")
        self.git("-c", "user.name=fixture", "-c", "user.email=fixture@example.org",
                 "commit", "-m", "seed")
        self.git("push", "origin", "main")
        self.base = self.git("rev-parse", "HEAD")
        report = {
            "schema_version": 2,
            "window": {"from": "2026-12-12", "to": "2026-12-13"},
            "totals": {"archive_ids": 0, "new_ids": 0},
            "by_ticker": {"AAPL": {"queried": True, "fetched_rows": 0}},
        }
        self.write("src/ingestion/collect_news.py",
                   "from pathlib import Path\n"
                   f"path = Path({collector.REPORT!r})\n"
                   "path.parent.mkdir(parents=True, exist_ok=True)\n"
                   f"path.write_text({json.dumps(report)!r}, encoding='utf-8')\n")
        classification = {
            "state": "skipped", "reason": "no_text_to_score", "ids_match": True,
            "new_scored": 0, "edited_scored": 0, "invalid_predictions": 0,
        }
        self.write("src/ingestion/sentiment_inference.py",
                   "import json\nfrom pathlib import Path\n"
                   f"path = Path({collector.REPORT!r})\n"
                   "report = json.loads(path.read_text(encoding='utf-8'))\n"
                   f"report['classification'] = {classification!r}\n"
                   "path.write_text(json.dumps(report), encoding='utf-8')\n"
                   f"with Path({collector.HISTORY!r}).open('a', encoding='utf-8') as history:\n"
                   "    history.write('{\"fixture_run\": true}\\n')\n")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.checkout, text=True).strip()

    def write(self, path, content):
        destination = self.checkout / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")

    def stub_research(self, reason, *, missing=0):
        summary = {
            "reason": reason,
            "counts": {
                "expected_sessions": missing, "expected_tickers": missing, "expected_reports": missing,
                "valid_reports": 0, "reused_reports": 0, "missing_reports": missing,
                "invalid_reports": 0, "provider_failures": 0,
            },
            "provider_error": "private-provider-detail",
        }
        self.write("src/app/publish_research.py",
                   "import os\nfrom pathlib import Path\n"
                   "path = Path(os.environ['MONITOR_RESEARCH_SUMMARY'])\n"
                   f"path.write_text({json.dumps(summary)!r}, encoding='utf-8')\n")

    def read_events(self, output):
        self.assertNotIn("private-provider-detail", output)
        return {row["stage"]: row for row in (json.loads(line.removeprefix("MONITOR_STAGE "))
                for line in output.splitlines() if line.startswith("MONITOR_STAGE "))}

    def assert_remote_unchanged(self):
        self.assertEqual(self.git("ls-remote", str(self.remote), "refs/heads/main").split()[0], self.base)
        self.assertEqual(self.git("show", f"{self.base}:{collector.HISTORY}"), '{"seed": true}')

    def test_missing_research_coverage_prevents_manual_push_and_reports_failure(self):
        self.stub_research("missing_research_coverage", missing=1)
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaisesRegex(RuntimeError, "Missing research sessions"):
            collector.collect(self.checkout, True, github=True)
        events = self.read_events(output.getvalue())
        self.assertEqual(events["collection"]["state"], "passed")
        self.assertEqual(events["classification"]["state"], "skipped")
        self.assertEqual(events["research"]["state"], "failed")
        self.assertEqual(events["research"]["counts"]["missing_reports"], 1)
        self.assertEqual(events["snapshot"]["reason"], "blocked_by_research")
        self.assert_remote_unchanged()

    def test_failed_push_has_no_successful_revision_and_reports_failure(self):
        self.stub_research("no_session_due")
        self.write("data/raw/finnhub_through.txt", "2026-12-14\n")
        self.git("remote", "set-url", "--push", "origin", str(self.remote.with_name("missing.git")))
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(subprocess.CalledProcessError):
            collector.collect(self.checkout, True)
        events = self.read_events(output.getvalue())
        self.assertEqual(events["research"]["reason"], "no_session_due")
        self.assertEqual(events["snapshot"]["state"], "failed")
        self.assertNotIn("revision", events["snapshot"])
        self.assertNotEqual(self.git("rev-parse", "HEAD"), self.base)
        self.assert_remote_unchanged()

    def test_cloud_no_commit_checks_remote_main(self):
        def save():
            return collector.save_snapshot(self.checkout, lambda *args: subprocess.check_call(
                args, cwd=self.checkout), publish=True, github=False)

        self.assertEqual(save(), ("skipped", "snapshot_unchanged", {"base_revision": self.base}))
        self.git("-c", "user.name=fixture", "-c", "user.email=fixture@example.org",
                 "commit", "--allow-empty", "-m", "unpublished")
        self.assertEqual(save(), ("unknown", "snapshot_base_unverified", {}))

    def test_manual_history_only_push_records_explicit_no_change(self):
        self.stub_research("no_session_due")
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertIsNone(collector.collect(self.checkout, True, github=True))
        event = self.read_events(output.getvalue())["snapshot"]
        self.assertEqual(event["state"], "skipped")
        self.assertEqual(event["reason"], "snapshot_unchanged")
        self.assertEqual(event["base_revision"], self.base)
        self.assertEqual(event["history_revision"], self.git("rev-parse", "HEAD"))
        self.assertNotEqual(event["history_revision"], self.base)
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/main").split()[0],
                         event["history_revision"])
