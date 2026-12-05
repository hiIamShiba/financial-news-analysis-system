import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from src.app.company_brief import build_company_brief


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
    sentiment_model: str | None = "finbert-v1",
    first_observed_at: str | None = None,
    revisions: list[dict] | None = None,
    original: dict | None = None,
    revised_at: str | None = None,
    is_update: bool = False,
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
    }
    if sentiment_model is not None:
        item["sentiment_model"] = sentiment_model
    if first_observed_at is not None:
        item["first_observed_at"] = first_observed_at
    if revisions is not None:
        item["revisions"] = revisions
    if original is not None:
        item["original"] = original
    if revised_at is not None:
        item["revised_at"] = revised_at
    if is_update:
        item["is_update"] = True
    return item


class CompanyBriefTests(unittest.TestCase):
    def test_vietnam_timezone_cutoff_window_and_availability(self):
        snapshot = {
            "in_window": _row(
                "Apple unveils new silicon roadmap",
                "2026-12-03 21:00:00",
                ["AAPL"],
                first_observed_at="2026-12-04T08:10:00+07:00",
                link="https://example.com/1",
            ),
            "late_arrival": _row(
                "Apple late arrival story",
                "2026-12-03 20:00:00",
                ["AAPL"],
                first_observed_at="2026-12-04T09:00:00+07:00",
                link="https://example.com/2",
            ),
            "too_old": _row(
                "Apple outside 7-day window",
                "2026-11-26 23:59:59",
                ["AAPL"],
                link="https://example.com/3",
            ),
            "after_cutoff": _row(
                "Apple next-session story",
                "2026-12-04 19:00:00",
                ["AAPL"],
                link="https://example.com/4",
            ),
            "substring_collision": _row(
                "Apple peer ticker test",
                "2026-12-03 18:00:00",
                ["AAP", "AAPLA"],
                link="https://example.com/5",
            ),
        }

        brief = build_company_brief(
            "AAPL",
            "2026-12-03",
            "2026-12-04T08:17:00+07:00",
            snapshot=snapshot,
            collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
        )
        self.assertEqual([a["id"] for a in brief["articles"]], ["in_window"])
        art = brief["articles"][0]
        self.assertEqual(art["published_at"], "2026-12-03T21:00:00+07:00")
        self.assertEqual(art["first_observed_at"], "2026-12-04T08:10:00+07:00")
        self.assertEqual(art["availability_mode"], "recorded")
        self.assertEqual(brief["availability_mode"], "recorded")
        self.assertEqual(brief["stats"]["excluded"]["late_arrival"], 1)

    def test_legacy_row_marks_historical_reconstruction_and_unknown_model(self):
        snapshot = {
            "legacy": _row(
                "Apple expands services margin",
                "2026-05-11 15:00:00",
                ["AAPL"],
                sentiment_model=None,
                first_observed_at=None,
            )
        }
        brief = build_company_brief(
            "AAPL",
            date(2026, 5, 12),
            "2026-05-12T23:59:59+07:00",
            snapshot=snapshot,
            collection_status={"status": "ok", "collection_at": "2026-05-12T23:59:59+07:00"},
        )
        self.assertEqual(brief["availability_mode"], "historical_reconstruction")
        self.assertEqual(brief["articles"][0]["availability_mode"], "historical_reconstruction")
        self.assertEqual(brief["articles"][0]["sentiment"]["model"], "unknown")

    def test_post_cutoff_correction_ignored_at_earlier_cutoff(self):
        snapshot = {
            "rev_story": _row(
                "Apple reports initial App Store growth",
                "2026-12-03 19:00:00",
                ["AAPL"],
                summary="Initial headline text.",
                first_observed_at="2026-12-03T19:05:00+07:00",
                revisions=[
                    {
                        "effective_at": "2026-12-03T19:05:00+07:00",
                        "title": "Apple reports initial App Store growth",
                        "sentiment": "Neutral",
                        "sentiment_score": 0.60,
                    },
                    {
                        "effective_at": "2026-12-04T12:00:00+07:00",
                        "title": "Correction: Apple revises App Store revenue upward",
                        "sentiment": "Positive",
                        "sentiment_score": 0.91,
                    },
                ],
            )
        }

        early = build_company_brief(
            "AAPL",
            "2026-12-03",
            "2026-12-04T08:17:00+07:00",
            snapshot=snapshot,
            collection_status={"status": "ok", "collection_at": "2026-12-04T08:17:00+07:00"},
        )
        self.assertEqual(early["articles"][0]["title"], "Apple reports initial App Store growth")
        self.assertEqual(early["articles"][0]["sentiment"]["label"], "Neutral")

        later = build_company_brief(
            "AAPL",
            "2026-12-04",
            "2026-12-04T16:00:00+07:00",
            snapshot=snapshot,
            collection_status={"status": "ok", "collection_at": "2026-12-04T16:00:00+07:00"},
        )
        self.assertEqual(later["articles"][0]["title"], "Correction: Apple revises App Store revenue upward")
        self.assertEqual(later["articles"][0]["sentiment"]["label"], "Positive")

    def test_relevance_foil_filtered_before_limiting_and_shared_article_distinct(self):
        snapshot = {
            "foil": _row(
                "Forget Apple: Buy This Rival Instead",
                "2026-12-04 23:59:00",
                ["AAPL"],
                summary="Worried about Apple? Try another hardware vendor instead.",
                link="https://example.com/foil",
            ),
            "shared": _row(
                "Apple and Microsoft urge post-quantum encryption overhaul",
                "2026-12-04 22:00:00",
                ["AAPL", "MSFT"],
                sentiment="Positive",
                score=0.88,
                link="https://example.com/shared",
            ),
            "d2": _row(
                "Apple unveils retail expansion",
                "2026-12-04 21:00:00",
                ["AAPL"],
                link="https://example.com/d2",
            ),
            "d3": _row(
                "Apple iPhone Duo supply chain ramps up",
                "2026-12-04 20:00:00",
                ["AAPL"],
                link="https://example.com/d3",
            ),
        }
        brief = build_company_brief(
            "AAPL",
            "2026-12-04",
            "2026-12-05T08:17:00+07:00",
            snapshot=snapshot,
            collection_status={"status": "ok", "collection_at": "2026-12-05T08:17:00+07:00"},
            limit=3,
        )
        self.assertEqual(len(brief["events"]), 3)
        ids = [a["id"] for a in brief["articles"]]
        self.assertNotIn("foil", ids)
        shared_art = next(a for a in brief["articles"] if a["id"] == "shared")
        self.assertTrue(shared_art["relevance"]["shared_article"])
        self.assertEqual(shared_art["sentiment"]["scope"], "whole_article")
        self.assertIn("company_implication", shared_art["sentiment"])

    def test_syndicated_duplicates_grouped_and_material_update_preserved(self):
        snapshot = {
            "orig": _row(
                "Apple iPhone Duo faces foldable screen complaints",
                "2026-12-03 20:00:00",
                ["AAPL"],
                summary="Users report hinge and screen issues on the new foldable iPhone.",
                publisher="Yahoo",
                link="https://example.com/orig",
            ),
            "syndicated": _row(
                "Apple iPhone Duo faces foldable screen complaints",
                "2026-12-04 19:00:00",
                ["AAPL"],
                summary="Users report hinge and screen issues on the new foldable iPhone.",
                publisher="Benzinga",
                link="https://example.com/synd",
            ),
            "update": _row(
                "Apple issues iPhone Duo screen replacement program update",
                "2026-12-04 22:00:00",
                ["AAPL"],
                summary="Apple clarifies repair timelines and free screen replacements.",
                publisher="Yahoo",
                link="https://example.com/upd",
                is_update=True,
            ),
        }
        brief = build_company_brief(
            "AAPL",
            "2026-12-04",
            "2026-12-05T08:17:00+07:00",
            snapshot=snapshot,
            collection_status={"status": "ok", "collection_at": "2026-12-05T08:17:00+07:00"},
            limit=3,
        )
        self.assertEqual(len(brief["events"]), 2)
        self.assertTrue(brief["events"][0]["is_update"])
        self.assertEqual(brief["events"][0]["article_ids"], ["update"])
        self.assertCountEqual(brief["events"][1]["article_ids"], ["syndicated", "orig"])

    def test_stale_collection_and_quiet_week_gaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs_path = Path(tmp) / "collection_runs.jsonl"
            runs_path.write_text(
                json.dumps({
                    "run_id": 1,
                    "started_at": "2026-12-02T08:00:00+07:00",
                    "finished_at": "2026-12-02T08:05:00+07:00",
                    "anomalies": [],
                }) + "\n",
                encoding="utf-8",
            )
            brief = build_company_brief(
                "BRK-B",
                "2026-12-04",
                "2026-12-05T08:17:00+07:00",
                snapshot={},
                collection_runs_path=runs_path,
            )
            gap_codes = {g["code"] for g in brief["gaps"]}
            self.assertIn("stale_collection", gap_codes)
            self.assertIn("no_qualifying_events", gap_codes)
            self.assertEqual(brief["articles"], [])
            self.assertEqual(brief["events"], [])


if __name__ == "__main__":
    unittest.main()
