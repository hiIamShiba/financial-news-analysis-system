"""Case P fixed-clock coverage for resource reporting and complete estimates."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from unittest.mock import patch
import contextlib
import json
import runpy
import subprocess
import unittest

from src.ingestion import collect_news
from src.ingestion.monitor_resources import build_resources, validate_resources


NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
RATES = {
    "currency": "USD", "rate_date": "2026-12-01",
    "rates": {"finnhub_request": 0.5, "cloud_run_execution_second": 0.25,
              "github_actions_execution_second": 0.5},
}


def attempt(sequence, source, success, new=100):
    start = NOW - timedelta(days=sequence)
    elapsed = 10 if success else 20
    start_at, finish_at = start.isoformat(), (start + timedelta(seconds=elapsed)).isoformat()
    stages = {
        "collection": {"state": "passed" if success else "failed", "started_at": start_at,
                       "finished_at": finish_at},
        "snapshot": {"state": "passed", "revision": "a" * 40} if success else {
            "state": "skipped", "reason": "blocked_by_collection",
        },
    }
    if success:
        telemetry = {"api": {"requests": 6, "retries": 2, "cache_hits": 1}, "finished_at": finish_at,
                     "totals": {"new_ids": new, "classified": new + 5},
                     "durations_s": {"collect": 5, "collect_cpu": 0.1, "inference": 2, "inference_cpu": 1.5}}
    else:
        telemetry = None
        stages["collection"].update(
            api={"http_attempts": 4, "retries": 3, "cache_hits": 0, "memory_cache_hits": 0, "empty_retries": 1},
            usage={"collection_s": 19, "collection_cpu_s": 0.15})
    return {
        "sequence": sequence, "source": source, "telemetry": telemetry, "stages": stages, "extra": {},
        "run": {"createdAt": start_at, "updatedAt": finish_at, "status": "completed",
                "conclusion": "success" if success else "failure"},
    }


class ResourceReportingTests(unittest.TestCase):
    def setUp(self):
        self.history = {"attempts": {"first": attempt(1, "cloud_run", True), "failed": attempt(2, "github", False)}}

    def test_estimate_includes_failed_usage_and_scored_throughput_includes_edits(self):
        section = build_resources(self.history, NOW, rates=RATES)
        validate_resources(section)
        latest, failed = section["attempts"]
        self.assertEqual((latest["requests"], latest["retries"], latest["disk_cache_hits"]), (8, 2, 1))
        self.assertIsNone(latest["memory_cache_hits"])
        self.assertEqual(latest["scored_per_inference_second"], 52.5)
        self.assertEqual(latest["inference_cpu_s"], 1.5)
        self.assertEqual((failed["requests"], failed["outcome"], failed["new_articles"]), (4, "failed", 0))
        self.assertEqual(failed["empty_probe_rounds"], 1)
        self.assertIsNone(failed["inference_s"])
        self.assertEqual(section["estimate"]["new_articles"], 100)
        self.assertEqual(section["estimate"]["total_cost"], 18.5)
        self.assertEqual(section["estimate"]["per_1000_new_articles"], 185)
        self.assertEqual(section["estimate"]["attempts"], 2)

    def test_case_p_missing_rate_or_zero_articles_preserves_usage(self):
        missing_rate = deepcopy(RATES)
        del missing_rate["rates"]["github_actions_execution_second"]
        no_rate = build_resources(self.history, NOW, rates=missing_rate)
        self.assertIsNone(no_rate["estimate"])
        self.assertEqual(no_rate["attempts"][1]["requests"], 4)
        self.history["attempts"]["first"]["telemetry"]["totals"]["new_ids"] = 0
        zero_articles = build_resources(self.history, NOW, rates=RATES)
        self.assertIsNone(zero_articles["estimate"])
        self.assertEqual(zero_articles["attempts"][0]["inference_s"], 2)
        validate_resources(zero_articles)

    def test_missing_usage_and_source_outage_suppress_estimate(self):
        del self.history["attempts"]["failed"]["stages"]["collection"]["api"]
        self.assertIsNone(build_resources(self.history, NOW, rates=RATES)["estimate"])
        self.history["attempts"]["failed"] = attempt(2, "github", False)
        self.history["unavailable"] = ["logs"]
        self.assertIsNone(build_resources(self.history, NOW, rates=RATES)["estimate"])

    def test_keeps_measured_zero_and_skips_uncovered_attempts(self):
        preview = attempt(3, "cloud_run", True)
        preview["run"]["preview"] = True
        running = attempt(4, "github", True)
        running["run"]["status"] = "in_progress"
        self.history["attempts"].update(old=attempt(35, "github", True), preview=preview, running=running)
        rows = build_resources(self.history, NOW)["attempts"]
        self.assertEqual([row["sequence"] for row in rows], [1, 2])
        # An earlier observation of the same pushed revision owns its new IDs.
        self.assertEqual(rows[0]["new_articles"], 0)
        self.assertEqual(rows[1]["disk_cache_hits"], 0)

    def test_rejects_private_fields_and_inconsistent_estimates(self):
        section = build_resources(self.history, NOW, rates=RATES)
        variants = [
            lambda v: v.update(cloud_execution_id="secret"),
            lambda v: v["attempts"][0].update(source="private-cloud-resource"),
            lambda v: v["attempts"][0].update(retries=100),
            lambda v: v["attempts"][0].update(scored_per_inference_second=1),
            lambda v: v["estimate"].update(services=["internal billing account"]),
            lambda v: v["estimate"].update(new_articles=120),
            lambda v: v["estimate"].update(per_1000_new_articles=200),
        ]
        for apply in variants:
            invalid = deepcopy(section)
            apply(invalid)
            with self.assertRaises(ValueError):
                validate_resources(invalid)

    def test_real_http_retry_accounting_on_mocked_transport(self):
        stats = {}
        with patch.object(collect_news.time, "sleep"), patch.object(
            collect_news, "urlopen", side_effect=[URLError("fixture"), BytesIO(b"[]")],
        ) as send:
            self.assertEqual(collect_news.company_news("AAPL", "2026-12-20", "2026-12-20", "fixture", stats), [])
        self.assertEqual(send.call_count, 2)
        self.assertEqual(stats, {"requests": 1, "retries": 1, "http_attempts": 2})

    def test_failed_collection_reports_disk_hits_and_attempted_http_requests(self):
        report_date = "2026-12-16"  # First overlap day for the December 18 cursor.
        stamp = datetime.fromisoformat(report_date).replace(tzinfo=timezone.utc)
        row = {"id": 9, "datetime": int(stamp.timestamp()), "headline": "Fixture",
               "source": "Fixture", "url": "https://example.test/article"}
        with TemporaryDirectory() as temp:
            root = Path(temp)
            raw, cursor, report = (root / name for name in ("news.json", "cursor.txt", "report.json"))
            raw.write_text("{}", encoding="utf-8")
            cursor.write_text("2026-12-18", encoding="utf-8")
            (root / f"AAPL_{report_date}_{report_date}.json").write_text(json.dumps([row]), encoding="utf-8")
            with (patch.multiple(collect_news, RAW=raw, CURSOR=cursor, CACHE=root),
                  patch.dict(collect_news.os.environ, FINNHUB_API_KEY="fixture", FINNHUB_BACKFILL_FROM=""),
                  patch("sys.argv", ["collect", "--through", "2026-12-18", "--report", str(report)]),
                  patch.object(collect_news, "datetime", wraps=datetime) as clock,
                  patch.object(collect_news.time, "sleep"),
                  patch.object(collect_news, "urlopen", side_effect=URLError("fixture")),
                  self.assertRaises(URLError)):
                clock.now.return_value = NOW
                collect_news.main()
            failed = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(failed["api"]["cache_hits"], 1)
            self.assertEqual(failed["api"]["http_attempts"], 5)
            self.assertEqual(failed["api"]["retries"], 4)
            self.assertEqual(cursor.read_text(encoding="utf-8"), "2026-12-18")
            self.assertEqual(raw.read_text(encoding="utf-8"), "{}")

    def test_in_memory_reuse_counts_cached_empty_responses(self):
        stats = {}
        def consume_peers(*args):
            list(args[-1])
            return 0, 0

        with patch.object(collect_news, "recover", side_effect=consume_peers):
            day = NOW.date()
            clip = int(NOW.timestamp())
            row = {"id": 9, "datetime": clip, "headline": "Fixture",
                   "source": "Fixture", "url": "https://example.test/article"}
            calls = []

            def fetch(symbol, *_):
                calls.append(symbol)
                return [row] * 250 if symbol == "AAPL" else []

            collect_news.collect_day({}, day, fetch, tickers=["AAPL", "MSFT"], api_stats=stats)
        self.assertEqual(calls.count("MSFT"), 1)
        self.assertGreater(stats["memory_cache_hits"], 0)

    def test_failed_wrapper_keeps_counts_without_snapshot_write(self):
        entry = Path(__file__).resolve().parents[1] / "deploy/cloud-run/collect.py"
        collector = runpy.run_path(str(entry))
        report = {"api": {"http_attempts": 5, "retries": 4, "cache_hits": 0, "secret": "redacted"},
                  "durations_s": {"collect": 9, "collect_cpu": 0.1}}
        child = (
            "from pathlib import Path\npath = Path('.finnhub-cache/run-report.json')\n"
            "path.parent.mkdir(exist_ok=True)\n"
            f"path.write_text({json.dumps(report)!r}, encoding='utf-8')\nraise SystemExit(1)\n"
        )
        with TemporaryDirectory() as temp:
            checkout = Path(temp)
            script = checkout / "src/ingestion/collect_news.py"
            script.parent.mkdir(parents=True)
            script.write_text(child, encoding="utf-8")
            with contextlib.redirect_stdout(StringIO()) as output, self.assertRaises(subprocess.CalledProcessError):
                collector["collect"](checkout, True, github=True)
        event = json.loads(output.getvalue().splitlines()[0].removeprefix("MONITOR_STAGE "))
        self.assertEqual(event["state"], "failed")
        self.assertEqual(event["api"], {"http_attempts": 5, "retries": 4, "cache_hits": 0})
        self.assertEqual(event["usage"], {"collection_s": 9, "collection_cpu_s": 0.1})

    def test_failed_snapshot_without_revision_counts_zero_new_articles_and_keeps_estimate(self):
        failed_push = attempt(3, "github", False)
        failed_push["stages"]["collection"].update(state="passed")
        failed_push["stages"]["snapshot"] = {"state": "failed", "reason": "snapshot_failed"}
        self.history["attempts"]["failed_push"] = failed_push
        section = build_resources(self.history, NOW, rates=RATES)
        validate_resources(section)
        row = next(entry for entry in section["attempts"] if entry["sequence"] == 3)
        self.assertEqual(row["new_articles"], 0)
        self.assertIsNotNone(section["estimate"])
        self.assertEqual(section["estimate"]["attempts"], 3)
