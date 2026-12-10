"""Exercise preview and publication in a disposable Git repository."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest


entry = Path(__file__).resolve().parents[1] / "deploy/cloud-run/collect.py"
spec = importlib.util.spec_from_file_location("cloud_collector", entry)
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)


class CloudCollectorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.remote = root / "origin.git"
        self.checkout = root / "checkout"
        self.checkout.mkdir()
        self.git("init", "--bare", str(self.remote))
        self.git("init", "-b", "main")
        self.git("remote", "add", "origin", str(self.remote))
        for path in ("data/raw/bert_news_db.json", "data/raw/finnhub_through.txt",
                     "data/processed/news_with_sentiment.json", collector.HISTORY):
            self.write(path, "seed")
        self.write("src/ingestion/collect_news.py", "from pathlib import Path\n"
                   "Path('data/raw/bert_news_db.json').write_text('updated')")
        self.write("src/ingestion/sentiment_inference.py", "pass")
        self.write("src/app/publish_research.py", "pass")
        self.git("add", ".")
        self.git("-c", "user.name=fixture", "-c", "user.email=fixture@example.org",
                 "commit", "-m", "seed")
        self.git("push", "origin", "main")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.checkout, text=True).strip()

    def write(self, path, content):
        dest = self.checkout / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")

    def test_preview_then_push(self):
        original = self.git("ls-remote", "origin", "refs/heads/main")
        collector.collect(self.checkout, False)
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/main"), original)
        collector.collect(self.checkout, True)
        self.assertEqual(self.git("rev-parse", "HEAD"),
                         self.git("ls-remote", "origin", "refs/heads/main").split()[0])
        self.assertNotEqual(self.git("ls-remote", "origin", "refs/heads/main"), original)

    def test_partial_publication_does_not_push(self):
        original = self.git("ls-remote", "origin", "refs/heads/main")
        self.write(".finnhub-cache/shadow/telemetry/pipeline_runs.jsonl",
                   '{"missing_sessions":[{"ticker":"AAPL"}]}\n')
        with self.assertRaisesRegex(RuntimeError, "Missing research sessions"):
            collector.collect(self.checkout, True)
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/main"), original)
