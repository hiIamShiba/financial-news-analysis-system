"""Coordinate two blinded snippet packets and a later, isolated article review."""

import argparse
import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path

from evaluation import relevance_compare as bench
from evaluation.prospective_sample import current, protocol
from evaluation.relevance_policies import decide as baselines
from evaluation.relevance_refine import VERSIONS
from evaluation.relevance_v2 import FALLBACK, VERSION, decide
from src.ingestion.snapshot import write_json

SNIPPET = ("pair_id", "ticker", "title", "summary")
ARTICLE = (*SNIPPET, "publisher", "link", "publication_vn")
REVIEW = ("reviewer", "reviewed_on", "review_notes")


def packet(path, pairs, article=False):
    fields = ARTICLE if article else SNIPPET
    questions = (("article_relevance", "evidence_source", "evidence_url", "evidence_available_on")
                 if article else ("snippet_relevance", "snippet_sentiment"))
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=(*fields, *questions, *REVIEW))
        writer.writeheader()
        for row in pairs.values():
            writer.writerow({k: row[k] for k in fields})


def prepare(root, pairs, manifest):
    root.mkdir(parents=True, exist_ok=False)
    write_json(root / "manifest.json", manifest, indent=2)
    for name in ("a", "b"):
        packet(root / f"snippet_{name}.csv", pairs)


def validate(root, name, pairs, article=False):
    sheet = bench.read_sheet(root, name)
    if sheet.keys() != pairs.keys():
        raise ValueError(f"Missing or extra pairs in {name}")
    for key, row in sheet.items():
        if any(row[k] != pairs[key][k] for k in (ARTICLE if article else SNIPPET)):
            raise ValueError(f"Changed source fields in {name} for {key}")
        if not all((row[k] or "").strip() for k in REVIEW):
            raise ValueError(f"Missing reviewer, notes or date in {name} for {key}")
        date.fromisoformat(row["reviewed_on"])
        if article:
            label, source = row["article_relevance"], row["evidence_source"]
            if label not in (*bench.CLASSES, "unknown") or source not in (
                "original", "syndication", "partial", "related_only", "unavailable"
            ):
                raise ValueError(f"Invalid article review for {key}")
            if label != "unknown" and (source in ("related_only", "unavailable")
                                       or not (row["evidence_url"] or "").startswith(("https://", "http://"))):
                raise ValueError(f"Missing article evidence for {key}")
            if row["evidence_available_on"]:
                date.fromisoformat(row["evidence_available_on"])
        else:
            label, sentiment = row["snippet_relevance"], row["snippet_sentiment"]
            allowed = ("positive", "neutral", "negative", "unclear") if label == "relevant" else ("",)
            if label not in (*bench.CLASSES, "insufficient") or sentiment not in allowed:
                raise ValueError(f"Invalid snippet review for {key}")
    return sheet


def judgments(root, pairs):
    a, b = (validate(root, f"snippet_{name}.csv", pairs) for name in ("a", "b"))
    conflicts = {}
    for key in pairs:
        if a[key]["reviewer"].strip().casefold() == b[key]["reviewer"].strip().casefold():
            raise ValueError(f"Two independent reviewers required for {key}")
        if any(a[key][k] != b[key][k] for k in ("snippet_relevance", "snippet_sentiment")):
            conflicts[key] = pairs[key]
    resolved = {}
    if conflicts:
        path = root / "adjudicate.csv"
        if not path.exists():
            packet(path, conflicts)
            raise ValueError(f"Resolve {len(conflicts)} disagreements in {path}, then repeat")
        resolved = validate(root, path.name, conflicts)
    return {**a, **resolved}, {"a": bench.digest(a), "b": bench.digest(b),
                              "adjudication": bench.digest(resolved), "conflicts": len(conflicts)}


def start_articles(root, pairs):
    _, hashes = judgments(root, pairs)
    path = root / "snippet_lock.json"
    if path.exists() and json.loads(path.read_text(encoding="utf-8")) != hashes:
        raise ValueError("The locked snippet reviews changed")
    write_json(path, hashes, indent=2)
    packet(root / "articles.csv", pairs, article=True)


def records(pairs, snippets, articles):
    rows = []
    for key, row in pairs.items():
        args = row["ticker"], row["title"], row["summary"]
        predictions = {**baselines(*args), VERSION: decide(*args)}
        rows.append(dict(pair_id=key, article_id=row["article_id"], ticker=row["ticker"],
                         group="single" if len(row["tickers"]) == 1 else "multi", origin="direct",
                         title=row["title"], text_sha256=bench.digest(list(args[1:])),
                         publisher=row["publisher"], review="representative",
                         snippet=snippets[key]["snippet_relevance"], article=articles[key]["article_relevance"],
                         evidence_source=articles[key]["evidence_source"], decisions=predictions))
    return rows


