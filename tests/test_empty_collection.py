import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from src.ingestion import collect_news as news


class EmptyCollectionTests(unittest.TestCase):
    day = date(2026, 12, 19)
    row = dict(id=42, datetime=int(datetime(2026, 12, 19, 8, tzinfo=timezone.utc).timestamp()),
               headline="Company update", source="News", url="https://example.org/42")

    def test_report_failure_keeps_checkpoint_and_backfill_can_be_repeated(self):
        with tempfile.TemporaryDirectory() as root:
            cursor, raw, report = [Path(root, name) for name in ("cursor", "news.json", "report.json")]
            raw.write_text("{}")
            cursor.write_text("2026-12-21")
            with patch.multiple(news, RAW=raw, CURSOR=cursor, CACHE=Path(root)), \
                 patch.dict(news.os.environ, FINNHUB_API_KEY="fixture", FINNHUB_BACKFILL_FROM="2026-12-19"), \
                 patch("sys.argv", ["collect", "--through", "2026-12-22", "--report", str(report)]), \
                 patch.object(news, "company_news", return_value=[self.row]), \
                 patch.object(news, "datetime", wraps=datetime) as clock:
                clock.now.return_value = datetime(2026, 12, 22, tzinfo=timezone.utc)
                with patch.object(news, "write_json", side_effect=OSError), self.assertRaises(OSError):
                    news.main()
                self.assertEqual(cursor.read_text(), "2026-12-21")
                news.main()
                self.assertEqual(cursor.read_text().strip(), "2026-12-22")
                self.assertEqual(json.loads(report.read_text())["window"]["from"], "2026-12-19")
                self.assertEqual(list(news.read_snapshot(raw)), ["42"])

    def test_empty_window_preserves_checkpoint_and_raw_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            cursor = Path(root, "cursor")
            raw = Path(root, "news.json")
            cursor.write_text("2026-12-20")
            raw.write_text("{}")
            with patch.multiple(news, RAW=raw, CURSOR=cursor, CACHE=Path(root)), \
                 patch.dict(news.os.environ, FINNHUB_API_KEY="fixture", FINNHUB_BACKFILL_FROM=""), \
                 patch("sys.argv", ["collect", "--through", "2026-12-21"]), \
                 patch.object(news, "company_news", return_value=[]) as fetch, \
                 patch.object(news, "EMPTY_RETRY_DELAYS", (0, 0, 0)), \
                 patch.object(news, "write_snapshot") as write, \
                 patch.object(news, "datetime", wraps=datetime) as clock:
                clock.now.return_value = datetime(2026, 12, 21, tzinfo=timezone.utc)
                with self.assertRaisesRegex(RuntimeError, "checkpoint unchanged"):
                    news.main()
                self.assertEqual(fetch.call_count, 4 * len(news.TICKERS) + 9)
                self.assertEqual(fetch.call_args_list[0].args[1], self.day - news.DAY)
                write.assert_not_called()
                self.assertEqual(cursor.read_text(), "2026-12-20")
                self.assertEqual(json.loads(raw.read_text()), {})

    def test_late_tsla_story_on_oldest_overlap_day_bypasses_cache(self):
        with tempfile.TemporaryDirectory() as root:
            cursor, raw, report = [Path(root, name) for name in ("cursor", "news.json", "report.json")]
            cursor.write_text("2026-12-21")
            raw.write_text("{}")
            stale = Path(root, "TSLA_2026-12-19_2026-12-19.json")
            stale.write_text(json.dumps([dict(self.row, id=99)]))

            def feed(symbol, first, last, key, **kwargs):
                return [self.row] if symbol == "TSLA" and first == last == self.day else []

            with patch.multiple(news, RAW=raw, CURSOR=cursor, CACHE=Path(root)), \
                 patch.dict(news.os.environ, FINNHUB_API_KEY="fixture", FINNHUB_BACKFILL_FROM=""), \
                 patch("sys.argv", ["collect", "--report", str(report)]), \
                 patch.object(news, "company_news", side_effect=feed), \
                 patch.object(news, "datetime", wraps=datetime) as clock:
                instant = datetime(2026, 12, 21, 23, 30, tzinfo=timezone.utc)
                clock.now.side_effect = lambda zone: instant.astimezone(zone)
                news.main()
                self.assertEqual(cursor.read_text().strip(), "2026-12-22")
                archive = news.read_snapshot(raw)
                self.assertEqual(list(archive), ["42"])
                self.assertEqual(archive["42"]["affected_tickers"], ["TSLA"])
                self.assertEqual(archive["42"]["first_direct"]["tickers"], ["TSLA"])
                self.assertEqual(json.loads(report.read_text())["direct_capture"], {"version": 1, "articles": 1})
                self.assertEqual(json.loads(report.read_text())["by_ticker"]["TSLA"]["new_articles"], 1)

    def test_recovered_probe_requires_full_sweep_and_duplicate_is_valid(self):
        calls, waits, stats, articles = [], [], {}, {}

        def fetch(symbol, first, last):
            calls.append(symbol)
            return [self.row] if len(calls) > 18 and symbol == "AAPL" else []

        result = news.collect_window(articles, self.day, self.day, fetch, stats, sleep=waits.append)
        self.assertEqual(waits, [60, 180])
        self.assertEqual(stats["empty_retries"], 2)
        self.assertEqual(len(calls), 15 + 3 + 1 + 15)
        self.assertEqual(result[0]["fetched"]["AAPL"], 1)
        news.collect_window(articles, self.day, self.day, fetch, {}, sleep=self.fail)
        self.assertEqual(list(articles), ["42"])

    def test_positive_probe_alone_cannot_advance_checkpoint(self):
        with patch.object(news, "collect_day", return_value={"fetched": {"AAPL": 0}}):
            waits = []
            with self.assertRaises(RuntimeError):
                news.collect_window({}, self.day, self.day, lambda *_: [self.row], {}, sleep=waits.append)
            self.assertEqual(waits, [60, 180, 300])

    def test_cursor_replace_failure_cleans_up_temp_file(self):
        with tempfile.TemporaryDirectory() as root:
            cursor, raw = Path(root, "cursor"), Path(root, "news.json")
            raw.write_text("{}", encoding="utf-8")
            cursor.write_text("2026-12-20", encoding="utf-8")
            real_replace = Path.replace

            def fail_cursor_replace(self, target):
                if Path(target) == cursor:
                    raise OSError("locked")
                return real_replace(self, target)

            with patch.multiple(news, RAW=raw, CURSOR=cursor, CACHE=Path(root)), \
                 patch.dict(news.os.environ, FINNHUB_API_KEY="fixture", FINNHUB_BACKFILL_FROM=""), \
                 patch("sys.argv", ["collect", "--through", "2026-12-21"]), \
                 patch.object(news, "company_news", return_value=[self.row]), \
                 patch.object(news, "datetime", wraps=datetime) as clock, \
                 patch.object(Path, "replace", fail_cursor_replace), \
                 self.assertRaises(OSError):
                clock.now.return_value = datetime(2026, 12, 21, tzinfo=timezone.utc)
                news.main()
            self.assertEqual(cursor.read_text(encoding="utf-8"), "2026-12-20")
            self.assertEqual(sorted(p.name for p in Path(root).iterdir()),
                             ["cursor", "news.2026-12.json", "news.json"])
