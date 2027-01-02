import json
import tempfile
import unittest
from pathlib import Path

from src.app.publish_research import publish_ticker_session, verify_public_bundle
from src.app.research_brief import build_research_brief


def _row(
    title: str,
    pub_date: str,
    tickers: list[str],
    *,
    summary: str = "Company financial update.",
    publisher: str = "Yahoo",
    link: str = "https://example.com/news",
    sentiment: str = "Neutral",
    score: float = 0.75,
    sentiment_model: str = "finbert-v1",
    first_observed_at: str | None = None,
) -> dict:
    item = {
        "title": title,
        "summary": summary,
        "pubDate": pub_date,
        "publisher": publisher,
        "link": link,
        "affected_tickers": tickers,
        "sentiment": sentiment,
        "sentiment_score": score,
        "sentiment_model": sentiment_model,
    }
    if first_observed_at is not None:
        item["first_observed_at"] = first_observed_at
    return item


def _stub_market(ticker: str, session_date: str, as_of: str) -> dict:
    obs_start = {
        "id": f"px:{ticker}:2026-12-07:close",
        "observed_at": "2026-12-07T16:00:00-05:00",
        "fetched_at": as_of,
        "session_date": "2026-12-07",
        "close": 450.00,
        "currency": "USD",
        "basis": "split_adjusted_close",
        "provider": "yfinance",
    }
    obs_end = {
        "id": f"px:{ticker}:{session_date}:close",
        "observed_at": f"{session_date}T16:00:00-05:00",
        "fetched_at": as_of,
        "session_date": session_date,
        "close": 455.00,
        "currency": "USD",
        "basis": "split_adjusted_close",
        "provider": "yfinance",
    }
    return {
        "ticker": ticker,
        "session_date": session_date,
        "as_of": as_of,
        "status": "ok",
        "observations": [obs_start, obs_end],
        "returns": {
            "5": {"pct": 1.11, "start_id": obs_start["id"], "end_id": obs_end["id"]},
            "20": {"pct": 2.50, "start_id": obs_start["id"], "end_id": obs_end["id"]},
        },
        "gaps": [],
        "revision": "stub-mkt-1",
    }


