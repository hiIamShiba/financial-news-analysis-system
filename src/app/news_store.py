"""Select historical articles from the tracked news snapshot."""

import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


if __package__:
    from ..ingestion.snapshot import read_snapshot
else:
    # Streamlit and the CLI load app modules directly from src/app.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ingestion"))
    from snapshot import read_snapshot


SNAPSHOT_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "processed" / "news_with_sentiment.json"
)
COLLECTION_RUNS_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "raw" / "collection_runs.jsonl"
)


def _load_timezone(iana_name: str, fallback_hours: int):
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(iana_name)
    except Exception:
        return timezone(timedelta(hours=fallback_hours))


VN_TZ = _load_timezone("Asia/Ho_Chi_Minh", 7)
NY_TZ = _load_timezone("America/New_York", -5)


def parse_snapshot_timestamp(value: str | datetime, default_tz=VN_TZ) -> datetime:
    """Parse an ISO/space-separated timestamp, attaching default_tz when naive."""
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=default_tz)
    return dt


def load_articles(
    snapshot_path: Path | str | None = None,
    *,
    through_month: str | None = None,
) -> dict[str, dict]:
    """Read the tracked snapshot (and monthly shards) without altering get_news."""
    target = Path(snapshot_path) if snapshot_path is not None else SNAPSHOT_PATH
    return read_snapshot(target, through_month=through_month)


def read_collection_runs(path: Path | str | None = None) -> list[dict]:
    """Load recorded ingestion telemetry lines from collection_runs.jsonl."""
    target = Path(path) if path is not None else COLLECTION_RUNS_PATH
    if not target.is_file():
        return []
    runs = []
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        runs.append(json.loads(line))
    return runs


def get_news(ticker: str, as_of: date, limit: int = 10) -> list[dict]:
    """Return the latest tagged articles through the end of the stored calendar day.

    Snapshot timestamps carry no timezone, so selection preserves the date and
    time as recorded.
    """
    if limit <= 0:
        return []

    ticker = ticker.strip().upper()
    articles = read_snapshot(SNAPSHOT_PATH, through_month=as_of.strftime("%Y-%m"))

    matches = []
    for news_id, article in articles.items():
        if ticker in article["affected_tickers"] and article["pubDate"]:
            published = datetime.fromisoformat(article["pubDate"])
            if published.date() <= as_of:
                matches.append((published, news_id, article))

    # Stable sorts keep string IDs ascending when publication times match.
    matches.sort(key=lambda match: match[1])
    matches.sort(key=lambda match: match[0], reverse=True)
    return [{"news_id": news_id, **article} for _, news_id, article in matches[:limit]]
