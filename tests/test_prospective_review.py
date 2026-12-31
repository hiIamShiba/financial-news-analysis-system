import csv
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from evaluation import prospective_review as review
from evaluation import prospective_sample as sample


START = datetime(2027, 1, 1, 23, 30, tzinfo=timezone.utc)


def run(day):
    instant = START + day * sample.DAY
    return dict(started_at=instant.isoformat(), finished_at=instant.replace(minute=40).isoformat(),
                classification={"state": "passed"}, direct_capture={"version": 1, "articles": 1})


def story(key, tickers=("AAPL",), stamp=START):
    title = f"Apple announces earnings {key}"
    return dict(title=title, summary="Trading update", publisher="Wire", link=f"https://example.org/{key}",
                first_observed_at=stamp.isoformat(), pubDate="2027-01-01 11:00:00",
                affected_tickers=[*tickers, "TSLA"], ticker_evidence={"TSLA": {"method": "headline"}},
                first_direct=dict(tickers=list(tickers), text_sha256=sample.bench.digest([title, "Trading update"])))


def fill(path, reviewer, label="relevant", article=False):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        row.update(reviewer=reviewer, reviewed_on="2027-02-01", review_notes="Synthetic fixture")
        if article:
            row.update(article_relevance=label, evidence_source="original", evidence_url=row["link"])
        else:
            row.update(snippet_relevance=label, snippet_sentiment="neutral" if label == "relevant" else "")
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


class ProspectiveTests(unittest.TestCase):
    def test_first_complete_utc_day_and_gaps(self):
        history = [run(i) for i in range(-1, 30)]
        plan = sample.protocol()
        status, _ = sample.window([{}], plan, START)
        self.assertEqual(status["state"], "awaiting_first_capture")
        status, _ = sample.window(history, plan, START + sample.DAY)
        self.assertEqual(status["state"], "collecting")
        status, stamps = sample.window(history, plan, START + 30 * sample.DAY)
        self.assertEqual((status["start_utc"], status["end_exclusive_utc"]), ("2027-01-01", "2027-01-31"))
        self.assertEqual(status["state"], "ready")
        self.assertEqual(len(stamps), 30)
        history[2]["classification"]["state"] = "failed"
        status, _ = sample.window(history, plan, START + 30 * sample.DAY)
        self.assertEqual(status["state"], "incomplete")
        self.assertEqual(status["missing_days"], ["2027-01-02"])

    def test_rank_all_direct_tags_and_integrity(self):
        archive = {str(i): story(i, ("AAPL", "MSFT")) for i in range(405)}
        archive["duplicate"] = story(4)
        archive["legacy"] = story("old")
        del archive["legacy"]["first_direct"]
        dev = [dict(article_id="1", title=archive["2"]["title"])]
        plan = sample.protocol()
        pairs, manifest = sample.select(archive, {START: 406}, dev, plan)
        self.assertEqual(manifest["eligible"], 403)
        self.assertEqual(len(pairs), 800)
        ids = sorted((str(i) for i in range(405) if i not in (1, 2)),
                     key=lambda k: hashlib.sha256(("42/" + k).encode()).hexdigest())
        self.assertEqual(list(pairs), [f"{k}/{t}" for k in ids[:400] for t in ("AAPL", "MSFT")])
        reverse = dict(reversed(list(archive.items())))
        self.assertEqual(sample.select(reverse, {START: 406}, dev, plan), (pairs, manifest))
        with self.assertRaisesRegex(ValueError, "counts disagree"):
            sample.select(archive, {START: 405}, dev, plan)
        archive["3"]["title"] = "Later version"
        with self.assertRaisesRegex(ValueError, "Original text"):
            sample.select(archive, {START: 406}, dev, plan)

    def test_blind_packets_disputes_and_frozen_evidence(self):
        pairs, manifest = sample.select({"1": story(1)}, {START: 1}, [], dict(articles=1, seed=42))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "study"
            review.prepare(root, pairs, manifest)
            a = root / "snippet_a.csv"
            self.assertNotIn("https:", a.read_text(encoding="utf-8-sig"))
            self.assertNotIn("decisions", a.read_text(encoding="utf-8-sig"))
            with self.assertRaises(FileExistsError):
                review.prepare(root, pairs, manifest)
            fill(a, "first")
            fill(root / "snippet_b.csv", "FIRST")
            with self.assertRaisesRegex(ValueError, "independent"):
                review.start_articles(root, pairs)
            fill(root / "snippet_b.csv", "second", "irrelevant")
            with self.assertRaisesRegex(ValueError, "Resolve 1"):
                review.start_articles(root, pairs)
            self.assertFalse((root / "articles.csv").exists())
            fill(root / "adjudicate.csv", "third")
            review.start_articles(root, pairs)
            self.assertNotIn("snippet_relevance", (root / "articles.csv").read_text(encoding="utf-8-sig"))
            fill(root / "articles.csv", "article", article=True)
            fill(a, "tamper")
            with self.assertRaisesRegex(ValueError, "locked"):
                review.score(root, pairs, manifest)
            fill(a, "first")
            gate = review.score(root, pairs, manifest)
            self.assertEqual(gate["state"], "inconclusive")
            results = json.loads((root / "results/report.json").read_text(encoding="utf-8"))
            self.assertEqual(results["rollout"], "withheld")
            self.assertEqual(results["snippet_reviews"]["conflicts"], 1)
            with self.assertRaisesRegex(ValueError, "already frozen"):
                review.score(root, pairs, manifest)

    def test_thresholds_never_authorize_release(self):
        rows = []
        for group in ("single", "multi"):
            for label, action in [("relevant", "keep"), ("irrelevant", "exclude")]:
                for _ in range(30):
                    rows.append(dict(group=group, article=label, pair_id=str(len(rows)),
                                     decisions={review.VERSION: {"final": action}}))
        plan = sample.protocol()
        self.assertEqual(review.assess(rows, plan)["state"], "pending_owner_and_bias_review")
        for row in rows[:4]:
            row["decisions"][review.VERSION]["final"] = "exclude"
        self.assertEqual(review.assess(rows, plan)["state"], "failed")
        for row in rows[:15]:
            row["article"] = "unknown"
        self.assertEqual(review.assess(rows, plan)["state"], "inconclusive")