def assess(rows, plan):
    blockers, results = [], {}
    for group in ("overall", "single", "multi"):
        members = [r for r in rows if group == "overall" or r["group"] == group]
        support = Counter(r["article"] for r in members)
        coverage = bench.ratio(sum(support[k] for k in bench.CLASSES), len(members))
        overall = group == "overall"
        minimum = plan["minimum_per_class" if overall else "minimum_per_class_per_group"]
        fraction = plan["minimum_decisive_fraction" if overall else "minimum_group_decisive_fraction"]
        if any(support[k] < minimum for k in bench.CLASSES):
            blockers.append(group + ":insufficient_support")
        if coverage is None or coverage < fraction:
            blockers.append(group + ":insufficient_evidence")
        results[group] = {"support": dict(support), "coverage": coverage}
    metrics = bench.score(rows, VERSION, "article", "final")
    if any(r["decisions"][VERSION]["final"] not in ("keep", "exclude") for r in rows):
        blockers.append("unresolved_actions")
    failed = [name for name, limit in (("recall", "retention_min"), ("removal", "removal_min"))
              if metrics[name] is not None and metrics[name] < plan[limit]]
    state = "inconclusive" if blockers else "failed" if failed else "pending_owner_and_bias_review"
    return dict(state=state, support=results, blockers=blockers, below_threshold=failed)


def score(root, pairs, manifest):
    locked = root / "snippet_lock.json"
    if not locked.is_file():
        raise ValueError("Lock both snippet reviews before article review")
    snippets, hashes = judgments(root, pairs)
    if json.loads(locked.read_text(encoding="utf-8")) != hashes:
        raise ValueError("The locked snippet reviews changed")
    articles = validate(root, "articles.csv", pairs, article=True)
    rows = records(pairs, snippets, articles)
    result_dir = root / "results"
    if result_dir.exists():
        raise ValueError("Results already frozen. Do not overwrite or tune against this sample.")
    gate = assess(rows, protocol())
    report = dict(bench.comparisons(rows, VERSIONS), scope="prospective", sample=manifest,
                  snippet_reviews=hashes, article_reviews_sha256=bench.digest(articles),
                  candidate=VERSION, fallback=FALLBACK, gate=gate, rollout="withheld")
    report["article_intervals"] = {
        name: bench.intervals([r for r in rows if name == "overall" or r["group"] == name], VERSIONS, "article")
        for name in ("overall", "single", "multi")
    }
    report["missing_by_publisher_and_action"] = {}
    for row in rows:
        action = row["decisions"][VERSION]["action"]
        tally = report["missing_by_publisher_and_action"].setdefault(
            row["publisher"], {}).setdefault(action, {"unknown": 0, "pairs": 0})
        tally["pairs"] += 1
        tally["unknown"] += int(row["article"] == "unknown")
    summary = ["# Prospective relevance evaluation", "", f"**{gate['state']}** · Rollout withheld.", "",
               "Review evidence bias and individual errors before any release decision.", "",
               "| Group | Policy | Relevant kept | Recall (95% interval) | Irrelevant removed | Removal (95% interval) | Unknown |",
               "| --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    for name in ("overall", "group/single", "group/multi"):
        if name not in report["groups"]:
            continue
        for version, scores in report["groups"][name]["policies"].items():
            counts = scores["final_articles"]["counts"]
            pos, neg = counts["relevant"], counts["irrelevant"]
            intervals = report["article_intervals"][name.split("/")[-1]][version]
            rates = {}
            for metric, bounds in intervals.items():
                rate = bench.percent(scores["final_articles"][metric])
                interval = " to ".join(map(bench.percent, bounds)) if bounds else "n/a"
                rates[metric] = f"{rate} ({interval})"
            summary.append(f"| {name} | {version} | {pos['keep']}/{sum(pos.values())} | "
                           f"{rates['recall']} | {neg['exclude']}/{sum(neg.values())} | "
                           f"{rates['removal']} | {sum(counts['unknown'].values())} |")
    summary.extend(["", "Checks requiring attention", "",
                    *[f"- {item}" for item in gate["blockers"] + gate["below_threshold"]],
                    "- Review publisher and action coverage, article intervals and error IDs in report.json.",
                    "- Inspect the source text and reasons in decisions.csv."])
    bench.write_reports(result_dir, rows, report, "\n".join(summary) + "\n")
    return gate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("status", "prepare", "articles", "score"))
    parser.add_argument("--directory", type=Path, default=bench.ROOT / "build/relevance-prospective")
    args = parser.parse_args()
    root = args.directory
    try:
        if args.stage == "status":
            print(json.dumps(current(status_only=True), indent=2))
            return
        pairs, manifest = current()
        if args.stage == "prepare":
            prepare(root, pairs, manifest)
        elif json.loads((root / "manifest.json").read_text(encoding="utf-8")) != manifest:
            raise ValueError("Population or sample changed since preparation")
        elif args.stage == "articles":
            start_articles(root, pairs)
        else:
            print(json.dumps(score(root, pairs, manifest), indent=2))
        print(root)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
