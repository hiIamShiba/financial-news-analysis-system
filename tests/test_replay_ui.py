import json
import os
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest


APP_PATH = Path(__file__).resolve().parents[1] / "src" / "app" / "app.py"
STORY_ANCHOR = "article-140274049"
STORY_TITLE = "Elon Musk To Join Trump On China State Visit. Tesla Stock Sinks."
STORY_SOURCE = (
    "https://finnhub.io/api/news?id="
    "abae73ce18e21fdb4ec873bdc6b85be05a045c00fe4bc230db27a75c87230597"
)
LIVE_MODULES = ("get_stock_price", "get_stock_trend", "main_agent", "model_manager")


class ReplayUITests(unittest.TestCase):
    def setUp(self):
        for key in ("FINNHUB_API_KEY", "GROQ_API_KEY"):
            if key in os.environ:
                self.addCleanup(os.environ.__setitem__, key, os.environ.pop(key))

        for name in (*LIVE_MODULES, *(f"src.app.{name}" for name in LIVE_MODULES)):
            if name in sys.modules:
                self.addCleanup(sys.modules.__setitem__, name, sys.modules[name])
            else:
                self.addCleanup(sys.modules.pop, name, None)
            sys.modules[name] = None

        # AppTest bypasses the Streamlit CLI bootstrap that adds the app directory.
        app_import_path = patch.object(sys, "path", [str(APP_PATH.parent), *sys.path])
        app_import_path.start()
        self.addCleanup(app_import_path.stop)
        self.app = AppTest.from_file(str(APP_PATH)).run()
        self.assertFalse(self.app.exception)

    def article_headings(self):
        return {
            heading.proto.anchor: heading.value
            for heading in self.app.subheader
            if heading.proto.anchor.startswith("article-")
        }

    def citation_targets(self):
        markdown = "\n".join(element.value for element in self.app.markdown)
        return set(re.findall(r"\]\(#(article-[^)]+)\)", markdown))

    def test_cutoff_changes_rendered_cards_and_their_citations(self):
        self.assertEqual(self.app.selectbox(key="ticker").value, "AAPL")
        self.assertEqual(self.app.date_input(key="as_of").value, date(2026, 5, 12))

        initial_headings = self.article_headings()
        initial_citations = self.citation_targets()
        self.assertEqual(initial_headings.get(STORY_ANCHOR), STORY_TITLE)
        self.assertIn(STORY_ANCHOR, initial_citations)
        self.assertTrue(initial_citations <= initial_headings.keys())
        self.assertIn(STORY_SOURCE, [button.url for button in self.app.get("link_button")])

        self.app.date_input(key="as_of").set_value(date(2026, 5, 11)).run()

        self.assertFalse(self.app.exception)
        earlier_headings = self.article_headings()
        earlier_citations = self.citation_targets()
        self.assertNotIn(STORY_ANCHOR, earlier_headings)
        self.assertNotIn(STORY_ANCHOR, earlier_citations)
        self.assertNotIn(STORY_SOURCE, [button.url for button in self.app.get("link_button")])
        self.assertTrue(earlier_citations)
        self.assertTrue(earlier_citations <= earlier_headings.keys())

    def test_ticker_without_coverage_shows_empty_state(self):
        self.app.selectbox(key="ticker").set_value("BRK-B").run()

        self.assertFalse(self.app.exception)
        self.assertFalse(self.article_headings())
        self.assertFalse(self.citation_targets())
        self.assertFalse(self.app.get("link_button"))
        self.assertIn(
            "No articles in the snapshot for BRK-B through 12 May 2026.",
            [element.value for element in self.app.info],
        )

    def test_saved_parallel_predictions_are_rendered(self):
        examples = [
            {
                "language": "en",
                "text": "Apple reported higher earnings.",
                "model": "Example FinBERT",
                "revision": "example-en-revision",
                "predicted_label": "positive",
            },
            {
                "language": "vi",
                "text": "Apple báo cáo lợi nhuận cao hơn.",
                "model": "Example PhoBERT",
                "revision": "example-vi-revision",
                "predicted_label": "neutral",
            },
        ]
        with tempfile.TemporaryDirectory() as directory:
            example_path = Path(directory) / "parallel.json"
            example_path.write_text(json.dumps(examples, ensure_ascii=False), encoding="utf-8")
            with patch.object(sys.modules["replay_ui"], "EXAMPLE_PATH", example_path):
                self.app.run()

        self.assertFalse(self.app.exception)
        example_section, = self.app.expander
        self.assertEqual(
            [element.value for element in example_section.markdown],
            ["**EN · positive**", "**VI · neutral**"],
        )
        self.assertEqual(
            [element.value for element in example_section.text],
            [example["text"] for example in examples],
        )
        self.assertEqual(
            [element.value for element in example_section.caption],
            [f"{example['model']} · revision {example['revision']}" for example in examples],
        )
