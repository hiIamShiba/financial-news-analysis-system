"""Regression tests for audited fixes across app, ingestion, monitoring, eval, and augmentation."""

from __future__ import annotations

import http.client
import json
import tempfile
import unittest
import urllib.error
from datetime import date, datetime, timedelta, timezone
from email.message import Message
from pathlib import Path
from unittest.mock import patch

from evaluation.dashboard_eval import evaluate_gate_a_automated, load_bundles_from_dir
from src.app import assessment_pipeline, company_brief, dashboard_market, publish_research
from src.augmentation import translate
from src.ingestion import collect_news, monitor_history, monitor_observer, monitor_sources, run_report, snapshot


class AuditAppFixesTests(unittest.TestCase):
    def test_eastern_fallback_tz_handles_november_fallback_hour(self):
        tz = dashboard_market._EasternFallbackTz()
        before_fall = datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc).astimezone(tz)
        after_fall = datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc).astimezone(tz)
        self.assertEqual(before_fall.utcoffset(), timedelta(hours=-4))
        self.assertEqual(before_fall.fold, 0)
        self.assertEqual(before_fall.astimezone(timezone.utc), datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc))
        self.assertEqual(after_fall.utcoffset(), timedelta(hours=-5))
        self.assertEqual(after_fall.fold, 1)
        self.assertEqual(after_fall.astimezone(timezone.utc), datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc))

    def test_nyse_saturday_new_years_does_not_close_dec_31(self):
        holidays_2028 = dashboard_market.get_us_market_holidays(2028)
        self.assertNotIn(date(2027, 12, 31), holidays_2028)
        self.assertTrue(dashboard_market.is_us_trading_day(date(2027, 12, 31)))

    def test_get_session_market_filters_future_observed_at(self):
        series = [
            {
                "session_date": "2026-12-04",
                "observed_at": "2026-12-04T16:00:00-05:00",
                "close": 200.0,
                "basis": "split_adjusted_close",
                "provider": "fixture",
            }
        ]
        res = dashboard_market.get_session_market(
            "AAPL",
            "2026-12-04",
            "2026-12-04T12:00:00-05:00",
            observations_override=series,
        )
        self.assertEqual(res["observations"], [])

    def test_resolve_article_at_cutoff_restores_original_without_revisions_list(self):
        row = {
            "title": "Edited title after cutoff",
            "revised_at": "2026-12-05T10:00:00+07:00",
            "original": {"title": "Original title before cutoff"},
        }
        resolved = company_brief._resolve_article_at_cutoff(
            row,
            datetime(2026, 12, 4, 23, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(resolved["title"], "Original title before cutoff")

    def test_groq_empty_choices_returns_outage_and_article_only_numeric_check(self):
        bundle = {
            "bundle_id": "AAPL-2026-12-04-0123456789ab",
            "ticker": "AAPL",
            "session_date": "2026-12-04",
            "cutoff": "2026-12-04T23:30:00+00:00",
            "market": {"status": "ok", "observations": [], "returns": {"5": {"pct": 1.0}, "20": {"pct": 2.0}}},
            "articles": [{"id": "a1", "title": "Apple launches product at $499", "summary": "Revenue rose 12%."}],
            "events": [{"id": "e1", "text": "Launch", "article_ids": ["a1"]}],
        }
        bad_entry = {"text": "Apple raised price to $999.", "evidence_ids": ["a1"]}
        errs = assessment_pipeline._check_entry_numeric_consistency(
            bad_entry, bundle, {}, {"a1": bundle["articles"][0]}
        )
        self.assertEqual(errs, ["numeric_mismatch_price:$999.00"])

        ok_entry = {"text": "Apple priced the device at $499 after a 12.0% jump.", "evidence_ids": ["a1"]}
        self.assertEqual(
            assessment_pipeline._check_entry_numeric_consistency(
                ok_entry, bundle, {}, {"a1": bundle["articles"][0]}
            ),
            [],
        )

        # Backup key rotation on 401
        seen_keys = []

        def fake_http(_prompt, *, model_id, api_key, timeout):
            seen_keys.append(api_key)
            if api_key == "bad":
                raise urllib.error.HTTPError("https://api.groq.com", 401, "Unauthorized", Message(), None)
            return {"stance": "Wait"}, {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}

        parsed, _ = assessment_pipeline._call_groq_with_resilience(
            "prompt", model_id="m", api_keys=["bad", "good"], timeout=5, http_fn=fake_http, sleep_fn=lambda _: None
        )
        self.assertEqual(seen_keys, ["bad", "good"])
        self.assertEqual(parsed["stance"], "Wait")

    def test_groq_non_429_final_round_does_not_raise_rate_limit_error(self):
        calls = []

        def fake_http(_prompt, *, model_id, api_key, timeout):
            calls.append((len(calls), api_key))
            if len(calls) == 1:
                raise urllib.error.HTTPError("https://api.groq.com", 429, "Rate Limited", Message(), None)
            raise urllib.error.HTTPError("https://api.groq.com", 500, "Server Error", Message(), None)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            assessment_pipeline._call_groq_with_resilience(
                "prompt", model_id="m", api_keys=["k1", "k2"], timeout=5, max_retries=1,
                http_fn=fake_http, sleep_fn=lambda _: None,
            )
        self.assertEqual(ctx.exception.code, 500)

    def test_numeric_check_flags_ungrounded_price_when_cited_obs_has_no_close(self):
        bundle = {
            "bundle_id": "AAPL-2026-12-04-0123456789ab",
            "ticker": "AAPL",
            "session_date": "2026-12-04",
            "cutoff": "2026-12-04T23:30:00+00:00",
            "market": {"status": "ok", "observations": [], "returns": {}},
            "articles": [{"id": "a1", "title": "Apple launches product at $499", "summary": "No percent."}],
            "events": [{"id": "e1", "text": "Launch", "article_ids": ["a1"]}],
        }
        entry = {"text": "Price hit $999 and jumped 5%.", "evidence_ids": ["obs-missing", "a1"]}
        errs = assessment_pipeline._check_entry_numeric_consistency(
            entry, bundle, {"obs-missing": {"close": None}}, {"a1": bundle["articles"][0]}
        )
        self.assertEqual(errs, ["numeric_mismatch_price:$999.00", "numeric_mismatch_pct:5%"])

    def test_publish_z_timestamps_and_rollback_path_traversal_and_prune(self):
        report = {
            "started_at": "2026-12-09T23:31:00Z",
            "finished_at": "2026-12-09T23:35:00Z",
            "window": {"from": "2026-12-08", "to": "2026-12-10"},
        }
        self.assertEqual(publish_research.session_for_collection(report), date(2026, 12, 9))

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                publish_research.rollback_ticker(tmp, "AAPL", target_bundle_id="../secret")

            tdir = Path(tmp) / "research" / "v1" / "AAPL"
            bdir = tdir / "bundles"
            bdir.mkdir(parents=True)
            keep_id = "AAPL-2026-12-04-aaaaaaaaaaaa"
            old_id = "AAPL-2026-12-04-bbbbbbbbbbbb"
            (bdir / f"{keep_id}.json").write_text("{}", encoding="utf-8")
            (bdir / f"{old_id}.json").write_text("{}", encoding="utf-8")
            (tdir / "index.json").write_text(
                json.dumps({"schema_version": 1, "ticker": "AAPL", "sessions": [
                    {"session_date": "2026-12-04", "bundle_id": keep_id, "path": f"bundles/{keep_id}.json"}
                ]}),
                encoding="utf-8",
            )
            (tdir / ".history.json").write_text(
                json.dumps({"schema_version": 1, "ticker": "AAPL", "revisions": [
                    {"bundle_id": old_id, "session_date": "2026-12-04", "sessions": []}
                ]}),
                encoding="utf-8",
            )
            res = publish_research.prune_superseded_bundles(tmp, "AAPL", keep_per_session=0)
            self.assertEqual(res["removed"], [old_id])
            self.assertTrue((bdir / f"{keep_id}.json").is_file())
            self.assertFalse((bdir / f"{old_id}.json").is_file())

    def test_prune_strips_missing_history_and_rollback_validates_and_shares_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            pub = Path(tmp) / "pub"
            shad = Path(tmp) / "shadow"
            tdir = pub / "research" / "v1" / "AAPL"
            bdir = tdir / "bundles"
            bdir.mkdir(parents=True)
            keep_id = "AAPL-2026-12-04-aaaaaaaaaaaa"
            gone_id = "AAPL-2026-12-06-cccccccccccc"
            (bdir / f"{keep_id}.json").write_text("{}", encoding="utf-8")
            (tdir / "index.json").write_text(
                json.dumps({"schema_version": 1, "ticker": "AAPL", "sessions": [
                    {"session_date": "2026-12-04", "bundle_id": keep_id, "path": f"bundles/{keep_id}.json"}
                ]}),
                encoding="utf-8",
            )
            (tdir / ".history.json").write_text(
                json.dumps({"schema_version": 1, "ticker": "AAPL", "revisions": [
                    {"bundle_id": keep_id, "session_date": "2026-12-04", "sessions": [
                        {"session_date": "2026-12-06", "bundle_id": gone_id, "path": f"bundles/{gone_id}.json"},
                        {"session_date": "2026-12-04", "bundle_id": keep_id, "path": f"bundles/{keep_id}.json"},
                    ]}
                ]}),
                encoding="utf-8",
            )
            # Rollback refuses missing bundle and creates no dotfile lock in publish_dir when shadow_dir is None.
            with self.assertRaises(FileNotFoundError):
                publish_research.rollback_ticker(pub, "AAPL")
            self.assertFalse((tdir / ".rollback.lock").exists())

            # Holding shared per-ticker lock blocks rollback_ticker.
            ticker_lock = shad / "locks" / "AAPL.lock"
            ticker_lock.parent.mkdir(parents=True, exist_ok=True)
            ticker_lock.write_text("busy", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                publish_research.rollback_ticker(pub, "AAPL", shadow_dir=shad)
            ticker_lock.unlink()

            # Prune strips references to already-deleted bundles from .history.json.
            publish_research.prune_superseded_bundles(pub, "AAPL", keep_per_session=1)
            cleaned = json.loads((tdir / ".history.json").read_text(encoding="utf-8"))
            self.assertEqual([s["bundle_id"] for s in cleaned["revisions"][0]["sessions"]], [keep_id])

    def test_publish_batch_loads_next_month_shard_for_month_end_utc7_rollover(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snap_base = root / "news_with_sentiment.json"
            snap_base.write_text("{}", encoding="utf-8")
            (root / "news_with_sentiment.2026-07.json").write_text("{}", encoding="utf-8")
            (root / "news_with_sentiment.2026-08.json").write_text(
                json.dumps({
                    "m1": {
                        "title": "Apple posts late-day July 31 update",
                        "summary": "Apple announced a supply update after 4pm ET.",
                        "pubDate": "2026-08-01 03:30:00",
                        "publisher": "Yahoo",
                        "link": "https://example.com/m1",
                        "affected_tickers": ["AAPL"],
                        "sentiment": "Neutral",
                        "sentiment_score": 0.9,
                    }
                }),
                encoding="utf-8",
            )
            summary = publish_research.publish_batch(
                tickers=["AAPL"],
                session_dates=["2026-07-31"],
                cutoff="2026-08-01T05:30:00+07:00",
                publish_dir=root / "pub",
                shadow_dir=root / "shadow",
                snapshot_path=snap_base,
                market_provider="fixture",
                llm_client=lambda *_a, **_kw: {"stance": "Insufficient evidence"},
                llm_delay_seconds=0,
                market_delay_seconds=0,
            )
            bundle_path = Path(summary["results"][0]["public_bundle_path"])
            bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
            self.assertEqual([a["id"] for a in bundle["articles"]], ["m1"])


class AuditIngestionAndEvalFixesTests(unittest.TestCase):
    def test_collect_news_stamps_first_observed_at_and_preserves_existing(self):
        articles = {
            "legacy": {
                "title": "Legacy article",
                "summary": "s",
                "pubDate": "2026-12-01 10:00:00",
                "publisher": "Yahoo",
                "link": "https://ex/legacy",
                "affected_tickers": ["AAPL"],
            }
        }
        row = {"id": 1, "headline": "Apple update", "summary": "s", "datetime": 1700000000, "source": "Yahoo", "url": "https://ex/1"}
        collect_news.merge(articles, "AAPL", [row], observed_at="2026-12-23T06:30:00+07:00")
        self.assertEqual(articles["1"]["first_observed_at"], "2026-12-23T06:30:00+07:00")
        collect_news.merge(articles, "MSFT", [row], observed_at="2026-12-24T06:30:00+07:00")
        self.assertEqual(articles["1"]["first_observed_at"], "2026-12-23T06:30:00+07:00")
        self.assertEqual(articles["1"]["affected_tickers"], ["AAPL", "MSFT"])

        legacy_row = {"id": "legacy", "headline": "Legacy article", "summary": "s", "datetime": 1700000000, "source": "Yahoo", "url": "https://ex/legacy"}
        collect_news.merge(articles, "MSFT", [legacy_row], observed_at="2026-12-24T06:30:00+07:00")
        self.assertNotIn("first_observed_at", articles["legacy"])
        self.assertEqual(articles["legacy"]["affected_tickers"], ["AAPL", "MSFT"])

    def test_retry_after_http_date_and_caps_at_120(self):
        future = (datetime.now(timezone.utc) + timedelta(seconds=500)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        self.assertEqual(collect_news._retry_after_seconds({"Retry-After": future}, 0, status_code=429), 120)
        self.assertEqual(collect_news._retry_after_seconds({}, 2, status_code=503), 4)
        self.assertEqual(collect_news._retry_after_seconds({"Retry-After": "invalid"}, 1, status_code=429), 60)

    def test_detect_anomalies_uses_ny_session_date(self):
        # Saturday 06:31 ICT is Friday 18:31 EST -> weekday!
        fri_us_report = {
            "started_at": "2026-12-19T06:31:00+07:00",
            "window": {"from": "2026-12-17", "to": "2026-12-19"},
            "by_ticker": {
                "AAPL": {"fetched_rows": 0, "new_articles": 0, "capped_days": [], "recovered_new": 0, "recovered_linked": 0}
            },
            "api": {"retries": 0},
        }
        anoms = run_report.detect_anomalies(fri_us_report, ())
        self.assertEqual(anoms[0]["severity"], "warn")

        # Monday 06:31 ICT is Sunday 18:31 EST -> weekend!
        sun_us_report = {**fri_us_report, "started_at": "2026-12-21T06:31:00+07:00", "window": {"from": "2026-12-19", "to": "2026-12-21"}}
        anoms_sun = run_report.detect_anomalies(sun_us_report, ())
        self.assertEqual(anoms_sun[0]["severity"], "info")

    def test_valid_reports_allows_local_v2_records_and_rejects_corrupt_json(self):
        local_line = json.dumps({"schema_version": 2, "source": "local", "execution_id": None, "attempt": 1})
        self.assertTrue(monitor_sources._valid_reports(local_line))
        self.assertFalse(monitor_sources._valid_reports("{not-json"))

    def test_clock_skew_tolerance_in_monitor_history(self):
        now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
        item = {
            "run_id": "exec-1",
            "run": {
                "databaseId": "exec-1",
                "attempt": 1,
                "event": "manual",
                "status": "completed",
                "conclusion": "success",
                "createdAt": (now + timedelta(seconds=10)).isoformat(),
                "updatedAt": (now + timedelta(seconds=20)).isoformat(),
            },
            "extra": {},
        }
        history = {"attempts": {}, "sequence": 0, "slots": {}}
        monitor_history._record_attempt(history, "github", item, [], now)
        self.assertEqual(history["sequence"], 1)

    def test_write_snapshot_skips_unchanged_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "news.json"
            rows = {"1": {"pubDate": "2026-05-01 10:00:00", "title": "A"}}
            snapshot.write_snapshot(base, rows)
            first_mtime = base.stat().st_mtime_ns
            snapshot.write_snapshot(base, rows)
            self.assertEqual(base.stat().st_mtime_ns, first_mtime)

    def test_dashboard_eval_follows_index_and_buckets_schema_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "research" / "v1" / "AAPL"
            bdir = tdir / "bundles"
            bdir.mkdir(parents=True)
            live = {
                "bundle_id": "AAPL-2026-12-04-111111111111",
                "ticker": "AAPL",
                "session_date": "2026-12-04",
                "cutoff": "2026-12-04T23:30:00+00:00",
                "assessment_status": "published",
                "market": {"observations": [], "returns": {"5": {"pct": 1.0}, "20": {"pct": 2.0}}},
                "articles": [],
                "events": [],
                "assessment": {"stance": "Wait", "horizon_sessions": 5},
                "gaps": [],
            }
            (bdir / f"{live['bundle_id']}.json").write_text(json.dumps(live), encoding="utf-8")
            (bdir / "superseded.json").write_text(json.dumps({**live, "bundle_id": "superseded"}), encoding="utf-8")
            (tdir / "index.json").write_text(
                json.dumps({"sessions": [{"session_date": "2026-12-04", "bundle_id": live["bundle_id"], "path": f"bundles/{live['bundle_id']}.json"}]}),
                encoding="utf-8",
            )
            bundles = load_bundles_from_dir(tmp)
            self.assertEqual(len(bundles), 1)
            res = evaluate_gate_a_automated(bundles)
            self.assertFalse(res["passed"])
            self.assertGreater(res["schema_failures"], 0)

    def test_translate_validates_batches_and_resumes_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inp = root / "source.json"
            out = root / "translated.json"
            ckpt = root / "translated_checkpoint.json"
            src = [
                {"Sentence": "Hello", "Sentiment": "positive"},
                {"Sentence": "World", "Sentiment": "negative"},
            ]
            inp.write_text(json.dumps(src), encoding="utf-8")
            ckpt.write_text(json.dumps([{"Sentence": "Xin chao", "Sentiment": "positive"}]), encoding="utf-8")
            seen = []

            def fake_translate(batch):
                seen.append(batch)
                return [{"Sentence": "The gioi", "Sentiment": "negative"}]

            rc = translate.run_translation(inp, out, batch_size=1, translate_fn=fake_translate, sleep_fn=lambda _: None)
            self.assertEqual(rc, 0)
            self.assertEqual(len(seen), 1)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))[1]["Sentence"], "The gioi")
            self.assertFalse(ckpt.exists())


if __name__ == "__main__":
    unittest.main()
