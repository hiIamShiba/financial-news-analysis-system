import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch

from src.app import dashboard_market, publish_research
from src.app.assessment_pipeline import GroqRateLimitError, find_shadow_leakage


class CollectionSessionTests(unittest.TestCase):
    def test_manual_cutoff_follows_new_york_daylight_saving(self):
        self.assertEqual(publish_research._default_cutoff("2026-07-06"), "2026-07-07T05:30:00+07:00")
        self.assertEqual(publish_research._default_cutoff("2026-12-07"), "2026-12-08T06:30:00+07:00")

    def test_latest_covered_close(self):
        cases = (
            # Delayed Vietnam run, U.S. premarket, summer DST, weekend, holiday, early close.
            ("2026-12-10T08:25:00+07:00", "2026-12-09"),
            ("2026-12-09T07:51:00-05:00", "2026-12-08"),
            ("2026-08-12T20:01:00+00:00", "2026-08-12"),
            ("2026-12-13T18:00:00-05:00", "2026-12-11"),
            ("2026-12-25T18:00:00-05:00", "2026-12-24"),
            ("2026-11-27T13:01:00-05:00", "2026-11-27"),
            ("2026-11-27T12:59:00-05:00", "2026-11-25"),
            ("2027-12-31T17:00:00-05:00", "2027-12-31"),
        )
        for timestamp, expected in cases:
            with self.subTest(timestamp=timestamp):
                report = {"started_at": timestamp, "finished_at": timestamp,
                          "window": {"from": expected, "to": timestamp[:10]}}
                self.assertEqual(publish_research.session_for_collection(report).isoformat(), expected)

    def test_query_must_start_after_close_and_cover_session(self):
        report = {"started_at": "2026-12-09T15:59:00-05:00",
                  "finished_at": "2026-12-09T16:05:00-05:00",
                  "window": {"from": "2026-12-08", "to": "2026-12-10"}}
        self.assertIsNone(publish_research.session_for_collection(report))
        report.update(started_at=report["finished_at"], window={"from": "2026-12-10", "to": "2026-12-10"})
        self.assertIsNone(publish_research.session_for_collection(report))


    def test_cli_uses_actual_completion_and_skips_fresh_session_on_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root / "run.json"
            finished = "2026-12-10T10:55:13+07:00"
            report.write_text(json.dumps({"started_at": "2026-12-10T10:47:00+07:00",
                                         "finished_at": finished,
                                         "window": {"from": "2026-12-08", "to": "2026-12-10"}}))
            args = ["--collection-report", str(report), "--publish-dir", tmp, "--tickers", "AAPL"]
            directory = root / "research/v1/AAPL"
            directory.mkdir(parents=True)
            with patch.object(publish_research, "publish_batch", return_value={"telemetry": {}}) as batch:
                self.assertEqual(publish_research.main(args), 0)
                self.assertEqual(batch.call_args.kwargs["session_dates"], ["2026-12-09"])
                self.assertEqual(batch.call_args.kwargs["cutoff"], finished)
                (directory / "index.json").write_text(json.dumps({
                    "sessions": [{"session_date": "2026-12-09", "path": "report.json"}]}))
                (directory / "report.json").write_text(json.dumps({
                    "assessment_status": "published", "collection_at": finished, "gaps": [],
                    "market": {"returns": {"5": {"pct": 0}, "20": {"pct": 1}}}}))
                self.assertEqual(publish_research.main(args), 0)
                batch.assert_called_once()


class MarketHistoryRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.directory = self.root / "research/v1/AAPL"
        days = dashboard_market.trading_days_in_range(date(2026, 11, 18), date(2026, 12, 23))
        self.rows = [{"session_date": day.isoformat(), "close": 100 + i} for i, day in enumerate(days)]
        self.day = days[-1]
        self.cutoff = "2026-12-23T18:35:00-05:00"
        self.prior = dashboard_market.get_session_market(
            "AAPL", "2026-12-22", "2026-12-22T18:35:00-05:00",
            provider="yfinance", observations_override=self.rows[:-1],
        )
        self.incomplete = self.rows[:-2] + self.rows[-1:]

    def test_missing_previous_close_recovered_from_prior_publication(self):
        bundle_id = "AAPL-2026-12-22-0123456789ab"
        entry = {"bundle_id": bundle_id, "session_date": "2026-12-22", "path": f"bundles/{bundle_id}.json"}
        (self.directory / "bundles").mkdir(parents=True)
        (self.directory / "index.json").write_text(json.dumps({"sessions": [entry]}))
        (self.directory / entry["path"]).write_text(json.dumps({
            **entry, "ticker": "AAPL", "market": self.prior,
        }))
        calls = []

        def model(prompt, model_id, timeout):
            payload = json.loads(prompt.split("INPUT BUNDLE:\n", 1)[1])
            calls.append(payload["return_claims"])
            return {
                "ticker": "AAPL", "bundle_id": payload["bundle_id"], "stance": "Insufficient evidence",
                "horizon_sessions": 5, "reasons": payload["return_claims"], "counterevidence": [],
                "limitations": ["No qualifying events."], "reconsideration": "Check for new events.",
            }, {}

        with patch.object(dashboard_market, "_fetch_yfinance_series", return_value=(self.incomplete, "yf")):
            result = publish_research.publish_ticker_session(
                "AAPL", self.day, self.cutoff, publish_dir=self.root, shadow_dir=self.root / "shadow",
                market_provider="yfinance", snapshot={}, llm_client=model, allow_public_stance=True,
            )
        public = json.loads(Path(result["public_bundle_path"]).read_text(encoding="utf-8"))
        market = public["market"]
        self.assertTrue(result["valid_report"])
        self.assertIsNone(result["market_error"])
        self.assertEqual(market["status"], "ok")
        self.assertEqual(market["observations"][-2], self.prior["observations"][-1])
        self.assertIn("restored:2026-12-22", market["revision"])
        self.assertEqual(len(calls[0]), 2)
        for horizon in (5, 20):
            expected = (self.rows[-1]["close"] / self.rows[-1-horizon]["close"] - 1) * 100
            self.assertAlmostEqual(market["returns"][str(horizon)]["pct"], expected, places=5)

    def test_rejects_incompatible_or_future_history_and_never_supplies_target(self):
        for field, value, index in (
            ("close", 999, -2), ("basis", "raw", -1), ("provider", "fixture", -1),
            ("fetched_at", "2026-12-24T18:00:00-05:00", -1), ("id", "px:V:2026-12-22:close", -1),
        ):
            with self.subTest(field=field), patch.dict(self.prior["observations"][index], {field: value}), \
                    patch.object(dashboard_market, "_fetch_yfinance_series", return_value=(self.incomplete, "yf")):
                market = dashboard_market.get_session_market(
                    "AAPL", self.day, self.cutoff, provider="yfinance", prior_market=self.prior,
                )
                self.assertIsNone(market["returns"]["5"]["pct"])
                self.assertEqual(market["status"], "partial")
        with patch.object(dashboard_market, "_fetch_yfinance_series", return_value=(self.rows[:-1], "yf")):
            market = dashboard_market.get_session_market(
                "AAPL", self.day, self.cutoff, provider="yfinance", prior_market=self.prior,
            )
            self.assertIsNone(market["returns"]["5"]["pct"])
            self.assertEqual(market["gaps"][0]["code"], "missing_session_bar")

    def test_malformed_prior_timestamps_preserve_the_fresh_partial_series(self):
        args = ("AAPL", self.day.isoformat(), self.cutoff)
        last = self.prior["observations"][-1]
        with patch.object(dashboard_market, "_fetch_yfinance_series", return_value=(self.incomplete, "yf")):
            fresh = dashboard_market.get_session_market(*args, provider="yfinance")
            self.assertEqual(fresh["status"], "partial")
            for record, field in ((self.prior, "as_of"), (last, "observed_at"), (last, "fetched_at")):
                for value in (123, None, "invalid", "0001-01-01T00:00:00+00:00"):
                    with self.subTest(field=field, value=value), patch.dict(record, {field: value}):
                        market, _, error = publish_research._fetch_market_snapshot(
                            *args, market_provider="yfinance", prior_market=self.prior,
                        )
                        self.assertIsNone(error)
                        self.assertEqual(market, fresh)

    def test_rate_limit_allows_market_abstention_without_reopening_the_circuit(self):
        with patch.object(dashboard_market, "_fetch_yfinance_series", side_effect=[
            (self.rows, "yf"), (self.incomplete, "yf"), (self.rows, "yf"),
        ]), patch("src.app.assessment_pipeline._invoke_client", side_effect=GroqRateLimitError("limited")) as invoke:
            batch = publish_research.publish_batch(
                ["MSFT", "AAPL", "NVDA"], [self.day], cutoff=self.cutoff,
                publish_dir=self.root, shadow_dir=self.root / "shadow", market_provider="yfinance",
                market_delay_seconds=0, snapshot={}, llm_client=object(), allow_public_stance=True,
            )
        invoke.assert_called_once()
        first, partial, last = batch["results"]
        self.assertTrue(first["llm_rate_limited"])
        self.assertTrue(last["llm_rate_limited"])
        self.assertEqual(last["llm_calls"], 0)
        self.assertEqual(partial["llm_calls"], 0)
        self.assertFalse(partial["llm_rate_limited"])
        self.assertTrue(partial["valid_report"])
        public = json.loads(Path(partial["public_bundle_path"]).read_text(encoding="utf-8"))
        self.assertEqual(public["assessment_status"], "published")
        self.assertEqual(public["assessment"]["stance"], "Insufficient evidence")
        self.assertNotIn("provider_rate_limited", [gap["code"] for gap in public["gaps"]])
        failures = batch["telemetry"]["provider_failures"]
        self.assertEqual([f["provider"] for f in failures if f["ticker"] == "AAPL"], ["market"])

    def test_cached_rate_limit_does_not_block_a_market_abstention(self):
        def publish():
            return publish_research.publish_ticker_session(
                "AAPL", self.day, self.cutoff, publish_dir=self.root, shadow_dir=self.root / "shadow",
                market_provider="yfinance", snapshot={}, allow_public_stance=True, skip_llm_reason="limited",
            )

        with patch.object(dashboard_market, "_fetch_yfinance_series", return_value=(self.incomplete, "yf")):
            # Recreate an unavailable report saved by the previous publisher for the same inputs.
            with patch.object(publish_research, "missing_market_returns", return_value=[]):
                original = publish()
            self.assertEqual(original["assessment_status"], "unavailable")
            repaired = publish()
            self.assertFalse(repaired["cache_hit"])
            self.assertEqual(repaired["stance"], "Insufficient evidence")
            self.assertTrue(publish()["cache_hit"])

    def test_unresolved_gap_abstains_without_model_preserves_warning_and_retries(self):
        with patch.object(dashboard_market, "_fetch_yfinance_series", return_value=(self.incomplete, "yf")), \
                patch("src.app.assessment_pipeline._invoke_client") as invoke:
            batch = publish_research.publish_batch(
                ["AAPL"], [self.day], cutoff=self.cutoff, publish_dir=self.root, shadow_dir=self.root / "shadow",
                market_provider="yfinance", snapshot={}, llm_client=object(), allow_public_stance=True,
            )
        invoke.assert_not_called()
        telemetry = batch["telemetry"]
        self.assertEqual(telemetry["llm_calls"], 0)
        self.assertEqual(telemetry["invalid_reports"], 0)
        self.assertEqual(telemetry["provider_failures"][0]["provider"], "market")
        self.assertEqual(batch["results"][0]["stance"], "Insufficient evidence")
        self.assertTrue(publish_research.needs_post_close_report(self.directory, self.day))

    def test_same_session_missing_close_recovered_from_prior_same_session_history(self):
        complete_same = dashboard_market.get_session_market(
            "AAPL", self.day, "2026-12-23T18:35:00-05:00",
            provider="yfinance", observations_override=self.rows,
        )
        partial_same = dashboard_market.get_session_market(
            "AAPL", self.day, "2026-12-23T20:00:00-05:00",
            provider="yfinance", observations_override=self.rows[:-1],
        )
        self.assertEqual(complete_same["status"], "ok")
        self.assertEqual(partial_same["status"], "partial")

        ok_id = "AAPL-2026-12-23-aaaaaaaaaaaa"
        bad_id = "AAPL-2026-12-23-bbbbbbbbbbbb"
        (self.directory / "bundles").mkdir(parents=True)
        (self.directory / "bundles" / f"{ok_id}.json").write_text(json.dumps({
            "bundle_id": ok_id, "ticker": "AAPL", "session_date": "2026-12-23",
            "assessment_status": "unavailable", "market": complete_same,
        }))
        (self.directory / "bundles" / f"{bad_id}.json").write_text(json.dumps({
            "bundle_id": bad_id, "ticker": "AAPL", "session_date": "2026-12-23",
            "assessment_status": "published", "market": partial_same,
        }))
        (self.directory / "index.json").write_text(json.dumps({
            "sessions": [{"session_date": "2026-12-23", "bundle_id": bad_id, "path": f"bundles/{bad_id}.json"}],
        }))
        (self.directory / ".history.json").write_text(json.dumps({
            "schema_version": 1, "ticker": "AAPL",
            "revisions": [{
                "recorded_at": "2026-12-23T20:00:00-05:00", "bundle_id": bad_id, "session_date": "2026-12-23",
                "sessions": [{"session_date": "2026-12-23", "bundle_id": ok_id, "path": f"bundles/{ok_id}.json"}],
            }],
        }))

        calls = []

        def model(prompt, model_id, timeout):
            payload = json.loads(prompt.split("INPUT BUNDLE:\n", 1)[1])
            calls.append(payload["return_claims"])
            return {
                "ticker": "AAPL", "bundle_id": payload["bundle_id"], "stance": "Insufficient evidence",
                "horizon_sessions": 5, "reasons": payload["return_claims"], "counterevidence": [],
                "limitations": ["No qualifying events."], "reconsideration": "Check for new events.",
            }, {}

        retry_cutoff = "2026-12-23T21:00:00-05:00"
        with patch.object(dashboard_market, "_fetch_yfinance_series", return_value=(self.rows[:-1], "yf")):
            result = publish_research.publish_ticker_session(
                "AAPL", self.day, retry_cutoff, publish_dir=self.root, shadow_dir=self.root / "shadow",
                market_provider="yfinance", snapshot={}, llm_client=model, allow_public_stance=True,
            )
        public = json.loads(Path(result["public_bundle_path"]).read_text(encoding="utf-8"))
        market = public["market"]
        self.assertTrue(result["valid_report"])
        self.assertIsNone(result["market_error"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(calls[0]), 2)
        self.assertEqual(market["status"], "ok")
        self.assertEqual(market["observations"][-1], complete_same["observations"][-1])
        self.assertIn("restored:2026-12-23", market["revision"])
        for horizon in (5, 20):
            expected = (self.rows[-1]["close"] / self.rows[-1 - horizon]["close"] - 1) * 100
            self.assertAlmostEqual(market["returns"][str(horizon)]["pct"], expected, places=5)

        # Negative safety checks for same-session recovery.
        with patch.object(dashboard_market, "_fetch_yfinance_series", return_value=(self.rows[:-1], "yf")):
            # Overlapping close mismatch (split/revision).
            split_prior = json.loads(json.dumps(complete_same))
            split_prior["observations"][-2]["close"] = 999.0
            bad_split = dashboard_market.get_session_market(
                "AAPL", self.day, retry_cutoff, provider="yfinance", prior_market=split_prior,
            )
            self.assertEqual(bad_split["status"], "partial")
            self.assertIsNone(bad_split["returns"]["5"]["pct"])

            # Pre-close prior snapshot.
            preclose_prior = json.loads(json.dumps(complete_same))
            preclose_prior["as_of"] = "2026-12-23T15:59:00-05:00"
            bad_preclose = dashboard_market.get_session_market(
                "AAPL", self.day, retry_cutoff, provider="yfinance", prior_market=preclose_prior,
            )
            self.assertEqual(bad_preclose["status"], "partial")

            # Future prior snapshot beyond cutoff.
            future_prior = json.loads(json.dumps(complete_same))
            future_prior["as_of"] = "2026-12-23T22:00:00-05:00"
            bad_future = dashboard_market.get_session_market(
                "AAPL", self.day, retry_cutoff, provider="yfinance", prior_market=future_prior,
            )
            self.assertEqual(bad_future["status"], "partial")

            # Earlier session can never supply the target session's close.
            bad_earlier = dashboard_market.get_session_market(
                "AAPL", self.day, retry_cutoff, provider="yfinance", prior_market=self.prior,
            )
            self.assertEqual(bad_earlier["status"], "partial")
            self.assertEqual(bad_earlier["gaps"][0]["code"], "missing_session_bar")


def _market_fn(ticker, session_date, as_of):
    dates = [f"2026-11-{d:02d}" for d in range(10, 31)]
    observations = [
        {
            "id": f"px:{ticker}:{d}:close",
            "observed_at": f"{d}T16:00:00-05:00",
            "fetched_at": as_of,
            "session_date": d,
            "close": round(150.0 + idx, 2),
            "currency": "USD",
            "basis": "split_adjusted_close",
            "provider": "fixture",
        }
        for idx, d in enumerate(dates)
    ]
    observations[-1]["id"] = f"px:{ticker}:{session_date}:close"
    observations[-1]["session_date"] = session_date
    observations[-1]["observed_at"] = f"{session_date}T16:00:00-05:00"
    observations[-1]["close"] = 180.00
    s5 = observations[-6]
    s20 = observations[0]
    return {
        "ticker": ticker,
        "session_date": session_date,
        "as_of": as_of,
        "status": "ok",
        "observations": observations,
        "returns": {
            "5": {"pct": round((180.0 / s5["close"] - 1.0) * 100.0, 2), "start_id": s5["id"], "end_id": observations[-1]["id"]},
            "20": {"pct": round((180.0 / s20["close"] - 1.0) * 100.0, 2), "start_id": s20["id"], "end_id": observations[-1]["id"]},
        },
        "gaps": [],
        "revision": "test-mkt-1",
    }


def _snapshot_data():
    return {
        "art-03": {
            "title": "Apple unveils foldable prototype in Asia",
            "summary": "Apple tested supply chain capacity for foldable screens.",
            "pubDate": "2026-12-03 21:00:00",
            "publisher": "Yahoo",
            "link": "https://example.com/03",
            "affected_tickers": ["AAPL"],
            "sentiment": "Positive",
            "sentiment_score": 0.85,
            "sentiment_model": "finbert-v1",
            "first_observed_at": "2026-12-04T08:00:00+07:00",
        },
        "art-04": {
            "title": "Apple foldable update clarifies launch timeline",
            "summary": "Apple confirmed Q2 launch timing.",
            "pubDate": "2026-12-04 21:00:00",
            "publisher": "Yahoo",
            "link": "https://example.com/04",
            "affected_tickers": ["AAPL"],
            "sentiment": "Positive",
            "sentiment_score": 0.90,
            "sentiment_model": "finbert-v1",
            "first_observed_at": "2026-12-05T08:00:00+07:00",
        },
    }


def _fake_llm_factory(calls_counter):
    def _client(prompt, model_id, timeout):
        calls_counter.append(model_id)
        payload = json.loads(prompt.split("INPUT BUNDLE:\n", 1)[1])
        obs_id = payload["key_observations"][-1]["id"]
        art_id = payload["articles"][0]["id"]
        return (
            {
                "ticker": payload["ticker"],
                "bundle_id": payload["bundle_id"],
                "stance": "Wait",
                "horizon_sessions": 5,
                "reasons": [
                    {
                        "text": "Closed at $180.00 while launch details remain mixed.",
                        "evidence_ids": [obs_id, art_id],
                    }
                ],
                "counterevidence": [
                    {
                        "text": "Positive sentiment supports upside if demand holds.",
                        "evidence_ids": [art_id],
                    }
                ],
                "limitations": ["Headline excerpt only."],
                "reconsideration": "Revisit after launch pricing is disclosed.",
            },
            {"prompt_tokens": 120, "completion_tokens": 60, "total_tokens": 180},
        )
    return _client


class PublishResearchTests(unittest.TestCase):
    def _publish_with_percentage_error(self, outcome):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        prompts, sleeps = [], []
        model = _fake_llm_factory([])

        def fake_http(prompt, *, model_id, api_key, timeout):
            prompts.append(prompt)
            if len(prompts) == 2 and outcome == "limited":
                raise GroqRateLimitError("rate limited")
            candidate, usage = model(prompt, model_id, timeout)
            if len(prompts) == 1 or outcome == "invalid":
                candidate["reasons"][0]["text"] = "Unverified figure of 47.25%."
            else:
                payload = json.loads(prompt.split("INPUT BUNDLE:\n", 1)[1])
                candidate["reasons"] = payload["return_claims"]
            if outcome == "bad_citation":
                candidate["reasons"][0]["evidence_ids"].append("missing")
            return candidate, usage

        output = io.StringIO()
        with patch("src.app.assessment_pipeline._call_groq_http", side_effect=fake_http), \
                patch.dict(os.environ, MONITOR_RESEARCH_SUMMARY="summary"), redirect_stdout(output):
            batch = publish_research.publish_batch(
                tickers=["AAPL"], session_dates=["2026-12-03"], cutoff="2026-12-04T08:17:00+07:00",
                publish_dir=root / "public", shadow_dir=root / "private", market_fn=_market_fn,
                snapshot=_snapshot_data(), api_key="fixture", allow_public_stance=True,
                collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
                llm_delay_seconds=65, sleep_fn=sleeps.append,
            )
        result = batch["results"][0]
        public = Path(result["public_bundle_path"]).read_text(encoding="utf-8")
        self.assertEqual(find_shadow_leakage(json.loads(public)), [])
        self.assertNotIn("47.25%", public)
        self.assertNotIn("Unverified figure", output.getvalue())
        self.assertEqual(batch["telemetry"]["llm_calls"], len(prompts))
        self.assertEqual(sleeps, [65] if len(prompts) > 1 else [])
        return batch, prompts, output.getvalue()

    def test_percentage_correction_revalidates_counts_both_calls_and_limits_logs(self):
        batch, prompts, log = self._publish_with_percentage_error("corrected")
        self.assertEqual(len(prompts), 2)
        self.assertIn("numeric_mismatch_pct:47.25%", prompts[1])
        self.assertEqual(prompts[0].split("INPUT BUNDLE:")[1], prompts[1].split("INPUT BUNDLE:")[1])
        self.assertEqual(batch["telemetry"]["invalid_reports"], 0)
        self.assertEqual(batch["telemetry"]["token_usage"]["total_tokens"], 360)
        self.assertEqual(batch["results"][0]["stance"], "Wait")
        events = [json.loads(line) for line in log.splitlines()]
        self.assertEqual([e["total_tokens"] for e in events[:-1]], [180, 180])
        self.assertEqual(events[-1], {
            "bundle_id": batch["results"][0]["bundle_id"],
            "percentage_errors": ["numeric_mismatch_pct:47.25%"],
            "correction_accepted": True,
        })

    def test_bad_or_rate_limited_correction_preserves_abstention_without_a_third_call(self):
        for outcome in ("invalid", "limited", "bad_citation"):
            with self.subTest(outcome=outcome):
                batch, prompts, _ = self._publish_with_percentage_error(outcome)
                self.assertEqual(len(prompts), 1 if outcome == "bad_citation" else 2)
                self.assertEqual(batch["telemetry"]["invalid_reports"], 1)
                self.assertEqual(batch["results"][0]["stance"], "Insufficient evidence")
                self.assertEqual(batch["results"][0]["llm_rate_limited"], outcome == "limited")

    def test_idempotent_publish_preserves_bundle_and_skips_repeat_llm(self):
        with tempfile.TemporaryDirectory() as tmp:
            pub_dir = Path(tmp) / "published"
            shad_dir = Path(tmp) / "shadow"
            calls = []
            llm = _fake_llm_factory(calls)

            first = publish_research.publish_ticker_session(
                "AAPL",
                "2026-12-03",
                "2026-12-04T08:17:00+07:00",
                publish_dir=pub_dir,
                shadow_dir=shad_dir,
                market_fn=_market_fn,
                snapshot=_snapshot_data(),
                collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
                llm_client=llm,
                allow_public_stance=False,
            )
            self.assertEqual(first["status"], "published")
            self.assertEqual(first["assessment_status"], "withheld")
            self.assertEqual(len(calls), 1)

            index_bytes = (pub_dir / "research" / "v1" / "AAPL" / "index.json").read_bytes()
            bundle_bytes = Path(first["public_bundle_path"]).read_bytes()
            self.assertEqual(find_shadow_leakage(json.loads(bundle_bytes)), [])

            second = publish_research.publish_ticker_session(
                "AAPL",
                "2026-12-03",
                "2026-12-04T08:17:00+07:00",
                publish_dir=pub_dir,
                shadow_dir=shad_dir,
                market_fn=_market_fn,
                snapshot=_snapshot_data(),
                collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
                llm_client=llm,
                allow_public_stance=False,
            )
            self.assertEqual(second["status"], "cached")
            self.assertTrue(second["cache_hit"])
            self.assertEqual(len(calls), 1)
            self.assertEqual((pub_dir / "research" / "v1" / "AAPL" / "index.json").read_bytes(), index_bytes)
            self.assertEqual(Path(first["public_bundle_path"]).read_bytes(), bundle_bytes)

    def test_lockfile_guard_and_rollback_and_partial_failure_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            pub_dir = Path(tmp) / "published"
            shad_dir = Path(tmp) / "shadow"
            calls = []
            llm = _fake_llm_factory(calls)

            # Publish day 1
            r1 = publish_research.publish_ticker_session(
                "AAPL", "2026-12-03", "2026-12-04T08:17:00+07:00",
                publish_dir=pub_dir, shadow_dir=shad_dir,
                market_fn=_market_fn, snapshot=_snapshot_data(),
                collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
                llm_client=llm,
            )
            # Publish day 2
            r2 = publish_research.publish_ticker_session(
                "AAPL", "2026-12-04", "2026-12-05T08:17:00+07:00",
                publish_dir=pub_dir, shadow_dir=shad_dir,
                market_fn=_market_fn, snapshot=_snapshot_data(),
                collection_status={"status": "ok", "collection_at": "2026-12-05T08:17:00+07:00"},
                llm_client=llm,
            )
            idx_path = pub_dir / "research" / "v1" / "AAPL" / "index.json"
            self.assertEqual(len(json.loads(idx_path.read_text())["sessions"]), 2)

            # Lockfile prevents concurrent write
            lock_path = shad_dir / "locks" / "AAPL_2026-12-04.lock"
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            lock_path.write_text("busy", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                publish_research.publish_ticker_session(
                    "AAPL", "2026-12-04", "2026-12-05T08:17:00+07:00",
                    publish_dir=pub_dir, shadow_dir=shad_dir,
                    market_fn=_market_fn, snapshot=_snapshot_data(),
                    collection_status={"status": "ok", "collection_at": "2026-12-05T08:17:00+07:00"},
                    llm_client=llm,
                )
            lock_path.unlink()

            # Rollback restores previous index while keeping immutable bundles
            publish_research.rollback_ticker(pub_dir, "AAPL")
            rolled = json.loads(idx_path.read_text())
            self.assertEqual([s["bundle_id"] for s in rolled["sessions"]], [r1["bundle_id"]])
            self.assertTrue(Path(r2["public_bundle_path"]).is_file())

    def test_batch_telemetry_and_budget_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            pub_dir = Path(tmp) / "published"
            shad_dir = Path(tmp) / "shadow"
            calls = []
            snapshot = _snapshot_data()
            snapshot["art-03"]["first_observed_at"] = "2026-12-04T06:00:00+07:00"
            batch = publish_research.publish_batch(
                tickers=["AAPL"],
                session_dates=["2026-12-03", "2026-12-04"],
                publish_dir=pub_dir,
                shadow_dir=shad_dir,
                market_fn=_market_fn,
                snapshot=snapshot,
                collection_status={"status": "ok", "collection_at": "2026-12-05T18:00:00+07:00"},
                llm_client=_fake_llm_factory(calls),
                daily_budget_usd=0.00001,
            )
            tel = batch["telemetry"]
            self.assertEqual(tel["covered_tickers"], ["AAPL"])
            self.assertEqual(tel["llm_calls"], 2)
            self.assertTrue(tel["alerts"]["daily_budget_breached"])
            self.assertTrue((shad_dir / "telemetry" / "pipeline_runs.jsonl").is_file())

    def test_batch_circuit_breaker_on_groq_rate_limit_preserves_remaining_briefs(self):
        import io
        import urllib.error
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            pub_dir = Path(tmp) / "published"
            shad_dir = Path(tmp) / "shadow"
            http_calls = []

            def rate_limited_http(*args, **kwargs):
                http_calls.append(1)
                raise urllib.error.HTTPError(
                    url="https://api.groq.com/openai/v1/chat/completions",
                    code=429,
                    msg="Too Many Requests",
                    hdrs={"Retry-After": "5"},
                    fp=io.BytesIO(b"rate limit"),
                )

            with patch("src.app.assessment_pipeline._call_groq_http", side_effect=rate_limited_http):
                with patch("src.app.assessment_pipeline.time.sleep", return_value=None):
                    batch = publish_research.publish_batch(
                        tickers=["AAPL", "MSFT"],
                        session_dates=["2026-12-03"],
                        publish_dir=pub_dir,
                        shadow_dir=shad_dir,
                        market_fn=_market_fn,
                        snapshot=_snapshot_data(),
                        collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
                        api_key="test-key",
                        llm_delay_seconds=0.0,
                        sleep_fn=lambda _: None,
                    )

            # First ticker trips circuit breaker; second ticker skips Groq completely while still publishing brief.
            self.assertEqual(len(http_calls), 3)  # 1 initial + 2 retries on first ticker only
            self.assertEqual(len(batch["results"]), 2)
            self.assertEqual(batch["results"][0]["llm_calls"], 1)
            self.assertEqual(batch["results"][1]["llm_calls"], 0)
            for res in batch["results"]:
                pub = json.loads(Path(res["public_bundle_path"]).read_text(encoding="utf-8"))
                self.assertEqual(pub["assessment_status"], "unavailable")
                self.assertEqual(pub["gate_status"], "pending")
                self.assertTrue(any(g["code"] == "provider_rate_limited" for g in pub["gaps"]))
                self.assertEqual(pub["market"]["status"], "ok")

    def test_public_stance_gate_verified_flag_and_unavailable_retry_cache_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            pub_dir = Path(tmp) / "published"
            shad_dir = Path(tmp) / "shadow"
            calls = []
            llm = _fake_llm_factory(calls)

            # 1. Previously unavailable (rate-limited) bundle is retried when skip_llm_reason is None.
            skipped = publish_research.publish_ticker_session(
                "AAPL", "2026-12-03", "2026-12-04T08:17:00+07:00",
                publish_dir=pub_dir, shadow_dir=shad_dir,
                market_fn=_market_fn, snapshot=_snapshot_data(),
                collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
                llm_client=llm, allow_public_stance=True, skip_llm_reason="rate_limit",
            )
            self.assertEqual(skipped["assessment_status"], "unavailable")
            self.assertEqual(skipped["gate_status"], "pending")
            self.assertEqual(len(calls), 0)

            pending_pub = publish_research.publish_ticker_session(
                "AAPL", "2026-12-03", "2026-12-04T08:17:00+07:00",
                publish_dir=pub_dir, shadow_dir=shad_dir,
                market_fn=_market_fn, snapshot=_snapshot_data(),
                collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
                llm_client=llm, allow_public_stance=True, gate_verified=False,
            )
            self.assertEqual(pending_pub["status"], "published")
            self.assertEqual(pending_pub["assessment_status"], "published")
            self.assertEqual(pending_pub["gate_status"], "pending")
            self.assertEqual(len(calls), 1)

            # 2. Same policy hits cache.
            cached = publish_research.publish_ticker_session(
                "AAPL", "2026-12-03", "2026-12-04T08:17:00+07:00",
                publish_dir=pub_dir, shadow_dir=shad_dir,
                market_fn=_market_fn, snapshot=_snapshot_data(),
                collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
                llm_client=llm, allow_public_stance=True, gate_verified=False,
            )
            self.assertEqual(cached["status"], "cached")
            self.assertEqual(cached["gate_status"], "pending")
            self.assertEqual(len(calls), 1)

            # 3. Flipping gate_verified=True updates gate_status cleanly.
            verified = publish_research.publish_ticker_session(
                "AAPL", "2026-12-03", "2026-12-04T08:17:00+07:00",
                publish_dir=pub_dir, shadow_dir=shad_dir,
                market_fn=_market_fn, snapshot=_snapshot_data(),
                collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
                llm_client=llm, allow_public_stance=True, gate_verified=True,
            )
            self.assertEqual(verified["status"], "published")
            self.assertEqual(verified["gate_status"], "verified")
            pub_payload = json.loads(Path(verified["public_bundle_path"]).read_text(encoding="utf-8"))
            self.assertEqual(pub_payload["gate_status"], "verified")

    def test_transient_per_minute_429_cools_down_and_recovers_without_tripping_circuit(self):
        import urllib.error

        with tempfile.TemporaryDirectory() as tmp:
            pub_dir = Path(tmp) / "published"
            shad_dir = Path(tmp) / "shadow"
            calls = []
            sleeps = []
            model = _fake_llm_factory([])

            def fake_http(prompt, *, model_id, api_key, timeout):
                calls.append(1)
                if len(calls) <= 3:
                    body = json.dumps({
                        "error": {"message": "Rate limit reached for tokens per minute (TPM)."}
                    }).encode("utf-8")
                    raise urllib.error.HTTPError(
                        url="https://api.groq.com/openai/v1/chat/completions",
                        code=429,
                        msg="Too Many Requests",
                        hdrs={"x-ratelimit-reset-tokens": "15s", "x-ratelimit-remaining-tokens": "0"},
                        fp=io.BytesIO(body),
                    )
                candidate, usage = model(prompt, model_id, timeout)
                candidate["reasons"][0]["text"] = "The headline leaves demand uncertain."
                return candidate, usage

            snapshot = {
                "art-aapl": {
                    "title": "Apple unveils foldable prototype in Asia",
                    "summary": "Apple tested supply chain capacity for foldable screens.",
                    "pubDate": "2026-12-03 21:00:00",
                    "publisher": "Yahoo",
                    "link": "https://example.com/aapl",
                    "affected_tickers": ["AAPL"],
                    "sentiment": "Positive",
                    "sentiment_score": 0.85,
                    "sentiment_model": "finbert-v1",
                    "first_observed_at": "2026-12-04T08:00:00+07:00",
                },
                "art-msft": {
                    "title": "Microsoft expands cloud capacity",
                    "summary": "Microsoft added regional data center capacity.",
                    "pubDate": "2026-12-03 21:00:00",
                    "publisher": "Yahoo",
                    "link": "https://example.com/msft",
                    "affected_tickers": ["MSFT"],
                    "sentiment": "Positive",
                    "sentiment_score": 0.85,
                    "sentiment_model": "finbert-v1",
                    "first_observed_at": "2026-12-04T08:00:00+07:00",
                },
                "art-nvda": {
                    "title": "NVIDIA ships next-gen server accelerators",
                    "summary": "NVIDIA ramped production for data center customers.",
                    "pubDate": "2026-12-03 21:00:00",
                    "publisher": "Yahoo",
                    "link": "https://example.com/nvda",
                    "affected_tickers": ["NVDA"],
                    "sentiment": "Positive",
                    "sentiment_score": 0.85,
                    "sentiment_model": "finbert-v1",
                    "first_observed_at": "2026-12-04T08:00:00+07:00",
                },
            }

            with patch("src.app.assessment_pipeline._call_groq_http", side_effect=fake_http):
                batch = publish_research.publish_batch(
                    tickers=["AAPL", "MSFT", "NVDA"],
                    session_dates=["2026-12-03"],
                    cutoff="2026-12-04T08:17:00+07:00",
                    publish_dir=pub_dir,
                    shadow_dir=shad_dir,
                    market_fn=_market_fn,
                    snapshot=snapshot,
                    collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
                    api_key="test-key",
                    allow_public_stance=True,
                    llm_delay_seconds=65,
                    sleep_fn=sleeps.append,
                )

            self.assertEqual([r["llm_rate_limited"] for r in batch["results"]], [False] * 3)
            self.assertEqual([r["assessment_status"] for r in batch["results"]], ["published"] * 3)
            self.assertEqual(batch["telemetry"]["recovered_reports"], 1)
            self.assertEqual(batch["telemetry"]["provider_failures"], [])
            self.assertEqual(batch["telemetry"]["invalid_reports"], 0)
            self.assertEqual(batch["telemetry"]["llm_calls"], 4)
            self.assertEqual(batch["results"][1]["llm_calls"], 1)
            self.assertEqual(batch["results"][2]["llm_calls"], 1)
            self.assertEqual(sleeps, [15, 30, 65, 65, 65])
            self.assertEqual(batch["telemetry"]["token_usage"]["total_tokens"], 540)
            self.assertEqual(batch["telemetry"]["abstention_reasons"], {})
            self.assertEqual([r["ticker"] for r in batch["results"]], ["AAPL", "MSFT", "NVDA"])
            public = json.loads(Path(batch["results"][0]["public_bundle_path"]).read_text(encoding="utf-8"))
            self.assertEqual(public["assessment_status"], "published")
            self.assertFalse(find_shadow_leakage(public))

    def test_isolated_failures_retry_only_incomplete_reports_after_the_batch(self):
        calls, waits = [], []

        def publish(ticker, day, **kwargs):
            calls.append(ticker)
            failed = ticker == "META" or (ticker == "BRK-B" and calls.count(ticker) == 1)
            return {
                "ticker": ticker, "session_date": day, "llm_calls": 1,
                "llm_rate_limited": failed, "llm_limit_scope": "tokens_per_minute" if failed else None,
                "llm_retry_after_seconds": 1, "valid_report": not failed,
                "abstention_reasons": ["provider_rate_limited"] if failed else [],
            }

        with tempfile.TemporaryDirectory() as tmp, patch.object(
            publish_research, "publish_ticker_session", side_effect=publish,
        ):
            batch = publish_research.publish_batch(
                tickers=["META", "TSLA", "BRK-B"], session_dates=["2026-12-29"],
                shadow_dir=tmp, snapshot={}, llm_delay_seconds=65, sleep_fn=waits.append,
            )
        self.assertEqual(calls, ["META", "TSLA", "BRK-B", "META", "BRK-B"])
        self.assertEqual(waits, [65] * 4)
        telemetry = batch["telemetry"]
        self.assertEqual(telemetry["recovery_attempts"], 2)
        self.assertEqual(telemetry["recovered_reports"], 1)
        self.assertEqual(telemetry["invalid_reports"], 1)
        self.assertEqual(telemetry["abstention_reasons"], {"provider_rate_limited": 1})
        self.assertEqual([f["ticker"] for f in telemetry["provider_failures"]], ["META"])

    def test_two_consecutive_transient_429s_open_circuit_breaker(self):
        import urllib.error

        with tempfile.TemporaryDirectory() as tmp:
            pub_dir = Path(tmp) / "published"
            shad_dir = Path(tmp) / "shadow"
            calls = []
            sleeps = []

            def always_tpm(*args, **kwargs):
                calls.append(1)
                body = json.dumps({
                    "error": {"message": "Rate limit reached for tokens per minute (TPM)."}
                }).encode("utf-8")
                raise urllib.error.HTTPError(
                    url="https://api.groq.com/openai/v1/chat/completions",
                    code=429,
                    msg="Too Many Requests",
                    hdrs={"x-ratelimit-reset-tokens": "10s", "x-ratelimit-remaining-tokens": "0"},
                    fp=io.BytesIO(body),
                )

            with patch("src.app.assessment_pipeline._call_groq_http", side_effect=always_tpm):
                batch = publish_research.publish_batch(
                    tickers=["AAPL", "MSFT", "NVDA"],
                    session_dates=["2026-12-03"],
                    cutoff="2026-12-04T08:17:00+07:00",
                    publish_dir=pub_dir,
                    shadow_dir=shad_dir,
                    market_fn=_market_fn,
                    snapshot=_snapshot_data(),
                    collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
                    api_key="test-key",
                    llm_delay_seconds=5.0,
                    sleep_fn=sleeps.append,
                )

            # Two failed tickers, then one probe after cooldown. No more calls on failure.
            self.assertEqual(len(calls), 9)
            self.assertEqual(batch["telemetry"]["recovery_attempts"], 1)
            self.assertEqual(len(batch["telemetry"]["provider_failures"]), 3)
            self.assertEqual([r["llm_calls"] for r in batch["results"]], [1, 1, 0])
            self.assertTrue(all(r["llm_rate_limited"] for r in batch["results"]))

    def test_daily_quota_429_trips_circuit_after_one_call_and_logs_sanitized_diagnostics(self):
        import urllib.error

        with tempfile.TemporaryDirectory() as tmp:
            pub_dir = Path(tmp) / "published"
            shad_dir = Path(tmp) / "shadow"
            calls = []
            secret = "gsk_" + "Q" * 24

            def daily_429(*args, **kwargs):
                calls.append(1)
                body = json.dumps({
                    "error": {"message": f"Rate limit reached for tokens per day (TPD). secret={secret}"}
                }).encode("utf-8")
                raise urllib.error.HTTPError(
                    url="https://api.groq.com/openai/v1/chat/completions",
                    code=429,
                    msg="Too Many Requests",
                    hdrs={"x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "1h"},
                    fp=io.BytesIO(body),
                )

            output = io.StringIO()
            with patch("src.app.assessment_pipeline._call_groq_http", side_effect=daily_429), \
                    patch.dict(os.environ, MONITOR_RESEARCH_SUMMARY="summary"), redirect_stdout(output):
                batch = publish_research.publish_batch(
                    tickers=["AAPL", "MSFT"],
                    session_dates=["2026-12-03"],
                    cutoff="2026-12-04T08:17:00+07:00",
                    publish_dir=pub_dir,
                    shadow_dir=shad_dir,
                    market_fn=_market_fn,
                    snapshot=_snapshot_data(),
                    collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
                    api_key="test-key",
                    llm_delay_seconds=0.0,
                    sleep_fn=lambda _: None,
                )

            self.assertEqual(len(calls), 1)
            self.assertEqual([r["llm_calls"] for r in batch["results"]], [1, 0])
            raw_log = output.getvalue()
            self.assertNotIn(secret, raw_log)
            self.assertNotIn("INPUT BUNDLE", raw_log)
            events = [json.loads(line) for line in raw_log.splitlines() if line.strip()]
            self.assertEqual(len(events), 2)
            self.assertEqual(events[0]["event"], "provider_error")
            self.assertEqual(events[0]["ticker"], "AAPL")
            self.assertEqual(events[0]["limit_scope"], "tokens_per_day")
            self.assertTrue(events[0]["daily_exhausted"])
            self.assertFalse(events[0]["circuit_breaker"])
            self.assertEqual(events[1]["ticker"], "MSFT")
            self.assertTrue(events[1]["circuit_breaker"])
            failure = batch["telemetry"]["provider_failures"][0]
            self.assertEqual(failure["limit_scope"], "tokens_per_day")
            self.assertEqual(failure["http_status"], 429)
            self.assertTrue(failure["daily_exhausted"])


if __name__ == "__main__":
    unittest.main()
