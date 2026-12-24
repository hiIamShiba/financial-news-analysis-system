"""Replay the published Dec 23 gap without assuming what Yahoo returned."""

import json
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.app import dashboard_market as market


FIXTURE = Path(__file__).resolve().parents[1] / "data/fixtures/market/missing-close-2026-12-23.json"


def replay_history(provider, ticker, case, closes):
    """Supply the daily rows at the Ticker.history boundary without a network call."""
    def history(*, start, end, **kwargs):
        rows = [(date.fromisoformat(day), {"Close": value})
                for day, value in sorted(closes.items()) if start <= day < end]
        return SimpleNamespace(empty=not rows, iterrows=lambda: iter(rows))

    provider.Ticker = lambda symbol: SimpleNamespace(history=history)
    return market.get_session_market(ticker, case["session_date"], case["as_of"], provider="yfinance")


class MarketCloseIncidentTests(unittest.TestCase):
    def test_missing_row_and_nonfinite_close_produce_the_same_published_gap(self):
        case = json.loads(FIXTURE.read_text(encoding="utf-8"))
        provider = SimpleNamespace()
        modules = patch.dict(sys.modules, {"yfinance": provider})
        modules.start()
        self.addCleanup(modules.stop)
        previous = case["prior_session_date"]
        self.assertEqual(len(case["tickers"]), 15)
        for i, ticker in enumerate(case["tickers"]):
            with self.subTest(ticker=ticker):
                rows = {day: prices[i] for day, prices in case["shared_closes"].items()}
                rows[case["session_date"]] = case["current_only_closes"][i]
                absent = replay_history(provider, ticker, case, rows)
                nonfinite = replay_history(provider, ticker, case, {**rows, previous: float("nan")})
                self.assertEqual(absent, nonfinite)
                self.assertEqual([gap["code"] for gap in absent["gaps"]], ["missing_bar"] * 2)
                self.assertTrue(all(previous in gap["reason"] for gap in absent["gaps"]))
                self.assertTrue(all(ret["pct"] is None for ret in absent["returns"].values()))

                # The same request bounds and cutoff accept a usable Dec 22 close.
                complete = replay_history(provider, ticker, case, {**rows, previous: case["prior_only_closes"][i]})
                self.assertEqual(complete["status"], "ok")
                self.assertEqual(complete["observations"][-2]["session_date"], previous)
                for horizon, start in (("5", "2026-12-16"), ("20", "2026-11-24")):
                    expected = (rows[case["session_date"]] / rows[start] - 1) * 100
                    self.assertAlmostEqual(complete["returns"][horizon]["pct"], expected, places=5)
