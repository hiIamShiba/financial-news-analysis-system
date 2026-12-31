"""Collect Finnhub company news and merge it into the research snapshot."""
import argparse
import hashlib
import http.client
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.app.securities import TICKERS_LIST as TICKERS, finnhub_symbol
from src.ingestion.capped_news import PROFILES, StoryIndex, recover
from src.ingestion.run_report import VN as LOCAL_TIME, build_collection_report, execution_identity, snapshot_baseline
from src.ingestion.snapshot import RAW, ROOT, atomic_text_writer, read_snapshot, write_json, write_snapshot

CURSOR = ROOT / "data/raw/finnhub_through.txt"
CACHE = ROOT / ".finnhub-cache"
DAY = timedelta(days=1)
OVERLAP = 2 * DAY
EMPTY_RETRY_DELAYS = (60, 180, 300)
PROBES = ("AAPL", "MSFT", "NVDA")


def _retry_after_seconds(headers, attempt, *, status_code=None):
    raw = headers.get("Retry-After") if headers else None
    if raw is not None:
        text = str(raw).strip()
        if text:
            try:
                value = float(text)
                if value > 0:
                    return min(120, max(2 ** attempt, value))
            except ValueError:
                try:
                    target = parsedate_to_datetime(text)
                    if target.tzinfo is None:
                        target = target.replace(tzinfo=timezone.utc)
                    delta = (target - datetime.now(timezone.utc)).total_seconds()
                    if delta > 0:
                        return min(120, max(2 ** attempt, delta))
                except (TypeError, ValueError, OverflowError):
                    pass
    if status_code == 429:
        return min(120, max(2 ** attempt, 60))
    return min(120, 2 ** attempt)


def company_news(symbol, start, end, key, api_stats=None):
    url = "https://finnhub.io/api/v1/company-news?" + urlencode(
        {"symbol": symbol, "from": start, "to": end})
    request = Request(url, headers={"X-Finnhub-Token": key})
    for attempt in range(5):
        time.sleep(1.1)
        if api_stats is not None:
            field = "retries" if attempt else "requests"
            api_stats[field] = api_stats.get(field, 0) + 1
            api_stats["http_attempts"] = api_stats.get("http_attempts", 0) + 1
        try:
            with urlopen(request, timeout=45) as response:
                rows = json.load(response)
            if not isinstance(rows, list):
                raise ValueError(f"Unexpected Finnhub response for {symbol} {start}..{end}")
            return rows
        except HTTPError as error:
            if attempt == 4 or (error.code != 429 and error.code < 500):
                raise
            time.sleep(_retry_after_seconds(error.headers, attempt, status_code=error.code))
        except (URLError, TimeoutError, json.JSONDecodeError, http.client.HTTPException, ConnectionError, OSError):
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)


def article(row, *, observed_at=None):
    if not row.get("id"):
        raise ValueError("Missing Finnhub article ID")
    record = {
        "title": row["headline"], "summary": row.get("summary") or "",
        "pubDate": datetime.fromtimestamp(row["datetime"], LOCAL_TIME).strftime("%Y-%m-%d %H:%M:%S"),
        "publisher": row["source"], "link": row["url"], "affected_tickers": [],
    }
    if observed_at:
        record["first_observed_at"] = observed_at
    return str(row["id"]), record


def merge(articles, symbol, rows, recovered=None, *, observed_at=None, inserted=None):
    for source in rows:
        key, record = article(source, observed_at=observed_at)
        if key not in articles and recovered is not None:
            key = recovered.match(record) or key
        target = articles.setdefault(key, record)
        if inserted is not None and target is record:
            inserted.add(key)
        tickers = target["affected_tickers"]
        if symbol not in tickers:
            tickers.append(symbol)


