"""Select historical articles from the tracked news snapshot."""

import json
from datetime import date, datetime
from pathlib import Path


SNAPSHOT_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "processed" / "news_with_sentiment.json"
)


def get_news(ticker: str, as_of: date, limit: int = 10) -> list[dict]:
    """Return the latest tagged articles through the end of the stored calendar day.

    Snapshot timestamps carry no timezone, so selection preserves the date and
    time as recorded.
    """
    if limit <= 0:
        return []

    ticker = ticker.strip().upper()
    with SNAPSHOT_PATH.open(encoding="utf-8") as snapshot:
        articles = json.load(snapshot)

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
