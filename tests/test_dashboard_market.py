import json
import math
import sys
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from src.app import dashboard_market, securities

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "data" / "fixtures" / "market"
DEGRADED = json.loads((FIXTURES_DIR / "degraded.json").read_text(encoding="utf-8"))


class SecurityCatalogTests(unittest.TestCase):
    def test_catalog_has_15_securities_with_required_fields(self):
        entries = securities.load_securities()
        expected_tickers = [
            "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN",
            "META", "TSLA", "BRK-B", "LLY", "V",
            "JPM", "WMT", "JNJ", "MA", "PG",
        ]
        self.assertEqual([e["ticker"] for e in entries], expected_tickers)
        self.assertEqual(securities.TICKERS_LIST, expected_tickers)
        for entry in entries:
            self.assertEqual(
                set(entry.keys()),
                {"ticker", "aliases", "name", "exchange", "timezone", "currency", "provider_symbols"},
            )
            self.assertIn(entry["exchange"], {"NASDAQ", "NYSE"})
            self.assertEqual(entry["timezone"], "America/New_York")
            self.assertEqual(entry["currency"], "USD")
            self.assertEqual(set(entry["provider_symbols"].keys()), {"finnhub", "yfinance"})

        brk = securities.get_security("BRK-B")
        self.assertIsNotNone(brk)
        self.assertEqual(brk["provider_symbols"], {"finnhub": "BRK.B", "yfinance": "BRK-B"})

    def test_resolve_ticker_handles_aliases_and_unknowns(self):
        cases = {
            "aapl": "AAPL",
            "BRK.B": "BRK-B",
            "BRK/B": "BRK-B",
            "brk-b": "BRK-B",
            "Berkshire Hathaway": "BRK-B",
            "GOOG": "GOOGL",
            "Google": "GOOGL",
            "Alphabet": "GOOGL",
            "Facebook": "META",
            "Meta Platforms": "META",
            "J&J": "JNJ",
            "Johnson & Johnson": "JNJ",
            "P&G": "PG",
            "Procter & Gamble": "PG",
            "Apple Inc.": "AAPL",
        }
        for raw, expected in cases.items():
            with self.subTest(query=raw):
                self.assertEqual(securities.resolve_ticker(raw), expected)

        self.assertIsNone(securities.resolve_ticker("UNKNOWN"))
        self.assertIsNone(securities.resolve_ticker(""))
        self.assertIsNone(securities.resolve_ticker(None))

    def test_search_securities_matches_symbols_aliases_and_names(self):
        self.assertEqual(len(securities.search_securities("")), 15)
        self.assertEqual([s["ticker"] for s in securities.search_securities("BRK.B")], ["BRK-B"])
        self.assertEqual([s["ticker"] for s in securities.search_securities("Google")], ["GOOGL"])
        self.assertEqual([s["ticker"] for s in securities.search_securities("Johnson & Johnson")], ["JNJ"])
        self.assertEqual(securities.search_securities("NO_SUCH_TICKER"), [])


class DailyMoveTests(unittest.TestCase):
    def test_up_down_flat_and_before_rounding(self):
        up = dashboard_market.compute_daily_move(102.50, 100.0)
        self.assertEqual(up["change"], 2.5)
        self.assertEqual(up["change_pct"], 2.5)
        self.assertEqual(up["direction"], "up")
        self.assertEqual(up["status"], "ok")

        # Verify percentage is computed before rounding intermediate change.
        unrounded = dashboard_market.compute_daily_move(100.004, 100.0)
        self.assertAlmostEqual(unrounded["change"], 0.004, places=6)
        self.assertAlmostEqual(unrounded["change_pct"], 0.004, places=6)

        down = dashboard_market.compute_daily_move(96.25, 100.0)
        self.assertEqual(down["change"], -3.75)
        self.assertEqual(down["change_pct"], -3.75)
        self.assertEqual(down["direction"], "down")

        flat = dashboard_market.compute_daily_move(100.0, 100.0)
        self.assertEqual(flat["change"], 0.0)
        self.assertEqual(flat["change_pct"], 0.0)
        self.assertEqual(flat["direction"], "flat")

    def test_nonpositive_and_invalid_denominators_yield_unavailable(self):
        for price, prev in [(102.5, 0.0), (102.5, -5.0), (102.5, None), (None, 100.0), (102.5, math.nan), (102.5, math.inf)]:
            with self.subTest(price=price, prev=prev):
                move = dashboard_market.compute_daily_move(price, prev)
                self.assertEqual(move["status"], "unavailable")
                self.assertEqual(move["direction"], "unavailable")
                self.assertIsNone(move["change"])
                self.assertIsNone(move["change_pct"])


