import importlib.machinery
import importlib.util
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from src.ingestion.collect_news import collect_day
from src.ingestion.run_report import (
    API_RETRY_WARN_THRESHOLD,
    ZERO_NEW_WARN_MIN_TICKERS,
    append_history,
    build_collection_report,
    detect_anomalies,
    finalize_report,
    format_markdown_summary,
    read_history,
    snapshot_baseline,
)
from src.ingestion.sentiment_inference import update


def _load_monitor_module():
    path = Path(__file__).resolve().parents[1] / "tools" / "finnhub_monitor.pyw"
    loader = importlib.machinery.SourceFileLoader("finnhub_monitor_test", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class CollectionMonitoringTests(unittest.TestCase):
    def test_repeated_manual_window_keeps_zero_new_visible_as_information(self):
        def run(hour, new, fetched=10, tickers=("MA", "JNJ", "V")):
            return {
                "run_id": hour, "trigger": "manual",
                "started_at": f"2026-12-28T{hour:02d}:00:00-05:00",
                "window": {"from": "2026-12-26", "to": "2026-12-28"},
                "classification": {"state": "passed", "ids_match": True},
                "by_ticker": {
                    sym: {"queried": True, "fetched_rows": fetched, "new_articles": new}
                    for sym in tickers
                },
            }

        first, second, repeat = run(19, 2), run(20, 0), run(21, 0)
        history = [first, second]
        alerts = detect_anomalies(dict(repeat, api={"retries": 1}), history)
        self.assertEqual(
            [(a["kind"], a["severity"]) for a in alerts],
            [("zero_new", "info"), ("zero_new", "info"), ("zero_new", "info"), ("api_retries", "info")],
        )
        self.assertTrue(all("on a follow-up manual run" in a["detail"] for a in alerts if a["kind"] == "zero_new"))
        for current, prior in (
            (repeat, []), (repeat, [second]), (repeat, [run(22, 2)]),
            (repeat, [dict(first, started_at="2026-12-24T19:00:00-05:00")]),
            (repeat, [dict(first, classification={})]),
            (dict(repeat, trigger="scheduled"), history),
            (dict(repeat, classification={"state": "failed", "ids_match": False}), history),
        ):
            with self.subTest(current=current, prior=prior):
                self.assertEqual(
                    [a["severity"] for a in detect_anomalies(current, prior)],
                    ["warn"] * ZERO_NEW_WARN_MIN_TICKERS,
                )
        empty = detect_anomalies(run(21, 0, 0, tickers=("MA",)), history)[0]
        self.assertEqual((empty["kind"], empty["severity"]), ("zero_fetched", "warn"))

    def test_zero_new_threshold_and_followup_manual_runs(self):
        def make_run(stamp, counts, *, trigger=None, window_from="2026-12-26", window_to="2026-12-29",
                     classification=None):
            return {
                "run_id": stamp,
                "trigger": trigger,
                "started_at": stamp,
                "window": {"from": window_from, "to": window_to},
                "classification": (
                    {"state": "passed", "ids_match": True} if classification is None else classification
                ),
                "by_ticker": {
                    sym: {"queried": True, "fetched_rows": 15, "new_articles": new}
                    for sym, new in counts.items()
                },
            }

        # Scheduled weekday: 1 or 2 zero_new stay info; 3 (threshold) warn.
        one_quiet = make_run("2026-12-28T18:30:00-05:00", {"BRK-B": 0, "AAPL": 5}, trigger="scheduled")
        two_quiet = make_run("2026-12-28T18:30:00-05:00", {"BRK-B": 0, "MA": 0, "AAPL": 5}, trigger="scheduled")
        three_quiet = make_run("2026-12-28T18:30:00-05:00", {"BRK-B": 0, "MA": 0, "JNJ": 0}, trigger="scheduled")
        self.assertEqual([(a["ticker"], a["severity"]) for a in detect_anomalies(one_quiet, ())],
                         [("BRK-B", "info")])
        self.assertEqual([(a["ticker"], a["severity"]) for a in detect_anomalies(two_quiet, ())],
                         [("BRK-B", "info"), ("MA", "info")])
        self.assertEqual([(a["ticker"], a["severity"]) for a in detect_anomalies(three_quiet, ())],
                         [("BRK-B", "warn"), ("MA", "warn"), ("JNJ", "warn")])

        # Post-schedule manual run with 4 zero_new tickers covered by earlier Cloud Run scheduled run (trigger=None).
        cloud_run = make_run(
            "2026-12-28T18:32:00-05:00",
            {"LLY": 4, "V": 4, "JNJ": 1, "MA": 2},
            trigger=None,
            window_from="2026-12-26",
        )
        followup = make_run(
            "2026-12-28T21:26:00-05:00",
            {"LLY": 0, "V": 0, "JNJ": 0, "MA": 0},
            trigger="manual",
            window_from="2026-12-27",
        )
        followup_alerts = detect_anomalies(followup, [cloud_run])
        self.assertEqual([a["severity"] for a in followup_alerts], ["info"] * 4)
        self.assertTrue(all("on a follow-up manual run" in a["detail"] for a in followup_alerts))

        # Safety checks on a post-schedule manual run with 3 zero_new tickers.
        manual_three = make_run(
            "2026-12-28T21:34:00-05:00",
            {"LLY": 0, "V": 0, "JNJ": 0},
            trigger="manual",
            window_from="2026-12-27",
        )
        prior_same_day_zero = make_run("2026-12-28T18:32:00-05:00", {"LLY": 0, "V": 0, "JNJ": 0})
        prior_later = make_run("2026-12-28T22:00:00-05:00", {"LLY": 3, "V": 2, "JNJ": 1})
        prior_earlier_day = make_run("2026-12-24T18:32:00-05:00", {"LLY": 3, "V": 2, "JNJ": 1})
        prior_unverified = make_run("2026-12-28T18:32:00-05:00", {"LLY": 3, "V": 2, "JNJ": 1}, classification={})
        failed_current = make_run(
            "2026-12-28T21:34:00-05:00",
            {"LLY": 0, "V": 0, "JNJ": 0},
            trigger="manual",
            classification={"state": "failed", "ids_match": False},
        )
        for label, current, prior in (
            ("empty_history", manual_three, []),
            ("prior_added_zero", manual_three, [prior_same_day_zero]),
            ("prior_later", manual_three, [prior_later]),
            ("prior_earlier_ny_date", manual_three, [prior_earlier_day]),
            ("prior_unverified", manual_three, [prior_unverified]),
            ("current_failed_classification", failed_current, [cloud_run]),
        ):
            with self.subTest(case=label):
                alerts = detect_anomalies(current, prior)
                self.assertEqual([a["severity"] for a in alerts], ["warn"] * 3)

        # Pre-schedule manual run (before 18:30 ET): zero_new is info, zero_fetched still warns.
        pre_schedule = {
            "trigger": "manual",
            "started_at": "2026-12-28T11:15:00-05:00",
            "window": {"from": "2026-12-26", "to": "2026-12-28"},
            "classification": {"state": "passed", "ids_match": True},
            "by_ticker": {
                "LLY": {"queried": True, "fetched_rows": 10, "new_articles": 0},
                "V": {"queried": True, "fetched_rows": 10, "new_articles": 0},
                "JNJ": {"queried": True, "fetched_rows": 10, "new_articles": 0},
                "MA": {"queried": True, "fetched_rows": 10, "new_articles": 0},
                "PG": {"queried": True, "fetched_rows": 0, "new_articles": 0},
            },
        }
        pre_by_ticker = {a["ticker"]: (a["kind"], a["severity"]) for a in detect_anomalies(pre_schedule, ())}
        self.assertEqual(pre_by_ticker["LLY"], ("zero_new", "info"))
        self.assertEqual(pre_by_ticker["V"], ("zero_new", "info"))
        self.assertEqual(pre_by_ticker["JNJ"], ("zero_new", "info"))
        self.assertEqual(pre_by_ticker["MA"], ("zero_new", "info"))
        self.assertEqual(pre_by_ticker["PG"], ("zero_fetched", "warn"))

    def test_us_market_holiday_suppresses_low_volume_and_zero_new_and_excludes_from_baseline(self):
        trading_history = [
            {
                "run_id": i,
                "started_at": f"2026-12-{day:02d}T18:30:00-05:00",
                "by_ticker": {"AAPL": {"queried": True, "fetched_rows": 30, "new_articles": 20}},
            }
            for i, day in enumerate((17, 18, 21, 22, 23))
        ]
        christmas = {
            "run_id": 99,
            "started_at": "2026-12-25T18:30:00-05:00",  # Christmas Day (Friday)
            "by_ticker": {
                "AAPL": {"queried": True, "fetched_rows": 10, "new_articles": 2},
                "LLY": {"queried": True, "fetched_rows": 5, "new_articles": 0},
                "V": {"queried": True, "fetched_rows": 5, "new_articles": 0},
                "JNJ": {"queried": True, "fetched_rows": 5, "new_articles": 0},
                "PG": {"queried": True, "fetched_rows": 0, "new_articles": 0},
            },
        }
        xmas_by_key = {(a["kind"], a["ticker"]): a["severity"] for a in detect_anomalies(christmas, trading_history)}
        self.assertNotIn(("low_volume", "AAPL"), xmas_by_key)
        self.assertEqual(xmas_by_key[("zero_new", "LLY")], "info")
        self.assertEqual(xmas_by_key[("zero_new", "V")], "info")
        self.assertEqual(xmas_by_key[("zero_new", "JNJ")], "info")
        self.assertEqual(xmas_by_key[("zero_fetched", "PG")], "warn")

        # Thanksgiving (2026-11-26) must not count toward weekday baseline or pull median down.
        four_normal = [
            {
                "run_id": i,
                "started_at": f"2026-11-{day:02d}T18:30:00-05:00",
                "by_ticker": {"AAPL": {"queried": True, "fetched_rows": 30, "new_articles": 20}},
            }
            for i, day in enumerate((20, 23, 24, 25))
        ]
        thanksgiving = {
            "run_id": 50,
            "started_at": "2026-11-26T18:30:00-05:00",
            "by_ticker": {"AAPL": {"queried": True, "fetched_rows": 5, "new_articles": 1}},
        }
        next_day = {
            "run_id": 51,
            "started_at": "2026-11-27T18:30:00-05:00",
            "by_ticker": {"AAPL": {"queried": True, "fetched_rows": 10, "new_articles": 2}},
        }
        self.assertEqual(detect_anomalies(next_day, four_normal + [thanksgiving]), [])

        fifth_normal = {
            "run_id": 52,
            "started_at": "2026-11-19T18:30:00-05:00",
            "by_ticker": {"AAPL": {"queried": True, "fetched_rows": 30, "new_articles": 20}},
        }
        alerts = detect_anomalies(next_day, [fifth_normal] + four_normal + [thanksgiving])
        self.assertEqual(len(alerts), 1)
        self.assertEqual((alerts[0]["kind"], alerts[0]["severity"]), ("low_volume", "warn"))
        self.assertEqual(alerts[0]["detail"], "2 new today vs daily median 20")

    def test_api_retries_warn_threshold(self):
        base = {
            "started_at": "2026-12-28T18:30:00-05:00",
            "by_ticker": {"AAPL": {"queried": True, "fetched_rows": 10, "new_articles": 5}},
        }
        self.assertEqual(detect_anomalies(dict(base, api={"retries": 0}), ()), [])
        for count, expected in (
            (1, "info"),
            (API_RETRY_WARN_THRESHOLD - 1, "info"),
            (API_RETRY_WARN_THRESHOLD, "warn"),
            (8, "warn"),
        ):
            with self.subTest(retries=count):
                alerts = detect_anomalies(dict(base, api={"retries": count}), ())
                self.assertEqual([(a["kind"], a["severity"]) for a in alerts], [("api_retries", expected)])

    def test_dec28_recovery_sequence_clears_collection_warnings_and_reaches_operational(self):
        from src.ingestion.monitor_summary import CLOUD, summarize

        tickers = ["AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA", "BRK-B",
                   "LLY", "V", "JPM", "WMT", "JNJ", "MA", "PG"]
        attempt_35 = {
            "schema_version": 2, "source": "cloud_run", "execution_id": "news-collector-grmzt", "attempt": 1,
            "trigger": None, "started_at": "2026-12-29T06:32:08+07:00",
            "window": {"from": "2026-12-26", "to": "2026-12-29"},
            "classification": {"state": "passed", "ids_match": True},
            "by_ticker": {
                sym: {"queried": True, "fetched_rows": 20, "new_articles": 0 if sym == "BRK-B" else 5}
                for sym in tickers
            },
            "api": {"retries": 0},
        }
        attempt_36 = {
            "schema_version": 2, "source": "github", "execution_id": "52432895206", "attempt": 1,
            "trigger": "manual", "started_at": "2026-12-29T09:26:10+07:00",
            "window": {"from": "2026-12-27", "to": "2026-12-29"},
            "classification": {"state": "passed", "ids_match": True},
            "by_ticker": {
                sym: {
                    "queried": True, "fetched_rows": 20,
                    "new_articles": 0 if sym in {"LLY", "V", "JNJ", "MA"} else 5,
                }
                for sym in tickers
            },
            "api": {"retries": 0},
        }
        attempt_37 = {
            "schema_version": 2, "source": "github", "execution_id": "52434015625", "attempt": 1,
            "trigger": "manual", "started_at": "2026-12-29T09:34:47+07:00",
            "window": {"from": "2026-12-27", "to": "2026-12-29"},
            "classification": {"state": "skipped", "ids_match": True},
            "by_ticker": {
                sym: {"queried": True, "fetched_rows": 20, "new_articles": 0}
                for sym in tickers
            },
            "api": {"retries": 0},
        }
        a35 = detect_anomalies(attempt_35, [])
        a36 = detect_anomalies(attempt_36, [attempt_35])
        a37 = detect_anomalies(attempt_37, [attempt_35, attempt_36])
        for label, alerts in (("35", a35), ("36", a36), ("37", a37)):
            with self.subTest(attempt=label):
                self.assertEqual(sum(1 for a in alerts if a["severity"] == "warn"), 0)

        now = "2026-12-29T03:00:00Z"
        stage_names = ("collection", "classification", "research", "snapshot", "checks", "publication")
        stages = {name: {"state": "passed", "reason": f"{name}_passed"} for name in stage_names}
        stages["classification"] = {"state": "skipped", "reason": "no_text_to_score"}
        stages["research"] = {"state": "passed", "reason": "research_complete"}
        stages["publication"] = {"state": "passed", "reason": "production_verified"}
        data = {
            "merged": [{
                "run": {"event": "manual", "createdAt": "2026-12-29T02:33:40Z",
                        "status": "completed", "conclusion": "success"},
                "health": "ok",
                "warn_count": sum(1 for a in a37 if a["severity"] == "warn"),
                "stages": stages,
                "telemetry": {"schema_version": 2, "collection_finished_at": "2026-12-29T02:35:44Z"},
            }],
            "checked": now,
            "scheduler": {
                "state": "ENABLED", "schedule": "30 18 * * *", "time_zone": "America/New_York",
                "observed_at": now, "last_attempt_at": "2026-12-28T23:30:00Z", "invocation_failed": False,
            },
            "executions_observed_at": now,
            "last_verified": {
                "revision": "3" * 40,
                "collection_finished_at": "2026-12-29T02:35:44Z",
                "published_at": "2026-12-29T02:44:59Z",
            },
            "runs": [{"event": "scheduled", "createdAt": "2026-12-28T23:30:30Z",
                      "scheduled_at": "2026-12-28T23:30:00Z"}],
        }
        summary, _, _ = summarize(data, CLOUD, now)
        self.assertEqual(summary, {"state": "operational", "reasons": []})

    def test_linked_article_is_counted_once_across_symbols(self):
        report = build_collection_report(
            {"1"}, {"1": {"AAPL"}},
            {"1": {"affected_tickers": ["AAPL", "MSFT", "AMD"], "pubDate": "2026-12-05 03:00:00"}},
            tickers=["AAPL", "MSFT", "AMD"], window_from="2026-12-04", window_to="2026-12-04",
            day_stats=[], api_stats={}, started_at="2026-12-05T05:30:00+07:00", duration_s=1)
        self.assertEqual(report["totals"]["linked_existing"], 2)
        self.assertEqual(report["totals"]["linked_articles"], 1)
        self.assertEqual(report["latest_article_at"], "2026-12-05T03:00:00+07:00")

    def test_end_to_end_diff_cap_recovery_and_sentiment_report(self):
        day = date(2026, 12, 4)  # Friday (weekday)
        ts_vn_same = int(datetime(2026, 12, 4, 2, 0, tzinfo=timezone.utc).timestamp())  # 09:00 VN
        ts_vn_next = int(datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc).timestamp())  # 2026-12-05 03:00 VN

        def finnhub_row(key, headline, ts=ts_vn_same, source="Reuters"):
            return {
                "id": key,
                "datetime": ts,
                "headline": headline,
                "summary": "Summary text",
                "source": source,
                "url": f"https://news.example/{key}",
            }

        articles = {
            "100": {
                "title": "Existing Apple story",
                "summary": "Summary text",
                "pubDate": "2026-12-04 09:00:00",
                "publisher": "Reuters",
                "link": "https://news.example/100",
                "affected_tickers": ["AAPL"],
            },
            "101": {
                "title": "Edited Apple headline",
                "summary": "Summary text",
                "pubDate": "2026-12-03 10:00:00",
                "publisher": "Bloomberg",
                "link": "https://news.example/101",
                "affected_tickers": ["AAPL"],
            },
        }
        previous_processed = {
            "100": {
                **articles["100"],
                "sentiment": "Neutral",
                "sentiment_score": 0.75,
                "sentiment_model": "m1",
            },
            "101": {
                **articles["101"],
                "title": "Original Apple headline",
                "sentiment": "Neutral",
                "sentiment_score": 0.70,
                "sentiment_model": "m1",
            },
        }

        nvda_rows = [finnhub_row(1000 + i, f"Chip market note {i}") for i in range(250)]
        feeds = {
            "AAPL": [finnhub_row(100, "Existing Apple story"), finnhub_row(201, "Apple launches service", ts=ts_vn_next, source="CNBC")],
            "NVDA": nvda_rows,
            "MSFT": [],
            "AMD": [finnhub_row(301, "NVIDIA expands data center GPUs", source="WSJ")],
        }
        # Link existing story 100 to NVDA via NVDA primary feed
        nvda_rows[0] = finnhub_row(100, "Existing Apple story")

        def fetch(symbol, _first, _last):
            return feeds.get(symbol, [])

        before_ids, before_links = snapshot_baseline(articles)
        api_stats = {"requests": 10, "cache_hits": 0, "peer_requests": 0, "retries": 0}
        day_stats = [collect_day(articles, day, fetch, tickers=["AAPL", "NVDA", "MSFT"], api_stats=api_stats)]

        report = build_collection_report(
            before_ids,
            before_links,
            articles,
            tickers=["AAPL", "NVDA", "MSFT"],
            window_from="2026-12-04",
            window_to="2026-12-04",
            day_stats=day_stats,
            api_stats=api_stats,
            started_at="2026-12-04T09:10:00+07:00",
            duration_s=12.5,
            run_id="555111",
            event="schedule",
        )

        self.assertEqual(report["run_id"], 555111)
        self.assertEqual(report["attempt"], 1)
        self.assertEqual(report["totals"]["linked_existing"], 1)
        self.assertEqual(report["totals"]["capped_ticker_days"], 1)
        self.assertEqual(report["totals"]["recovered_new"], 1)
        self.assertEqual(report["by_ticker"]["NVDA"]["fetched_rows"], 250)
        self.assertEqual(report["by_ticker"]["NVDA"]["linked_existing"], 1)
        self.assertEqual(report["by_ticker"]["NVDA"]["capped_days"], ["2026-12-04"])
        self.assertEqual(report["by_ticker"]["NVDA"]["recovered_new"], 1)
        self.assertEqual(report["by_ticker"]["MSFT"]["fetched_rows"], 0)
        self.assertEqual(report["by_pub_date"], {"2026-12-04": 250, "2026-12-05": 1})
        self.assertGreater(api_stats["peer_requests"], 0)

        pending_ids = []

        def fake_classify(texts):
            # 101 (edited) + 251 new articles
            results = []
            for idx, _ in enumerate(texts):
                if idx == 0:
                    results.append({"label": "negative", "score": 0.91})
                elif idx == 1:
                    results.append({"label": "positive", "score": 0.98})
                else:
                    results.append({"label": "neutral", "score": 0.80})
            return results

        scored_count = update(articles, previous_processed, fake_classify, "finbert-test", pending_out=pending_ids)
        self.assertEqual(scored_count, 252)

        finalized = finalize_report(
            report,
            articles,
            pending_ids,
            inference_duration_s=8.4,
            finished_at="2026-12-04T09:10:30+07:00",
        )
        self.assertNotIn("_new_ids", finalized)
        self.assertEqual(finalized["totals"]["classified"], 252)
        self.assertEqual(finalized["totals"]["reclassified_edited"], 1)
        self.assertEqual(finalized["totals"]["new_ids"], 251)
        self.assertEqual(finalized["durations_s"]["total"], 30.0)
        self.assertEqual(finalized["sentiment_new"]["Positive"], 1)
        self.assertEqual(finalized["sentiment_new"]["Neutral"], 250)
        self.assertEqual(finalized["top_publishers"][0], ["Reuters", 249])
        self.assertTrue(finalized["notable_headlines"])

        kinds = {(a["kind"], a["ticker"], a["severity"]) for a in finalized["anomalies"]}
        self.assertIn(("capped", "NVDA", "warn"), kinds)
        self.assertIn(("zero_fetched", "MSFT", "warn"), kinds)

    def test_weekend_volume_combines_recovery_and_schedule_on_new_york_date(self):
        def run(key, stamp, count):
            return {"run_id": key, "started_at": stamp,
                    "by_ticker": {"TSLA": {"fetched_rows": 27, "new_articles": count}}}

        history = [run(i, f"2026-12-{day:02d}T18:30:00-05:00", 38)
                   for i, day in enumerate((5, 6, 12, 13, 19))]
        recovery = run(20, "2026-12-27T16:04:00+07:00", 20)
        scheduled = run(21, "2026-12-28T06:31:00+07:00", 8)
        self.assertEqual(detect_anomalies(scheduled, history)[0]["kind"], "low_volume")
        self.assertEqual(detect_anomalies(scheduled, history + [recovery]), [])
        # Replaying the same run must not count its additions twice.
        self.assertEqual(detect_anomalies(scheduled, history + [scheduled])[0]["kind"], "low_volume")
        self.assertEqual(detect_anomalies(scheduled, history[:4] + [recovery]), [])
        # Split historical dates contribute one sample each, not two.
        split = [run(30, "2026-12-20T08:00:00-05:00", 19),
                 run(31, "2026-12-20T18:30:00-05:00", 19)]
        self.assertEqual(detect_anomalies(scheduled, history[:3] + split), [])
        self.assertEqual(detect_anomalies(scheduled, history[:4] + split)[0]["kind"], "low_volume")
        empty = run(22, scheduled["started_at"], 0)
        self.assertEqual(detect_anomalies(empty, history + [recovery])[0]["kind"], "zero_new")

    def test_pre_schedule_backfill_defers_only_the_daily_volume_warning(self):
        history = [{"window": {"to": f"2026-12-{day:02d}"},
                    "by_ticker": {"TSLA": {"new_articles": 60}}} for day in range(14, 19)]
        manual = {"trigger": "manual", "started_at": "2026-12-28T23:04:00+07:00",
                  "by_ticker": {"TSLA": {"new_articles": 3, "fetched_rows": 12}},
                  "api": {"retries": 1}}
        self.assertEqual([a["kind"] for a in detect_anomalies(manual, history)], ["api_retries"])
        later = dict(manual, started_at="2026-12-29T06:30:00+07:00", api={})
        self.assertEqual(detect_anomalies(later, history + [manual])[0]["detail"],
                         "6 new today vs daily median 60")

    def test_anomaly_weekend_severity_rolling_median_and_retries(self):
        history = [
            {
                "run_id": i,
                "window": {"to": f"2026-11-{16 + i:02d}"},  # weekdays Mon-Fri (16..20)
                "by_ticker": {
                    "AAPL": {"new_articles": 20},
                    "MSFT": {"new_articles": 4},
                },
            }
            for i in range(5)
        ]

        weekday_report = {
            "run_id": 99,
            "window": {"from": "2026-12-03", "to": "2026-12-04"},  # Friday
            "by_ticker": {
                "AAPL": {"fetched_rows": 10, "new_articles": 2, "capped_days": [], "recovered_new": 0, "recovered_linked": 0},
                "MSFT": {"fetched_rows": 5, "new_articles": 0, "capped_days": [], "recovered_new": 0, "recovered_linked": 0},
                "NVDA": {"fetched_rows": 0, "new_articles": 0, "capped_days": [], "recovered_new": 0, "recovered_linked": 0},
            },
            "api": {"retries": 2},
        }
        anoms = detect_anomalies(weekday_report, history)
        by_key = {(a["kind"], a["ticker"]): a for a in anoms}
        self.assertEqual(by_key[("low_volume", "AAPL")]["severity"], "warn")
        self.assertEqual(by_key[("zero_new", "MSFT")]["severity"], "info")
        self.assertEqual(by_key[("zero_fetched", "NVDA")]["severity"], "warn")
        self.assertEqual(by_key[("api_retries", None)]["severity"], "info")

        high_retries = detect_anomalies(
            {**weekday_report, "api": {"retries": API_RETRY_WARN_THRESHOLD}},
            history,
        )
        high_by_key = {(a["kind"], a["ticker"]): a for a in high_retries}
        self.assertEqual(high_by_key[("api_retries", None)]["severity"], "warn")

        # Insufficient matching weekend history -> no low_volume, and zero counts are info
        weekend_report = {
            **weekday_report,
            "window": {"from": "2026-12-05", "to": "2026-12-06"},  # Sunday
            "api": {"retries": 0},
        }
        wk_anoms = detect_anomalies(weekend_report, history)
        wk_by_key = {(a["kind"], a["ticker"]): a for a in wk_anoms}
        self.assertNotIn(("low_volume", "AAPL"), wk_by_key)
        self.assertEqual(wk_by_key[("zero_new", "MSFT")]["severity"], "info")
        self.assertEqual(wk_by_key[("zero_fetched", "NVDA")]["severity"], "info")

    def test_history_jsonl_dedup_and_markdown_summary(self):
        report_v1 = {
            "run_id": 10,
            "event": "schedule",
            "window": {"from": "2026-12-03", "to": "2026-12-04"},
            "totals": {
                "archive_ids": 100,
                "new_ids": 2,
                "linked_existing": 1,
                "classified": 2,
                "reclassified_edited": 0,
                "capped_ticker_days": 0,
                "recovered_new": 0,
                "recovered_linked": 0,
            },
            "durations_s": {"collect": 5.0, "inference": 3.0, "total": 8.0},
            "api": {"requests": 15, "peer_requests": 0, "cache_hits": 0, "retries": 0},
            "by_ticker": {
                "AAPL": {"fetched_rows": 5, "new_articles": 2, "linked_existing": 1, "capped_days": [], "recovered_new": 0, "recovered_linked": 0}
            },
            "by_pub_date": {"2026-12-04": 2},
            "sentiment_new": {"Positive": 1, "Neutral": 1, "Negative": 0, "avg_score": 0.9},
            "top_publishers": [["Reuters", 2]],
            "notable_headlines": [
                {
                    "id": "1",
                    "title": "Apple hits milestone",
                    "tickers": ["AAPL"],
                    "sentiment": "Positive",
                    "score": 0.95,
                    "publisher": "Reuters",
                    "pubDate": "2026-12-04 08:00:00",
                    "link": "https://example.com/1",
                }
            ],
            "anomalies": [{"kind": "zero_new", "severity": "warn", "ticker": "MSFT", "detail": "0 new articles"}],
            "_new_ids": ["1", "2"],
        }
        report_v2 = {**report_v1, "totals": {**report_v1["totals"], "new_ids": 3}}

        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "collection_runs.jsonl"
            append_history(hist, report_v1)
            append_history(hist, report_v2)
            loaded = read_history(hist)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["totals"]["new_ids"], 3)
            self.assertNotIn("_new_ids", loaded[0])

        md = format_markdown_summary(report_v2)
        self.assertIn("## Finnhub Collection Summary", md)
        self.assertIn("**+3** new", md)
        self.assertIn("| `AAPL` | 5 | 2 | 1 | - | +0 / 0 link |", md)
        self.assertIn("**[WARN] MSFT:** 0 new articles", md)
        self.assertIn("[Apple hits milestone](https://example.com/1)", md)

    def test_desktop_monitor_merge_and_deploy_matching(self):
        monitor_path = Path(__file__).resolve().parents[1] / "tools" / "finnhub_monitor.pyw"
        if not monitor_path.exists():
            self.skipTest("local desktop monitor tools/finnhub_monitor.pyw is not present")
        monitor = _load_monitor_module()

        history = monitor.parse_history_jsonl(
            '{"run_id": 100, "totals": {"new_ids": 12, "linked_existing": 3, "classified": 12, "capped_ticker_days": 1, "archive_ids": 500}, "durations_s": {"total": 95.0}, "anomalies": [{"severity": "warn", "ticker": "NVDA", "detail": "capped"}]}\n'
            '{"run_id": 101, "totals": {"new_ids": 0, "linked_existing": 0, "classified": 0, "capped_ticker_days": 0, "archive_ids": 500}, "durations_s": {"total": 40.0}, "anomalies": []}\n'
        )
        self.assertEqual(set(history), {"100", "101"})

        runs = [
            {
                "databaseId": 103,
                "event": "schedule",
                "status": "in_progress",
                "conclusion": None,
                "createdAt": "2026-12-05T01:17:00Z",
                "updatedAt": "2026-12-05T01:18:00Z",
                "url": "https://github.com/org/repo/actions/runs/103",
            },
            {
                "databaseId": 102,
                "event": "workflow_dispatch",
                "status": "completed",
                "conclusion": "failure",
                "createdAt": "2026-12-04T20:00:00Z",
                "updatedAt": "2026-12-04T20:02:00Z",
                "url": "https://github.com/org/repo/actions/runs/102",
            },
            {
                "databaseId": 101,
                "event": "schedule",
                "status": "completed",
                "conclusion": "success",
                "createdAt": "2026-12-04T15:00:00Z",
                "updatedAt": "2026-12-04T15:01:00Z",
                "url": "https://github.com/org/repo/actions/runs/101",
            },
            {
                "databaseId": 100,
                "event": "schedule",
                "status": "completed",
                "conclusion": "success",
                "createdAt": "2026-12-04T01:17:00Z",
                "updatedAt": "2026-12-04T01:20:00Z",
                "url": "https://github.com/org/repo/actions/runs/100",
            },
            {
                "databaseId": 99,
                "event": "workflow_dispatch",
                "status": "completed",
                "conclusion": "success",
                "createdAt": "2026-12-03T19:09:00Z",
                "updatedAt": "2026-12-03T19:11:00Z",
                "url": "https://github.com/org/repo/actions/runs/99",
            },
        ]
        ci_runs = [
            {
                "databaseId": 200,
                "event": "workflow_dispatch",
                "status": "completed",
                "conclusion": "success",
                "createdAt": "2026-12-04T01:20:10Z",
                "updatedAt": "2026-12-04T01:22:00Z",
                "url": "https://github.com/org/repo/actions/runs/200",
            },
            {
                "databaseId": 201,
                "event": "workflow_dispatch",
                "status": "completed",
                "conclusion": "success",
                "createdAt": "2026-12-04T04:00:00Z",  # Out of window
                "updatedAt": "2026-12-04T04:02:00Z",
                "url": "https://github.com/org/repo/actions/runs/201",
            },
        ]
        extra = {
            "99": {"detail": "122,670 articles in archive\n5 articles classified\nCap recovery: 2 new IDs"},
            "102": {"failed_steps": ["Collect company news"], "log_tail": "HTTP 401"},
        }

        merged = monitor.merge_run_records(runs, history, ci_runs, extra)
        by_id = {m["run_id"]: m for m in merged}

        self.assertEqual(by_id["103"]["health"], "running")
        self.assertEqual(by_id["102"]["health"], "failed")
        # A zero count is not an explicit no-change decision. A nearby CI run
        # does not establish that this revision passed production verification.
        self.assertEqual(by_id["101"]["deploy_label"], "Unknown")
        self.assertEqual(by_id["101"]["health"], "unknown")
        self.assertEqual(by_id["100"]["deploy_label"], "Unknown")
        self.assertEqual(by_id["100"]["health"], "unknown")
        self.assertEqual(by_id["100"]["warn_count"], 1)
        self.assertEqual(by_id["100"]["new_count"], 12)
        self.assertEqual(by_id["99"]["classified_count"], 5)
        self.assertEqual(by_id["99"]["deploy_label"], "Unknown")

    def test_cloud_monitor_keeps_sources_separate_and_avoids_ambiguous_matches(self):
        monitor = _load_monitor_module()
        record = {"run_id": None, "started_at": "2026-12-10T17:01:00Z",
                  "finished_at": "2026-12-10T17:04:00Z", "totals": {"classified": 94}}
        raw = "\n".join(json.dumps(r) for r in (record, dict(record, run_id=101)))
        self.assertEqual(set(monitor.parse_history_jsonl(raw)), {"101"})
        history = monitor.parse_history_jsonl(raw, include_unidentified=True)
        execution = {
            "metadata": {"name": "news-collector-1", "creationTimestamp": "2026-12-10T17:00:00Z"},
            "status": {"completionTime": "2026-12-10T17:30:00Z",
                       "conditions": [{"type": "Completed", "status": "True"}]},
        }
        runs, matched, _ = monitor.cloud_runs([execution], history)
        self.assertEqual(runs[0]["conclusion"], "success")
        self.assertEqual(matched, {"news-collector-1": record})
        overlap = dict(execution, metadata=dict(execution["metadata"], name="news-collector-2"))
        self.assertFalse(monitor.cloud_runs([execution, overlap], history)[1])


if __name__ == "__main__":
    unittest.main()
