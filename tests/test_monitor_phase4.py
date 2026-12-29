"""Exercise the same observer output that the built dashboard reads."""
from copy import deepcopy
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from unittest import TestCase

from src.ingestion.monitor_export import encode_snapshot, read_snapshot
from src.ingestion.monitor_observer import review_incidents, run_check
from src.ingestion.monitor_reader import status_text
from src.ingestion.run_report import API_RETRY_WARN_THRESHOLD, PUBLISHED_MODEL, finalize_report
from test_monitor_history import NOW, attempt, check, ci
from test_monitor_observer import Object
from test_monitor_telemetry import COLLECTED, FINISHED, article, collection_report


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "frontend/tests/fixtures/status-phase4.json"
RECOVERED = "2026-12-12T23:52:00Z"


def replay():
    private, public = Object(), Object()
    checkpoint = PUBLISHED_MODEL + "@" + "c" * 40
    articles = {"1": article("Private headline", sentiment="Positive", sentiment_score=1.0,
                            sentiment_model=checkpoint)}
    report = collection_report({}, articles, fetched=1)
    report["api"].update(requests=3, retries=API_RETRY_WARN_THRESHOLD, cache_hits=0)
    item = attempt()
    item["telemetry"] = finalize_report(
        report, articles, list(articles), raw_ids=set(articles), processed_ids=set(articles),
        inference_started_at=COLLECTED, finished_at=FINISHED, inference_duration_s=120,
        model_checkpoint=checkpoint,
    )
    item["extra"]["events"]["classification"] = item["telemetry"]["classification"]
    failed = ci()
    failed["conclusion"] = "failure"
    failed["jobs"][-1]["steps"][0]["conclusion"] = "failure"
    first = run_check(private, public, lambda _: check(cloud=[item], ci_runs=[failed]),
                      lambda: NOW, publish=True, core_only=True)
    retry = dict(ci(), attempt=2)
    retry["jobs"][-1]["steps"][0]["completedAt"] = "2026-12-12T23:51:00Z"
    second = run_check(private, public, lambda _: check(RECOVERED, cloud=[], ci_runs=[retry]),
                       lambda: RECOVERED, publish=True)
    return first, second, private.data


class PhaseFourTests(TestCase):
    def test_failed_inference_event_only_forwards_known_checkpoint_and_missing_count(self):
        wrapper = runpy.run_path(str(ROOT / "deploy/cloud-run/collect.py"))
        checkpoint = PUBLISHED_MODEL + "@" + "c" * 40
        report = {"classification": {"state": "failed", "reason": "inference_failed"},
                  "model_output": {"checkpoint": checkpoint, "missing_scores": 3, "raw_log": "private"}}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / wrapper["REPORT"]
            path.parent.mkdir()
            path.write_text(json.dumps(report), encoding="utf-8")
            *_, details = wrapper["classification_evidence"](Path(tmp))
            self.assertNotIn("private", json.dumps(details))
            self.assertEqual(details["model_output"]["missing_scores"], 3)
            report["model_output"]["checkpoint"] = "private"
            path.write_text(json.dumps(report), encoding="utf-8")
            *_, details = wrapper["classification_evidence"](Path(tmp))
            self.assertNotIn("model_output", details)

    def test_rolling_upgrade_preserves_incidents_and_matches_browser_fixture(self):
        first, current, private = replay()
        self.assertEqual(first["health"], "failed")
        self.assertTrue({"incidents", "model", "resources"}.isdisjoint(first))
        # Verification recovers the incident but the HTTP retry warning remains.
        self.assertEqual(current["health"], "degraded")
        self.assertEqual(current["reasons"], ["collection_warnings"])
        incident, = current["incidents"]
        self.assertEqual((incident["reason"], incident["detected_at"], incident["recovered_at"]),
                         ("publication_failed", NOW, RECOVERED))
        self.assertEqual(current["model"]["revisions"][0]["score_buckets"][-1], 1)
        self.assertEqual(current["resources"]["attempts"][0]["requests"], 8)
        self.assertIsNone(current["resources"]["estimate"])
        self.assertIn("incident_monitor", private)
        payload = encode_snapshot(current)
        for field in (b"incident_monitor", b"Private headline", b"reference", b"PRIVATE"):
            self.assertNotIn(field, payload)
        self.assertEqual(read_snapshot(payload, RECOVERED), current)
        desktop = status_text(payload, RECOVERED)
        self.assertIn("Mean time to recovery · 6.0 min", desktop)
        self.assertIn("Building baseline", desktop)
        self.assertIn("8 HTTP requests", desktop)
        self.assertIn("Cost estimate unavailable", desktop)
        self.assertEqual(json.loads(FIXTURE.read_text(encoding="utf-8")), current)

    def test_review_counts_distinct_slots_and_does_not_write_or_print_private_rows(self):
        private = Object()
        _, _, private.data = replay()
        with redirect_stdout(StringIO()) as output:
            review_incidents(private)
        self.assertIn("Recorded daily slots 1", output.getvalue())
        self.assertEqual(output.getvalue().splitlines()[-1].split()[-5:], ["2", "0", "0", "1", "1"])
        self.assertNotIn("sample", output.getvalue())
        self.assertEqual(private.generation, 0)

    def test_sections_reject_extra_fields_and_unmatched_evidence(self):
        _, current, _ = replay()
        for mutate in (
            lambda s: s["model"]["revisions"][0].update(raw_scores=[]),
            lambda s: s["model"].update(day="2026-12-13"),
            lambda s: s["resources"]["attempts"][0].update(sequence=999),
            lambda s: s["resources"]["attempts"][0].update(outcome="failed"),
            lambda s: s["resources"].update(billing_account="private"),
            lambda s: s["incidents"][0].update(reference="private"),
            lambda s: s["incidents"][0].update(recovered_at="2026-12-13T00:00:00Z"),
        ):
            candidate = deepcopy(current)
            mutate(candidate)
            with self.assertRaises(ValueError):
                encode_snapshot(candidate)
            self.assertEqual(read_snapshot(json.dumps(candidate), RECOVERED)["reasons"], ["snapshot_invalid"])