class SessionMarketTests(unittest.TestCase):
    def test_all_15_tickers_have_5_and_20_session_returns_for_dec_3_and_4(self):
        for ticker in securities.TICKERS_LIST:
            for session_date in ("2026-12-03", "2026-12-04"):
                with self.subTest(ticker=ticker, session_date=session_date):
                    snap = dashboard_market.get_session_market(
                        ticker,
                        session_date,
                        f"{session_date}T16:30:00-05:00",
                    )
                    self.assertEqual(
                        set(snap.keys()),
                        {"ticker", "session_date", "as_of", "status", "observations", "returns", "gaps", "revision"},
                    )
                    self.assertEqual(snap["ticker"], ticker)
                    self.assertEqual(snap["session_date"], session_date)
                    self.assertEqual(snap["status"], "ok")
                    self.assertEqual(snap["gaps"], [])
                    obs = snap["observations"]
                    self.assertGreaterEqual(len(obs), 28)
                    self.assertEqual([o["session_date"] for o in obs], sorted(o["session_date"] for o in obs))
                    self.assertEqual(obs[-1]["session_date"], session_date)
                    for item in obs:
                        self.assertEqual(
                            set(item.keys()),
                            {"id", "observed_at", "fetched_at", "session_date", "close", "currency", "basis", "provider"},
                        )
                        self.assertEqual(item["id"], f"px:{ticker}:{item['session_date']}:close")
                        self.assertEqual(item["basis"], "split_adjusted_close")
                    for horizon in ("5", "20"):
                        ret = snap["returns"][horizon]
                        self.assertIsNotNone(ret["pct"])
                        self.assertTrue(ret["start_id"].startswith(f"px:{ticker}:"))
                        self.assertEqual(ret["end_id"], f"px:{ticker}:{session_date}:close")

    def test_alias_resolution_in_session_market(self):
        snap = dashboard_market.get_session_market("BRK.B", "2026-12-04", "2026-12-04T16:30:00-05:00")
        self.assertEqual(snap["ticker"], "BRK-B")
        self.assertEqual(snap["status"], "ok")
        self.assertEqual(snap["observations"][-1]["id"], "px:BRK-B:2026-12-04:close")

    def test_degraded_missing_bar_suppresses_return(self):
        case = DEGRADED["sessions"]["missing_bar"]
        snap = dashboard_market.get_session_market(
            case["ticker"],
            case["session_date"],
            case["as_of"],
            observations_override=case["observations"],
        )
        self.assertEqual(snap["status"], "partial")
        self.assertIsNone(snap["returns"]["5"]["pct"])
        self.assertTrue(any(g["code"] in {"missing_bar", "insufficient_history"} for g in snap["gaps"]))

    def test_split_adjusted_vs_unresolved_corporate_action(self):
        adjusted = DEGRADED["sessions"]["split_adjusted"]
        ok_snap = dashboard_market.get_session_market(
            adjusted["ticker"],
            adjusted["session_date"],
            adjusted["as_of"],
            observations_override=adjusted["observations"],
        )
        self.assertEqual(ok_snap["status"], "partial")  # 20-session horizon lacks 21 bars, 5-session succeeds
        self.assertEqual(ok_snap["returns"]["5"]["pct"], 2.5)
        self.assertIsNone(ok_snap["returns"]["20"]["pct"])

        unresolved = DEGRADED["sessions"]["unresolved_corporate_action"]
        bad_snap = dashboard_market.get_session_market(
            unresolved["ticker"],
            unresolved["session_date"],
            unresolved["as_of"],
            observations_override=unresolved["observations"],
        )
        self.assertIsNone(bad_snap["returns"]["5"]["pct"])
        self.assertTrue(any(g["code"] == "unresolved_corporate_action" for g in bad_snap["gaps"]))

    def test_holiday_and_weekend_sessions(self):
        holiday = DEGRADED["sessions"]["holiday"]
        h_snap = dashboard_market.get_session_market(holiday["ticker"], holiday["session_date"], holiday["as_of"])
        self.assertEqual(h_snap["status"], "stale")
        self.assertTrue(any(g["code"] == "market_holiday" for g in h_snap["gaps"]))
        self.assertEqual(h_snap["observations"][-1]["session_date"], "2026-11-25")

        weekend = DEGRADED["sessions"]["weekend"]
        w_snap = dashboard_market.get_session_market(weekend["ticker"], weekend["session_date"], weekend["as_of"])
        self.assertEqual(w_snap["status"], "stale")
        self.assertTrue(any(g["code"] == "weekend" for g in w_snap["gaps"]))
        self.assertEqual(w_snap["observations"][-1]["session_date"], "2026-11-27")

    def test_yfinance_provider_timeout_and_lazy_import(self):
        fake_yf = types.ModuleType("yfinance")

        class _TimeoutTicker:
            def __init__(self, symbol):
                self.symbol = symbol

            def history(self, **kwargs):
                raise TimeoutError("yfinance timed out")

        fake_yf.Ticker = _TimeoutTicker
        with patch.dict(sys.modules, {"yfinance": fake_yf}):
            snap = dashboard_market.get_session_market(
                "AAPL",
                "2026-12-04",
                "2026-12-04T16:30:00-05:00",
                provider="yfinance",
                timeout=1.0,
            )
        self.assertEqual(snap["status"], "unavailable")
        self.assertEqual(snap["gaps"][0]["code"], "provider_timeout")


