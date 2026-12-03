"""Collect Finnhub company news and merge it into the research snapshot."""
import argparse
import json
import os
import time
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

if __package__:
    from .capped_news import PROFILES, StoryIndex, recover
    from .snapshot import read_snapshot, write_snapshot, write_json
else:
    from capped_news import PROFILES, StoryIndex, recover
    from snapshot import read_snapshot, write_snapshot, write_json

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data/raw/bert_news_db.json"
CURSOR = ROOT / "data/raw/finnhub_through.txt"
CACHE = ROOT / ".finnhub-cache"
TICKERS = "AAPL MSFT NVDA GOOGL AMZN META TSLA BRK-B LLY V JPM WMT JNJ MA PG".split()
DAY = timedelta(days=1)
LOCAL_TIME = timezone(timedelta(hours=7))


def company_news(symbol, start, end, key):
    url = "https://finnhub.io/api/v1/company-news?" + urlencode(
        {"symbol": symbol, "from": start, "to": end})
    request = Request(url, headers={"X-Finnhub-Token": key})
    for attempt in range(5):
        time.sleep(1.1)
        try:
            with urlopen(request, timeout=45) as response:
                rows = json.load(response)
            if not isinstance(rows, list):
                raise ValueError(f"Unexpected Finnhub response for {symbol} {start}..{end}")
            return rows
        except HTTPError as error:
            if attempt == 4 or (error.code != 429 and error.code < 500):
                raise
            time.sleep(max(2 ** attempt, int(error.headers.get("Retry-After", "60"))))
        except (URLError, TimeoutError):
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)


def article(row):
    if not row.get("id"):
        raise ValueError("Missing Finnhub article ID")
    return str(row["id"]), {
        "title": row["headline"], "summary": row.get("summary") or "",
        "pubDate": datetime.fromtimestamp(row["datetime"], LOCAL_TIME).strftime("%Y-%m-%d %H:%M:%S"),
        "publisher": row["source"], "link": row["url"], "affected_tickers": [],
    }


def merge(articles, symbol, rows, recovered=None):
    for source in rows:
        key, record = article(source)
        if key not in articles and recovered is not None:
            key = recovered.match(record) or key
        tickers = articles.setdefault(key, record)["affected_tickers"]
        if symbol not in tickers:
            tickers.append(symbol)


def collect_day(articles, day, fetch, tickers=TICKERS):
    # Scope the request cache to this day. A peer shared by several companies
    # (or already queried as a primary feed) only costs one Finnhub request.
    @lru_cache(maxsize=None)
    def daily(symbol):
        return fetch(symbol, day, day)

    midnight = datetime.combine(day, datetime.min.time(), timezone.utc).astimezone(LOCAL_TIME)
    start = midnight.strftime("%Y-%m-%d %H:%M:%S")
    end = (midnight + DAY).strftime("%Y-%m-%d %H:%M:%S")
    recovered = StoryIndex()
    for key, row in articles.items():
        if row.get("ticker_evidence") and start <= row["pubDate"] < end:
            recovered.add(key, row)

    capped = []
    for symbol in tickers:
        provider_symbol = "BRK.B" if symbol == "BRK-B" else symbol
        rows = daily(provider_symbol)
        if len(rows) >= 250:
            capped.append(symbol)
        # The API can include midnight of the next day at the upper endpoint.
        merge(articles, symbol, (r for r in rows if datetime.fromtimestamp(
            r["datetime"], timezone.utc).date() == day), recovered)
    if not capped:
        return

    day_ids = {key for key, row in articles.items() if start <= row["pubDate"] < end}
    known_urls = {row["link"] for row in articles.values() if row["link"]}
    for symbol in capped:
        sources = PROFILES[symbol][1].split()
        peers = ((peer, *article(row)) for peer in sources for row in daily(peer)
                 if datetime.fromtimestamp(row["datetime"], timezone.utc).date() == day)
        recover(articles, symbol, day, day_ids, known_urls, peers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", type=date.fromisoformat, default=datetime.now(LOCAL_TIME).date())
    args = parser.parse_args()
    key = os.environ.get("FINNHUB_API_KEY")
    if not key and (Path(__file__).parent / ".env").exists():
        from dotenv import dotenv_values
        key = dotenv_values(Path(__file__).parent / ".env").get("FINNHUB_API_KEY")
    if not key:
        parser.error("Set FINNHUB_API_KEY in the environment")
    previous = date.fromisoformat(CURSOR.read_text().strip())
    start = previous - DAY  # Revisit late arrivals and the previous partial day.
    if args.through > datetime.now(LOCAL_TIME).date():
        parser.error("--through cannot be in the future")
    if args.through < previous:
        parser.error("--through precedes the last successful collection")
    CACHE.mkdir(exist_ok=True)
    today = datetime.now(timezone.utc).date()

    def fetch(symbol, first, last):
        path = CACHE / f"{symbol}_{first}_{last}.json"
        cacheable = last < today - 2 * DAY
        if cacheable and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        rows = company_news(symbol, first, last, key)
        if cacheable:
            write_json(path, rows)
        return rows

    articles = read_snapshot(RAW)
    day = start
    while day <= args.through:
        collect_day(articles, day, fetch)
        day += DAY
    print(f"Collected through {args.through}; {len(articles)} total IDs", flush=True)
    write_snapshot(RAW, articles)
    CURSOR.write_text(args.through.isoformat() + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
