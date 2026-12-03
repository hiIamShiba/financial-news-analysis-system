"""Collect Finnhub company news and merge it into the research snapshot."""
import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

if __package__:
    from .snapshot import read_snapshot, write_snapshot, write_json
else:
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
            if start == end and len(rows) >= 250:
                print(f"Possible Finnhub daily limit: {symbol} {start} returned {len(rows)} rows",
                      file=sys.stderr, flush=True)
            return rows
        except HTTPError as error:
            if attempt == 4 or (error.code != 429 and error.code < 500):
                raise
            time.sleep(max(2 ** attempt, int(error.headers.get("Retry-After", "60"))))
        except (URLError, TimeoutError):
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)


def collect_range(symbol, start, end, fetch):
    # Finnhub returns the newest slice. Query the oldest returned UTC day
    # again on its own because the slice may have ended midway through it.
    while start <= end:
        rows = fetch(symbol, start, end)
        if not rows:
            break
        yield from rows
        if start == end:
            break
        boundary = min(datetime.fromtimestamp(row["datetime"], timezone.utc).date() for row in rows)
        if not start <= boundary <= end:
            raise ValueError(f"Finnhub returned out-of-range dates for {symbol} {start}..{end}")
        yield from fetch(symbol, boundary, boundary)
        end = boundary - DAY


def merge(articles, symbol, rows):
    for row in rows:
        if not row.get("id"):
            raise ValueError(f"Missing Finnhub ID for {symbol}")
        key = str(row["id"])
        if key not in articles:
            articles[key] = {
                "title": row["headline"], "summary": row.get("summary") or "",
                "pubDate": datetime.fromtimestamp(row["datetime"], LOCAL_TIME).strftime("%Y-%m-%d %H:%M:%S"),
                "publisher": row["source"], "link": row["url"], "affected_tickers": [],
            }
        if symbol not in articles[key]["affected_tickers"]:
            articles[key]["affected_tickers"].append(symbol)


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
    for symbol in TICKERS:
        before = len(articles)
        provider_symbol = "BRK.B" if symbol == "BRK-B" else symbol
        merge(articles, symbol, collect_range(provider_symbol, start, args.through, fetch))
        print(f"{symbol}: {len(articles)-before} new IDs ({len(articles)} total)", flush=True)
    write_snapshot(RAW, articles)
    CURSOR.write_text(args.through.isoformat() + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