class ResearchBriefTests(unittest.TestCase):
    def test_boilerplate_summary_does_not_merge_unrelated_headlines(self):
        boilerplate = (
            "Today's big story: Congress Just Voted To Ban Chinese Cars. "
            "Tesla Has $21 Billion Riding On China's Answer."
        )
        snapshot = {
            "a1": _row(
                "Own Amazon? Its Anthropic Profit Isn't Cash",
                "2026-12-18 22:00:00",
                ["AMZN"],
                summary=boilerplate,
                link="https://example.com/a1",
            ),
            "a2": _row(
                "Can Amazon Stock Gain 30% In Three Years?",
                "2026-12-18 21:00:00",
                ["AMZN"],
                summary=boilerplate,
                link="https://example.com/a2",
            ),
            "a3": _row(
                "Amazon Stock: Can AWS Reach $1 Trillion In Time?",
                "2026-12-18 20:00:00",
                ["AMZN"],
                summary=boilerplate,
                link="https://example.com/a3",
            ),
            "a4": _row(
                "Tesla EV Charging Expansion Draws Market Attention",
                "2026-12-18 19:00:00",
                ["MSFT"],
                summary=f"{boilerplate} Microsoft cloud remains mentioned in passing.",
                link="https://example.com/a4",
            ),
        }
        brief = build_research_brief(
            "AMZN",
            "2026-12-18",
            "2026-12-19T06:35:00+07:00",
            snapshot=snapshot,
            collection_status={"status": "ok", "collection_at": "2026-12-19T06:35:00+07:00"},
            limit=5,
        )
        self.assertEqual(len(brief["events"]), 3)
        self.assertTrue(all(len(evt["article_ids"]) == 1 for evt in brief["events"]))

    def test_legitimate_rewrite_merges_and_prefers_headline_match_lead(self):
        shared_summary = (
            "Better late than never? Apple (AAPL) inked its first offshore wind deal, "
            "a 100MW power purchase agreement with German energy giant EnBW, trailing rivals."
        )
        snapshot = {
            "sum_only": _row(
                "Apple Signs Deal With German Offshore Wind Power Firm Windkraft",
                "2026-12-14 22:00:00",
                ["AAPL", "GOOGL"],
                summary=f"{shared_summary} Alphabet also invested in renewables.",
                link="https://example.com/sum-only",
            ),
            "head_hit": _row(
                "Apple Inks First Offshore Wind Deal, Trailing Microsoft, Alphabet and Amazon",
                "2026-12-14 20:00:00",
                ["AAPL", "GOOGL"],
                summary=f"{shared_summary} Alphabet also invested in renewables.",
                link="https://example.com/head-hit",
            ),
        }
        brief = build_research_brief(
            "GOOGL",
            "2026-12-14",
            "2026-12-15T06:35:00+07:00",
            snapshot=snapshot,
            collection_status={"status": "ok", "collection_at": "2026-12-15T06:35:00+07:00"},
            limit=3,
        )
        self.assertEqual(len(brief["events"]), 1)
        event = brief["events"][0]
        self.assertEqual(
            event["text"],
            "Apple Inks First Offshore Wind Deal, Trailing Microsoft, Alphabet and Amazon",
        )
        self.assertEqual(event["article_ids"][0], "head_hit")
        self.assertCountEqual(event["article_ids"], ["head_hit", "sum_only"])

    def test_event_ranking_prefers_headline_match_with_summary_fallback(self):
        snapshot = {
            "s_new": _row(
                "Netflix Stock Fell A Third, Its Business Did Not",
                "2026-12-30 23:00:00",
                ["AAPL"],
                summary="Streaming competition with Apple services continues.",
                link="https://example.com/s-new",
            ),
            "h1": _row(
                "Apple unveils new M-series desktop lineup",
                "2026-12-30 20:00:00",
                ["AAPL"],
                summary="Apple announced updated hardware.",
                link="https://example.com/h1",
            ),
            "h2": _row(
                "Apple expands manufacturing capacity in India",
                "2026-12-29 19:00:00",
                ["AAPL"],
                summary="Supply chain diversification accelerates.",
                link="https://example.com/h2",
            ),
            "h3": _row(
                "Apple services revenue reaches quarterly milestone",
                "2026-12-28 18:00:00",
                ["AAPL"],
                summary="App Store and cloud growth continue.",
                link="https://example.com/h3",
            ),
        }
        brief = build_research_brief(
            "AAPL",
            "2026-12-30",
            "2026-12-31T06:35:00+07:00",
            snapshot=snapshot,
            collection_status={"status": "ok", "collection_at": "2026-12-31T06:35:00+07:00"},
            limit=3,
        )
        self.assertEqual([evt["article_ids"][0] for evt in brief["events"]], ["h1", "h2", "h3"])

        brief_fallback = build_research_brief(
            "AAPL",
            "2026-12-30",
            "2026-12-31T06:35:00+07:00",
            snapshot={"s_new": snapshot["s_new"], "h1": snapshot["h1"]},
            collection_status={"status": "ok", "collection_at": "2026-12-31T06:35:00+07:00"},
            limit=3,
        )
        self.assertEqual([evt["article_ids"][0] for evt in brief_fallback["events"]], ["h1", "s_new"])

    def test_multi_day_boilerplate_recaps_stay_separate(self):
        recap_summary = (
            "(Updates with market moves at the end of the day, and other changes, if any.) "
            "The Dow Jones Industrial Average swung sharply on chip and rate concerns."
        )
        snapshot = {
            "d1": _row(
                "Update: Nvidia Sell-Off Drags Dow in Worst Session",
                "2026-12-10 22:00:00",
                ["NVDA"],
                summary=recap_summary,
                link="https://example.com/d1",
            ),
            "d2": _row(
                "Update: Dow Extends Pullback Amid Boeing, Nvidia Sell-Off",
                "2026-12-14 22:00:00",
                ["NVDA"],
                summary=recap_summary,
                link="https://example.com/d2",
            ),
        }
        brief = build_research_brief(
            "NVDA",
            "2026-12-14",
            "2026-12-15T06:35:00+07:00",
            snapshot=snapshot,
            collection_status={"status": "ok", "collection_at": "2026-12-15T06:35:00+07:00"},
            limit=3,
        )
        self.assertEqual(len(brief["events"]), 2)
        self.assertEqual([evt["article_ids"][0] for evt in brief["events"]], ["d2", "d1"])

    def test_publish_ticker_session_uses_research_brief_lead_and_grouping(self):
        boilerplate = (
            "Today's big story: Congress Just Voted To Ban Chinese Cars. "
            "Tesla Has $21 Billion Riding On China's Answer."
        )
        shared_summary = (
            "Cloud infrastructure buyers signed long-term enterprise capacity agreements "
            "across North America and Europe while comparing vendor pricing."
        )
        snapshot = {
            "b1": _row(
                "Microsoft Expands Enterprise Security Suite",
                "2026-12-14 21:00:00",
                ["MSFT"],
                summary=boilerplate,
                link="https://example.com/b1",
                first_observed_at="2026-12-14T21:05:00+07:00",
            ),
            "b2": _row(
                "Microsoft Faces Fresh Antitrust Questions in Europe",
                "2026-12-14 20:00:00",
                ["MSFT"],
                summary=boilerplate,
                link="https://example.com/b2",
                first_observed_at="2026-12-14T20:05:00+07:00",
            ),
            "sum_only": _row(
                "Tesla EV Charging Infrastructure Supports Competitive Position",
                "2026-12-14 22:00:00",
                ["MSFT", "TSLA"],
                summary=f"{shared_summary} Microsoft Azure remained in focus.",
                link="https://example.com/sum-only",
                first_observed_at="2026-12-14T22:05:00+07:00",
            ),
            "head_hit": _row(
                "Tesla EV Charging Infrastructure Expands With Microsoft Azure Deal",
                "2026-12-14 19:00:00",
                ["MSFT", "TSLA"],
                summary=f"{shared_summary} Microsoft Azure remained in focus.",
                link="https://example.com/head-hit",
                first_observed_at="2026-12-14T19:05:00+07:00",
            ),
        }

        def fake_llm(prompt, *, model_id, timeout):
            payload = json.loads(prompt.split("INPUT BUNDLE:\n", 1)[1])
            return {
                "ticker": payload["ticker"],
                "bundle_id": payload["bundle_id"],
                "stance": "Wait",
                "horizon_sessions": 5,
                "reasons": [
                    {
                        "text": "Shares closed at $455.00 after mixed headlines.",
                        "evidence_ids": [payload["key_observations"][-1]["id"], "head_hit"],
                    }
                ],
                "counterevidence": [],
                "limitations": ["Synthetic test fixture."],
                "reconsideration": "Re-evaluate after the next session close.",
            }, {"prompt_tokens": 50, "completion_tokens": 25, "total_tokens": 75}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = publish_ticker_session(
                "MSFT",
                "2026-12-14",
                "2026-12-15T06:35:00+07:00",
                publish_dir=root / "pub",
                shadow_dir=root / "shadow",
                market_fn=_stub_market,
                snapshot=snapshot,
                collection_status={"status": "ok", "collection_at": "2026-12-15T06:35:00+07:00"},
                llm_client=fake_llm,
                allow_public_stance=True,
            )
            bundle = json.loads(Path(result["public_bundle_path"]).read_text(encoding="utf-8"))
            verify_public_bundle(bundle)
            self.assertEqual(len(bundle["events"]), 3)
            merged_event = next(evt for evt in bundle["events"] if "head_hit" in evt["article_ids"])
            self.assertEqual(
                merged_event["text"],
                "Tesla EV Charging Infrastructure Expands With Microsoft Azure Deal",
            )
            self.assertEqual(merged_event["article_ids"][0], "head_hit")
            self.assertCountEqual(merged_event["article_ids"], ["head_hit", "sum_only"])
            b1_event = next(evt for evt in bundle["events"] if "b1" in evt["article_ids"])
            b2_event = next(evt for evt in bundle["events"] if "b2" in evt["article_ids"])
            self.assertNotEqual(b1_event["id"], b2_event["id"])
            self.assertEqual(b1_event["article_ids"], ["b1"])
            self.assertEqual(b2_event["article_ids"], ["b2"])


if __name__ == "__main__":
    unittest.main()
