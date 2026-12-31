import json
import unittest
from unittest.mock import patch

from evaluation import relevance_refine as refine
from evaluation.relevance_v2 import VERSION, decide


class RefinementTests(unittest.TestCase):
    def test_company_boundaries_and_specific_roles(self):
        cases = [
            ("V", "New student visa requirements", "exclude"),
            ("V", "NYSE:V reports higher revenue", "keep"),
            ("META", "Meta-analysis reports stronger results", "exclude"),
            ("META", "Meta-backed loan attracts investors", "keep"),
            ("BRK-B", "BRK.A earnings announcement", "keep"),
            ("MSFT", "Outlook for bank profits improves", "exclude"),
            ("MSFT", "Outlook outage disrupts flights", "defer"),
            ("MSFT", "Microsoft-backed startup launches new app", "exclude"),
            ("AAPL", "Former Apple executive joins a rival", "exclude"),
            ("AAPL", "Former Apple executive says Apple cut its prices", "keep"),
            ("TSLA", "Premarket movers: other companies gain", "defer"),
            ("WMT", "WMT and NVDA earnings this week", "keep"),
        ]
        for ticker, text, expected in cases:
            with self.subTest(text=text):
                decision = decide(ticker, text, "Details follow.")
                self.assertEqual(decision["action"], expected)
                self.assertEqual(decision["final"], "keep" if expected == "defer" else expected)

    def test_review_fields_cannot_resolve_deferrals(self):
        source = {"pair": dict(ticker="NVDA", title="Premarket movers", summary="Stocks gain.")}
        rows = [dict(pair_id="pair", decisions={}, article=label, snippet=label)
                for label in ("relevant", "irrelevant", "unknown", "unreviewed")]
        refine.add_v2(rows, source)
        for row in rows:
            self.assertEqual(row["decisions"][VERSION],
                             dict(action="defer", reason="incomplete_roundup", final="keep"))

    def test_volume_counts_one_lookup_per_story(self):
        story = dict(title="Premarket movers", summary="Shares rise.", pubDate="2026-12-04",
                     affected_tickers=["AAPL", "AAPL", "MSFT"])
        days = refine.daily_volume({"1": story, "2": dict(story, pubDate="2026-12-02")},
                                   {"days": 2, "through": "2026-12-04"})
        self.assertEqual(days["2026-12-03"]["pairs"], 0)
        self.assertEqual(days["2026-12-04"], dict(articles=1, pairs=2, lookups=1, deferred=2))
        report = refine.workload(days, seconds=90, cost=.25)
        self.assertEqual(report["hours"], .05)
        self.assertEqual(report["lookup_cost_usd"], .25)

    def test_policy_drift_stops_run(self):
        with patch.object(refine, "policy_digest", return_value="changed"):
            with self.assertRaisesRegex(ValueError, "policy, guide or data changed"):
                refine.benchmark()

    def test_frozen_replay_and_fallback_cost(self):
        rows, report = refine.benchmark()
        self.assertEqual(len(rows), 200)
        self.assertEqual(report["deferred"]["secondary_predictions"], 0)
        self.assertEqual(report["deferred"]["pairs"], 29)
        self.assertEqual(report["workload"]["lookups"], 1240)
        self.assertEqual(report["workload"]["deferred"], 1742)
        self.assertEqual(report["rollout"], "not_evaluated")
        policy = report["groups"]["overall"]["policies"][VERSION]
        self.assertEqual(policy["article_actions"]["relevant"], dict(keep=2, exclude=0, defer=17))
        self.assertEqual(policy["final_articles"], report["sensitivity"]["keep"]["article"])
        self.assertEqual(report["sensitivity"]["exclude"]["article"]["relevant_kept"], 2)
        self.assertEqual(policy["final_articles"]["irrelevant_removed"], 0)
        self.assertEqual(policy["final_snippets"]["irrelevant_removed"], 90)
        self.assertEqual(report["acceptance_plan"]["retention_min"], .95)
        self.assertEqual(report["acceptance_plan"]["removal_min"], .5)
        self.assertNotIn("NaN", json.dumps(report, allow_nan=False))