def collect_day(articles, day, fetch, tickers=TICKERS, api_stats=None, *, observed_at=None):
    # Scope the request cache to this day. A peer shared by several companies
    # (or already queried as a primary feed) only costs one Finnhub request.
    day_cache = {}
    stamp = observed_at or datetime.now(LOCAL_TIME).isoformat()

    def daily(symbol):
        if symbol in day_cache:
            if api_stats is not None:
                api_stats["memory_cache_hits"] = api_stats.get("memory_cache_hits", 0) + 1
        else:
            day_cache[symbol] = fetch(symbol, day, day)
        return day_cache[symbol]

    midnight = datetime.combine(day, datetime.min.time(), timezone.utc).astimezone(LOCAL_TIME)
    start = midnight.strftime("%Y-%m-%d %H:%M:%S")
    end = (midnight + DAY).strftime("%Y-%m-%d %H:%M:%S")
    recovered = StoryIndex()
    for key, row in articles.items():
        if row.get("ticker_evidence") and start <= row["pubDate"] < end:
            recovered.add(key, row)

    queried_symbols = set()
    inserted = set()
    fetched = {}
    capped = []
    for symbol in tickers:
        provider_symbol = finnhub_symbol(symbol)
        queried_symbols.add(provider_symbol)
        rows = daily(provider_symbol)
        fetched[symbol] = len(rows)
        if len(rows) >= 250:
            capped.append(symbol)
        # The API can include midnight of the next day at the upper endpoint.
        merge(articles, symbol, (r for r in rows if datetime.fromtimestamp(
            r["datetime"], timezone.utc).date() == day), recovered, observed_at=stamp, inserted=inserted)

    # Only IDs first seen in this primary sweep qualify. Freeze before recover()
    # mutates affected_tickers. Later retries and direct links cannot backfill it.
    for key in inserted:
        row = articles[key]
        text = json.dumps([row["title"], row["summary"]], ensure_ascii=False)
        row["first_direct"] = {
            "tickers": sorted(row["affected_tickers"]),
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }

    recovered_stats = {}
    if capped:
        def peer_daily(peer):
            if peer not in queried_symbols:
                queried_symbols.add(peer)
                if api_stats is not None:
                    api_stats["peer_requests"] = api_stats.get("peer_requests", 0) + 1
            return daily(peer)

        day_ids = {key for key, row in articles.items() if start <= row["pubDate"] < end}
        known_urls = {row["link"] for row in articles.values() if row["link"]}
        for symbol in capped:
            sources = map(finnhub_symbol, PROFILES[symbol][1].split())
            peers = ((peer, *article(row, observed_at=stamp)) for peer in sources for row in peer_daily(peer)
                     if datetime.fromtimestamp(row["datetime"], timezone.utc).date() == day)
            added, linked = recover(articles, symbol, day, day_ids, known_urls, peers)
            recovered_stats[symbol] = {"new": added, "linked": linked}

    return {
        "day": day.isoformat(),
        "fetched": fetched,
        "capped": capped,
        "recovered": recovered_stats,
    }


