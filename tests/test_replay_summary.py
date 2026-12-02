import unittest

from src.app.replay_summary import summarize_news


class ReplaySummaryTests(unittest.TestCase):
    def test_empty_selection_yields_no_statements(self):
        self.assertEqual(summarize_news([]), [])

    def test_similar_headlines_keep_their_own_ids_in_selection_order(self):
        releases = {"news_id": "20", "title": "Apple releases quarterly results"}
        previews = {"news_id": "10", "title": "Apple previews quarterly results"}
        article_without_headline = {
            "news_id": "30",
            "title": "  ",
            "summary": " Apple schedules an investor call. ",
        }

        statements = summarize_news([releases, previews, article_without_headline])

        self.assertEqual(
            statements,
            [
                {"text": "Apple releases quarterly results", "news_ids": ["20"]},
                {"text": "Apple previews quarterly results", "news_ids": ["10"]},
                {"text": "Apple schedules an investor call.", "news_ids": ["30"]},
            ],
        )
        self.assertEqual(summarize_news([previews, article_without_headline]), statements[1:])

    def test_story_without_text_yields_no_statement(self):
        self.assertEqual(summarize_news([{"news_id": "20", "title": "", "summary": None}]), [])

    def test_summary_keeps_first_three_distinct_headlines_and_cites_duplicates(self):
        articles = [
            {"news_id": "20", "title": "Apple releases quarterly results"},
            {"news_id": "10", "title": "Apple previews quarterly results"},
            {"news_id": "30", "title": "Apple schedules an investor call"},
            {"news_id": "40", "title": "Apple opens a new store"},
            {"news_id": "50", "title": "Apple releases quarterly results"},
        ]

        statements = summarize_news(articles)

        self.assertEqual([statement["news_ids"] for statement in statements], [["20", "50"], ["10"], ["30"]])
