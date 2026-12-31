"""Read-only audit of the December 4 development artifacts, never a release score."""

import argparse
import csv
import json
import subprocess
from collections import Counter
from datetime import date

from evaluation.news_sample import DATA, ROOT, draw, fingerprint
from src.app.company_brief import METHOD_VERSION, _company_matches


def read_pairs(name):
    with (DATA / name).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    pairs = {row["pair_id"]: row for row in rows}
    if len(pairs) != len(rows):
        raise ValueError(f"Duplicate pair in {name}")
    return pairs


def check_reviews(source):
    snippets = read_pairs("snippet_review.csv")
    articles = read_pairs("article_review.csv")
    if not (source.keys() == snippets.keys() == articles.keys()):
        raise ValueError("Review sheets must contain every frozen pair exactly once")
    for key, row in source.items():
        snippet, article = snippets[key], articles[key]
        if article["ticker"] != row["ticker"] or any(
            snippet[field] != row[field] for field in ("ticker", "title", "summary")
        ):
            raise ValueError(f"Review source mismatch for {key}")
        label = snippet["snippet_relevance"]
        if label not in ("", "relevant", "irrelevant", "insufficient"):
            raise ValueError(f"Invalid snippet relevance for {key}")
        sentiment = snippet["snippet_sentiment"]
        if sentiment and (label != "relevant" or sentiment not in ("positive", "neutral", "negative", "unclear")):
            raise ValueError(f"Invalid snippet sentiment for {key}")
        if article["article_relevance"] not in ("", "relevant", "irrelevant", "unknown"):
            raise ValueError(f"Invalid article relevance for {key}")
    for rows, field in ((snippets, "snippet_relevance"), (articles, "article_relevance")):
        print(field, dict(Counter(row[field] or "unreviewed" for row in rows.values())))


def original_articles(manifest):
    # The frozen 30-day window falls entirely in these two publication shards.
    articles = {}
    for month in ("2026-11", "2026-12"):
        blob = f"{manifest['source_revision']}:data/raw/bert_news_db.{month}.json"
        shard = json.loads(subprocess.check_output(["git", "show", blob], cwd=ROOT))
        if articles.keys() & shard.keys():
            raise ValueError("Duplicate source article across months")
        articles.update(shard)
    return articles


def verify_source(manifest, pairs):
    articles = original_articles(manifest)
    rows = draw(articles, date.fromisoformat(manifest["through"]), manifest["seed"])
    if fingerprint(rows) != manifest["sample_sha256"]:
        raise ValueError("Original draw differs from frozen source fields")
    recovered = {key: articles[row["article_id"]]["ticker_evidence"][row["ticker"]]
                 for key, row in pairs.items()
                 if row["ticker"] in articles[row["article_id"]].get("ticker_evidence", {})}
    pins = json.loads((DATA / "benchmark.json").read_text(encoding="utf-8"))
    if recovered != pins["recovery_evidence"]:
        raise ValueError("Archived recovery evidence differs from benchmark provenance")
    print("Original draw verified. Recovery evidence on", sorted(recovered))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", action="store_true", help="Replay the draw from local Git history")
    args = parser.parse_args()
    manifest = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
    official = read_pairs("labels.csv")
    draft = read_pairs("labels_ai_draft.csv")
    for pairs in (official, draft):
        if len(pairs) != manifest["pairs"] or fingerprint(pairs.values()) != manifest["sample_sha256"]:
            raise ValueError("Source fields differ from frozen sample")
    check_reviews(official)
    if args.source:
        verify_source(manifest, draft)

    proposed = read_pairs("labels_to_decide.csv")
    full = read_pairs("labels_to_decide_full_article.csv")
    extended = read_pairs("labels_to_decide_full_article_codex.csv")
    if not (proposed.keys() == full.keys() == extended.keys() <= draft.keys()):
        raise ValueError("Review pair sets disagree")
    changes = Counter()
    for key, row in proposed.items():
        for review in (row, full[key], extended[key]):
            if any(review[field] != draft[key][field] for field in ("title", "summary", "ticker")):
                raise ValueError(f"Review source mismatch for {key}")
        if not full[key].items() <= extended[key].items():
            raise ValueError(f"Extended review no longer contains the earlier review for {key}")
        if row["final_relevance"] != draft[key]["relevance"]:
            changes["relevance"] += 1
        elif row["final_sentiment"] != draft[key]["sentiment"]:
            changes["sentiment_only"] += 1
        else:
            changes["unchanged"] += 1
    print("Proposals versus draft:", dict(changes))

    print(METHOD_VERSION, "against AI draft only, including recovery tags")
    counts = {"single": Counter(), "multi": Counter()}
    for key, row in draft.items():
        kept = any(_company_matches(row["ticker"], row[field].strip()) for field in ("title", "summary"))
        group = "single" if row["ticker_count"] == "1" else "multi"
        counts[group][row["relevance"], kept] += 1
        if kept != (row["relevance"] == "relevant"):
            print(key, "kept" if kept else "hidden", "draft", row["relevance"])
    for group, results in counts.items():
        print(group, dict(results))


if __name__ == "__main__":
    main()