def collect_window(articles, start, end, fetch, api_stats, *, sleep=time.sleep, observed_at=None):
    """Confirm an empty response across all feeds before allowing any writes."""
    days = [start + i * DAY for i in range((end - start).days + 1)]
    stamp = observed_at or datetime.now(LOCAL_TIME).isoformat()

    def sweep():
        return [collect_day(articles, day, fetch, api_stats=api_stats, observed_at=stamp) for day in days]

    def populated(stats):
        return any(any(row["fetched"].values()) for row in stats)

    stats = sweep()
    if populated(stats):
        return stats
    # The end date can be tomorrow in UTC. Include the overlap so a quiet
    # Sunday alone cannot prevent recovery. The full sweep is still per day.
    for attempt, delay in enumerate(EMPTY_RETRY_DELAYS, 1):
        print(f"All feeds empty. Probe {attempt} in {delay}s; checkpoint held.", flush=True)
        sleep(delay)
        api_stats["empty_retries"] = attempt
        probe_end = min(end, datetime.now(timezone.utc).date())
        if any(fetch(finnhub_symbol(symbol), start, probe_end) for symbol in PROBES):
            stats = sweep()
            if populated(stats):
                return stats
    raise RuntimeError("All Finnhub feeds empty after retries; archive and checkpoint unchanged")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", type=date.fromisoformat, default=datetime.now(LOCAL_TIME).date())
    parser.add_argument("--report", type=Path, default=None, help="Write structured JSON collection report")
    args = parser.parse_args()
    key = os.environ.get("FINNHUB_API_KEY")
    if not key and (Path(__file__).parent / ".env").exists():
        from dotenv import dotenv_values
        key = dotenv_values(Path(__file__).parent / ".env").get("FINNHUB_API_KEY")
    if not key:
        parser.error("Set FINNHUB_API_KEY in the environment")
    previous = date.fromisoformat(CURSOR.read_text().strip())
    # At 18:30 ET the Vietnam cursor is already a day ahead of UTC.
    # Recheck the preceding full UTC day as well as the partial day.
    start = previous - OVERLAP
    backfill = (os.environ.get("FINNHUB_BACKFILL_FROM") or "").strip()
    if backfill:
        try:
            requested = date.fromisoformat(backfill)
        except ValueError:
            parser.error(f"Invalid FINNHUB_BACKFILL_FROM date: {backfill!r}")
        if not previous - 7 * DAY <= requested < previous:
            parser.error("Backfill must start one to seven days before the cursor")
        start = min(start, requested)
    if args.through > datetime.now(LOCAL_TIME).date():
        parser.error("--through cannot be in the future")
    if args.through < previous:
        parser.error("--through precedes the last successful collection")
    CACHE.mkdir(exist_ok=True)
    today = datetime.now(timezone.utc).date()
    started_at = datetime.now(LOCAL_TIME).isoformat()
    t0 = time.monotonic()
    cpu_start = time.process_time()
    api_stats = dict.fromkeys(
        ("requests", "http_attempts", "cache_hits", "memory_cache_hits", "peer_requests", "retries", "empty_retries"),
        0,
    )

    def fetch(symbol, first, last):
        path = CACHE / f"{symbol}_{first}_{last}.json"
        # Keep the whole daily sweep fresh even when both dates are in UTC.
        cacheable = not backfill and not api_stats.get("empty_retries") and last < today - DAY - OVERLAP
        if cacheable and path.exists():
            cached = json.loads(path.read_text(encoding="utf-8"))
            if cached:
                api_stats["cache_hits"] += 1
                return cached
        rows = company_news(symbol, first, last, key, api_stats=api_stats)
        if cacheable and rows:
            write_json(path, rows)
        return rows

    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
    report_written = False
    try:
        articles = read_snapshot(RAW)
        if args.report:
            before_ids, before_links = snapshot_baseline(articles)
        day_stats = collect_window(articles, start, args.through, fetch, api_stats, observed_at=started_at)
        print(f"Collected through {args.through}; {len(articles)} total IDs", flush=True)
        write_snapshot(RAW, articles)
        if args.report:
            report = build_collection_report(
                before_ids,
                before_links,
                articles,
                tickers=TICKERS,
                window_from=start.isoformat(),
                window_to=args.through.isoformat(),
                day_stats=day_stats,
                api_stats=api_stats,
                started_at=started_at,
                duration_s=time.monotonic() - t0,
                run_id=os.environ.get("GITHUB_RUN_ID"),
                event=os.environ.get("GITHUB_EVENT_NAME"),
                identity=execution_identity(os.environ),
                collection_finished_at=datetime.now(LOCAL_TIME).isoformat(),
            )
            report["durations_s"]["collect_cpu"] = time.process_time() - cpu_start
            report["direct_capture"] = {
                "version": 1,
                "articles": sum("first_direct" in articles[k] for k in articles.keys() - before_ids),
            }
            write_json(args.report, report)
            report_written = True
        # The cursor is the last write. A failed report or interrupted write
        # must leave the previous date available for the next catch-up.
        with atomic_text_writer(CURSOR) as handle:
            handle.write(args.through.isoformat() + "\n")
    except Exception:
        if args.report and not report_written:
            try:
                write_json(args.report, {
                    "api": api_stats,
                    "durations_s": {"collect": time.monotonic() - t0, "collect_cpu": time.process_time() - cpu_start},
                })
            except OSError:
                pass  # Preserve the original failure if the evidence path is unavailable.
        raise


if __name__ == "__main__":
    main()
