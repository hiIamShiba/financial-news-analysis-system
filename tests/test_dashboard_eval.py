import json
import tempfile
import unittest
from pathlib import Path

from evaluation.dashboard_eval import (
    build_gate_b_cohorts,
    evaluate_gate_a_automated,
    evaluate_gate_a_human,
    evaluate_gate_b,
    load_bundles_from_dir,
    main as eval_main,
    render_scorecard_markdown,
)


def _make_cohort(session_date, buy_return=2.0, always_return=0.5, trailing_pos_return=-0.2):
    return {
        "session_date": session_date,
        "decisions": [
            {
                "ticker": "AAPL",
                "stance": "Consider buying",
                "availability_mode": "recorded",
                "trailing_5d_pct": -1.0,
                "entry_open": 100.0,
                "exit_close": 100.0 * (1.0 + buy_return / 100.0),
            },
            {
                "ticker": "MSFT",
                "stance": "Wait",
                "availability_mode": "recorded",
                "trailing_5d_pct": 1.5,
                "entry_open": 100.0,
                "exit_close": 100.0 * (1.0 + trailing_pos_return / 100.0),
            },
            {
                "ticker": "NVDA",
                "stance": "Avoid buying",
                "availability_mode": "recorded",
                "trailing_5d_pct": -2.0,
                "entry_open": 100.0,
                "exit_close": 100.0 * (1.0 + (always_return - buy_return) / 100.0),
            },
        ],
    }


class DashboardEvalTests(unittest.TestCase):
    def test_gate_a_automated_on_fixtures(self):
        fixtures_dir = Path(__file__).resolve().parents[1] / "data" / "fixtures" / "reports"
        bundles = load_bundles_from_dir(fixtures_dir)
        res = evaluate_gate_a_automated(bundles)
        self.assertEqual(res["total_bundles"], 5)
        self.assertTrue(res["passed"])
        self.assertEqual(res["leakage_failures"], 0)
        self.assertEqual(res["citation_failures"], 0)

    def test_gate_a_human_adjudication_counts_unevaluable_as_failure(self):
        reviews = []
        for idx in range(100):
            verdict = "supported" if idx < 95 else ("unevaluable" if idx < 98 else "unsupported")
            reviews.append({
                "report_id": f"rep-{idx % 32}",
                "claim_id": f"c-{idx}",
                "reviewer_1_verdict": "supported" if idx == 95 else verdict,
                "reviewer_2_verdict": verdict,
                "adjudicated_verdict": verdict if idx == 95 else None,
                "materially_misleading": False,
            })
        res = evaluate_gate_a_human(reviews)
        self.assertEqual(res["total_claims"], 100)
        self.assertEqual(res["distinct_reports"], 32)
        self.assertEqual(res["supported_claims"], 95)
        self.assertEqual(res["unevaluable_claims"], 3)
        self.assertEqual(res["unsupported_claims"], 2)
        self.assertEqual(res["disputed_claims"], 1)
        self.assertTrue(res["passed"])

        # Below 95% fails
        reviews[0]["adjudicated_verdict"] = "unevaluable"
        self.assertFalse(evaluate_gate_a_human(reviews)["passed"])

    def test_gate_b_excludes_historical_reconstruction_and_computes_bootstrap_ci(self):
        bundles = [
            {
                "ticker": "AAPL",
                "session_date": "2026-12-01",
                "availability_mode": "historical_reconstruction",
                "market": {"returns": {"5": {"pct": 1.0}}},
                "assessment": {"stance": "Consider buying"},
            },
            {
                "ticker": "AAPL",
                "session_date": "2026-12-01",
                "availability_mode": "recorded",
                "market": {"returns": {"5": {"pct": 1.0}}},
                "assessment": {"stance": "Consider buying"},
            },
        ]
        bars = {
            "AAPL": [
                {"session_date": "2026-12-01", "open": 99.0, "close": 100.0},
                {"session_date": "2026-12-02", "open": 100.0, "close": 101.0},  # entry open
                {"session_date": "2026-12-03", "open": 101.0, "close": 102.0},
                {"session_date": "2026-12-04", "open": 102.0, "close": 103.0},
                {"session_date": "2026-12-07", "open": 103.0, "close": 104.0},
                {"session_date": "2026-12-08", "open": 104.0, "close": 105.0},  # 5th session close
            ]
        }
        cohorts, meta = build_gate_b_cohorts(bundles, bars)
        self.assertEqual(meta["excluded_historical_reconstruction"], 1)
        self.assertEqual(len(cohorts), 1)
        self.assertEqual(cohorts[0]["decisions"][0]["entry_session"], "2026-12-02")
        self.assertEqual(cohorts[0]["decisions"][0]["exit_session"], "2026-12-08")

        # 60 strong prospective cohorts across 5 tickers passes Gate B
        tickers = ["AAPL", "MSFT", "NVDA", "GOOGL", "AMZN"]
        strong_cohorts = []
        for i in range(60):
            t_buy = tickers[i % 5]
            strong_cohorts.append({
                "session_date": f"2026-10-{(i % 28) + 1:02d}",
                "decisions": [
                    {
                        "ticker": t_buy,
                        "stance": "Consider buying",
                        "availability_mode": "recorded",
                        "trailing_5d_pct": -0.5,
                        "entry_open": 100.0,
                        "exit_close": 104.0,
                    },
                    {
                        "ticker": "JPM",
                        "stance": "Wait",
                        "availability_mode": "recorded",
                        "trailing_5d_pct": 1.0,
                        "entry_open": 100.0,
                        "exit_close": 99.5,
                    },
                ],
            })
        res = evaluate_gate_b(strong_cohorts, n_bootstrap=200)
        self.assertEqual(res["prospective_sessions"], 60)
        self.assertEqual(res["matured_buy_calls"], 60)
        self.assertEqual(res["distinct_buy_tickers"], 5)
        self.assertTrue(res["passed"])
        for baseline in ("always_buy", "stay_cash", "positive_trailing_5d"):
            self.assertGreater(res["paired_differences"][baseline]["ci_95"][0], 0.0)

    def test_scorecard_cli_distinguishes_engineering_vs_public_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            scorecard_path = Path(tmp) / "SCORECARD.md"
            fixtures_dir = Path(__file__).resolve().parents[1] / "data" / "fixtures" / "reports"
            rc = eval_main(["--publish-dir", str(fixtures_dir), "--scorecard", str(scorecard_path)])
            self.assertEqual(rc, 0)
            md = scorecard_path.read_text(encoding="utf-8")
            self.assertIn("**Engineering Complete:** YES", md)
            self.assertIn("**Public Stance Approved:** PENDING", md)


if __name__ == "__main__":
    unittest.main()