class LiveQuoteTests(unittest.TestCase):
    def setUp(self):
        dashboard_market.clear_market_caches()

    def tearDown(self):
        dashboard_market.clear_market_caches()

    def test_live_quote_up_down_flat_and_zero_denominator(self):
        now = datetime(2026, 12, 4, 11, 0, tzinfo=dashboard_market.get_ny_timezone())
        for key in ("up_move", "down_move", "flat_move", "zero_denominator"):
            dashboard_market.clear_market_caches()
            case = DEGRADED["quotes"][key]
            quote = dashboard_market.get_live_quote(
                case["ticker"],
                fetch_fn=lambda sym, api_key, timeout, raw=case["raw"]: raw,
                api_key="test-key",
                now_fn=lambda: now,
            )
            self.assertEqual(
                set(quote.keys()),
                {
                    "ticker", "price", "previous_close", "change", "change_pct",
                    "currency", "observed_at", "fetched_at", "session", "delay_minutes", "status",
                },
            )
            self.assertEqual(quote["status"], case["expected"]["status"])
            self.assertEqual(quote["change"], case["expected"]["change"])
            self.assertEqual(quote["change_pct"], case["expected"]["change_pct"])
            self.assertEqual(quote["session"], "regular")

    def test_cache_isolation_across_tickers_and_alias_mapping(self):
        now = datetime(2026, 12, 4, 11, 0, tzinfo=dashboard_market.get_ny_timezone())
        seen_symbols = []

        def fake_fetch(sym, api_key, timeout):
            seen_symbols.append(sym)
            if sym == "AAPL":
                return {"c": 102.5, "pc": 100.0, "t": int(now.timestamp())}
            if sym == "BRK.B":
                return {"c": 470.0, "pc": 465.0, "t": int(now.timestamp())}
            return {"c": 425.0, "pc": 420.0, "t": int(now.timestamp())}

        q1 = dashboard_market.get_live_quote("AAPL", fetch_fn=fake_fetch, api_key="k", now_fn=lambda: now)
        q2 = dashboard_market.get_live_quote("MSFT", fetch_fn=fake_fetch, api_key="k", now_fn=lambda: now)
        q3 = dashboard_market.get_live_quote("BRK.B", fetch_fn=fake_fetch, api_key="k", now_fn=lambda: now)
        q4 = dashboard_market.get_live_quote("BRK-B", fetch_fn=fake_fetch, api_key="k", now_fn=lambda: now)

        self.assertEqual(q1["ticker"], "AAPL")
        self.assertEqual(q1["price"], 102.5)
        self.assertEqual(q2["ticker"], "MSFT")
        self.assertEqual(q2["price"], 425.0)
        self.assertEqual(q3["ticker"], "BRK-B")
        self.assertEqual(q4["ticker"], "BRK-B")
        self.assertEqual(seen_symbols, ["AAPL", "MSFT", "BRK.B"])

    def test_timeout_returns_stale_if_cached_else_unavailable(self):
        t0 = datetime(2026, 12, 4, 11, 0, tzinfo=dashboard_market.get_ny_timezone())
        t1 = datetime(2026, 12, 4, 11, 10, tzinfo=dashboard_market.get_ny_timezone())

        # Uncached timeout -> unavailable
        unavail = dashboard_market.get_live_quote(
            "NVDA",
            fetch_fn=lambda sym, key, timeout: (_ for _ in ()).throw(TimeoutError("timeout")),
            api_key="k",
            now_fn=lambda: t0,
        )
        self.assertEqual(unavail["status"], "unavailable")
        self.assertIsNone(unavail["price"])

        # Seed AAPL cache, expire TTL, then timeout -> stale
        dashboard_market.get_live_quote(
            "AAPL",
            fetch_fn=lambda sym, key, timeout: {"c": 102.5, "pc": 100.0, "t": int(t0.timestamp())},
            api_key="k",
            now_fn=lambda: t0,
            cache_ttl=300.0,
        )
        stale = dashboard_market.get_live_quote(
            "AAPL",
            fetch_fn=lambda sym, key, timeout: (_ for _ in ()).throw(TimeoutError("timeout")),
            api_key="k",
            now_fn=lambda: t1,
            cache_ttl=300.0,
        )
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(stale["price"], 102.5)

    def test_rate_limit_blocks_excess_fetches(self):
        t0 = datetime(2026, 12, 4, 11, 0, tzinfo=dashboard_market.get_ny_timezone())
        calls = 0

        def fake_fetch(sym, key, timeout):
            nonlocal calls
            calls += 1
            return {"c": 102.5, "pc": 100.0, "t": int(t0.timestamp())}

        q1 = dashboard_market.get_live_quote(
            "AAPL", fetch_fn=fake_fetch, api_key="k", now_fn=lambda: t0,
            cache_ttl=0.0, rate_limit_max=1, rate_limit_window=60.0,
        )
        q2 = dashboard_market.get_live_quote(
            "AAPL", fetch_fn=fake_fetch, api_key="k", now_fn=lambda: t0,
            cache_ttl=0.0, rate_limit_max=1, rate_limit_window=60.0,
        )
        q3 = dashboard_market.get_live_quote(
            "MSFT", fetch_fn=fake_fetch, api_key="k", now_fn=lambda: t0,
            cache_ttl=0.0, rate_limit_max=1, rate_limit_window=60.0,
        )
        self.assertEqual(calls, 1)
        self.assertEqual(q1["status"], "ok")
        self.assertEqual(q2["status"], "stale")
        self.assertEqual(q3["status"], "unavailable")

    def test_session_detection_and_timezone_fallback(self):
        ny = dashboard_market.get_ny_timezone()
        self.assertEqual(dashboard_market.detect_market_session(datetime(2026, 12, 4, 8, 0, tzinfo=ny)), "pre_market")
        self.assertEqual(dashboard_market.detect_market_session(datetime(2026, 12, 4, 10, 0, tzinfo=ny)), "regular")
        self.assertEqual(dashboard_market.detect_market_session(datetime(2026, 12, 4, 17, 0, tzinfo=ny)), "after_hours")
        self.assertEqual(dashboard_market.detect_market_session(datetime(2026, 12, 4, 21, 0, tzinfo=ny)), "closed")
        self.assertEqual(dashboard_market.detect_market_session(datetime(2026, 11, 26, 12, 0, tzinfo=ny)), "closed")
        self.assertEqual(dashboard_market.detect_market_session(datetime(2026, 12, 5, 12, 0, tzinfo=ny)), "weekend")

        # Verify fallback tz works if ZoneInfo fails.
        import zoneinfo

        with patch.object(zoneinfo, "ZoneInfo", side_effect=RuntimeError("no tzdata")):
            tz = dashboard_market.get_ny_timezone()
            summer = datetime(2026, 7, 15, 12, 0, tzinfo=tz)
            winter = datetime(2026, 12, 4, 12, 0, tzinfo=tz)
            self.assertEqual(summer.utcoffset().total_seconds(), -4 * 3600)
            self.assertEqual(winter.utcoffset().total_seconds(), -5 * 3600)

    def test_optional_dependencies_are_not_required_at_import_time(self):
        blocked = {name: None for name in ("yfinance", "finnhub", "pandas", "dotenv")}
        with patch.dict(sys.modules, blocked):
            from src.app import get_stock_price, get_stock_trend

            self.assertIn("AAPL", get_stock_price.TICKERS_LIST)
            self.assertIsNone(get_stock_trend.get_stock_historical_trend("AAPL"))
            self.assertIn("Missing live quote dependency", get_stock_price.get_realtime_stock_price("AAPL"))


if __name__ == "__main__":
    unittest.main()
