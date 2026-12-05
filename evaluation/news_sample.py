"""Freeze the recent-news evaluation sample and export blank human annotations."""

import argparse
import csv
import hashlib
import json
import random
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from src.ingestion.snapshot import read_snapshot

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evaluation/data/news_2026-12-04"
SOURCE_FIELDS = ("pair_id", "ticker", "title", "summary", "publisher", "publication_day",
                 "article_id", "ticker_count")
FIELDS = (*SOURCE_FIELDS[:4], "relevance", "sentiment", *SOURCE_FIELDS[4:])


def fingerprint(rows):
    records = sorted(tuple(str(row[field]) for field in SOURCE_FIELDS) for row in rows)
    return hashlib.sha256(json.dumps(records, ensure_ascii=False).encode("utf-8")).hexdigest()


def draw(articles, through, seed):
    first = through - timedelta(days=29)
    rng = random.Random(seed)
    groups = {False: defaultdict(list), True: defaultdict(list)}
    for key, article in sorted(articles.items()):
        day = article["pubDate"][:10]
        tickers = sorted(set(article["affected_tickers"]))
        if first.isoformat() <= day <= through.isoformat() and tickers and article["title"].strip():
            groups[len(tickers) > 1][day].append((key, article, tickers))

    rows = []
    for multi, target in [(False, 120), (True, 40)]:
        buckets = groups[multi]
        days = sorted(buckets)
        rng.shuffle(days)
        for day in days:
            rng.shuffle(buckets[day])
        if sum(map(len, buckets.values())) < target:
            raise ValueError(f"Insufficient articles for multi={multi}, target={target}")
        selected = 0
        while selected < target:
            for day in days:
                if not buckets[day]:
                    continue
                key, article, tickers = buckets[day].pop()
                for ticker in rng.sample(tickers, 2 if multi else 1):
                    rows.append(dict(pair_id=f"{key}/{ticker}", ticker=ticker, article_id=key,
                                     title=article["title"], summary=article["summary"],
                                     publisher=article["publisher"], publication_day=day,
                                     ticker_count=len(tickers)))
                selected += 1
                if selected == target:
                    break
    rng.shuffle(rows)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    articles = read_snapshot(ROOT / "data/raw/bert_news_db.json", args.through.isoformat()[:7])
    rows = draw(articles, args.through, args.seed)
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.output / "labels.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    manifest = dict(through=str(args.through), days=30, seed=args.seed, pairs=len(rows),
                    sample_sha256=fingerprint(rows))
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
