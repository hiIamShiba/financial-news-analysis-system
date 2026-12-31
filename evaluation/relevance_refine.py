"""Phase 5.3 offline replay. No secondary evidence is consumed by decision rules."""

import argparse
import json
from collections import Counter
from datetime import date, timedelta
from math import ceil
from pathlib import Path
from statistics import median

from evaluation import relevance_compare as bench
from evaluation.audit_news_sample import original_articles
from evaluation.news_sample import DATA, ROOT
from evaluation.relevance_policies import METHOD_VERSION, POLICIES, catalog
from evaluation.relevance_v2 import FALLBACK, VERSION, decide

LOCK = DATA / "phase_5_3.json"
LOCK_SHA256 = "8c67ed4683e988260cc9b391dd0f2b82f292e9cd683ac42d9cf893cb0c07cdca"
VERSIONS = (*POLICIES, VERSION)


def policy_digest():
    # Include shared matchers, aliases and guide, independent of checkout line endings.
    files = ("evaluation/relevance_v2.py", "evaluation/relevance_policies.py",
             "src/ingestion/capped_news.py", "src/app/company_brief.py")
    inputs = {name: (ROOT / name).read_text(encoding="utf-8") for name in files}
    guide = (DATA / "README.md").read_text(encoding="utf-8")
    inputs["rules"] = guide[guide.index("## Pass 1"):guide.index("## Compare the two")]
    inputs["catalog"] = catalog()
    return bench.digest(inputs)


def daily_volume(articles, manifest):
    """Count publication dates rather than claiming to reproduce collector timing."""
    end = date.fromisoformat(manifest["through"])
    days = {(end - timedelta(days=i)).isoformat(): dict(pairs=0, articles=0, deferred=0, lookups=0)
            for i in reversed(range(manifest["days"]))}
    for row in articles.values():
        day = days.get(row["pubDate"][:10])
        tags = set(row["affected_tickers"])
        if day is None or not tags or not row["title"].strip():
            continue
        count = sum(decide(tag, row["title"], row["summary"])["action"] == "defer" for tag in tags)
        day["pairs"] += len(tags)
        day["articles"] += 1
        day["deferred"] += count
        day["lookups"] += int(count > 0)
    return days


def workload(days, seconds, cost):
    totals = {key: sum(d[key] for d in days.values()) for key in ("pairs", "articles", "deferred", "lookups")}
    lookups = sorted(d["lookups"] for d in days.values())
    return {
        **totals, "deferral_rate": bench.ratio(totals["deferred"], totals["pairs"]),
        "median_daily_lookups": median(lookups), "p95_daily_lookups": lookups[ceil(.95 * len(lookups)) - 1],
        "seconds_per_pair": seconds, "hours": totals["deferred"] * seconds / 3600,
        "cost_per_lookup_usd": cost, "lookup_cost_usd": totals["lookups"] * cost,
    }


def add_v2(rows, source):
    for row in rows:
        text = source[row["pair_id"]]
        row["decisions"][VERSION] = decide(text["ticker"], text["title"], text["summary"])


def sensitivity(rows):
    """Apply alternative fallbacks only to deferred pairs. Never take a reviewer answer."""
    results = {}
    for fallback in ("keep", "exclude", METHOD_VERSION):
        simulated = []
        for row in rows:
            prediction = row["decisions"][VERSION].copy()
            if prediction["action"] == "defer":
                prediction["final"] = (row["decisions"][METHOD_VERSION]["final"]
                                       if fallback == METHOD_VERSION else fallback)
            simulated.append({**row, "decisions": {VERSION: prediction}})
        results[fallback] = {target: bench.score(simulated, VERSION, target, "final")
                             for target in ("snippet", "article")}
    return results


def benchmark(seconds=60, cost=0.01, verify_volume=False):
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    rows, metadata = bench.load_inputs()
    add_v2(rows, bench.read_sheet(DATA, "labels.csv"))
    if (bench.digest(lock) != LOCK_SHA256 or lock["policy_sha256"] != policy_digest() or lock["version"] != VERSION
            or lock["fallback"] != FALLBACK or lock["sample"] != metadata["sample"]
            or lock["pins_sha256"] != bench.digest(metadata["pins"])):
        raise ValueError("Phase 5.3 policy, guide or data changed. Version the next experiment separately.")
    days = lock["daily_volume"]
    if verify_volume and days != daily_volume(original_articles(metadata["sample"]), metadata["sample"]):
        raise ValueError("Archive replay differs from frozen daily volumes")
    deferred = [r for r in rows if r["decisions"][VERSION]["action"] == "defer"]
    report = {
        **metadata, **bench.comparisons(rows, VERSIONS), "scope": "development_only",
        "rollout": "not_evaluated", "candidate": VERSION, "fallback": FALLBACK,
        "lock_sha256": LOCK_SHA256, "policy_sha256": lock["policy_sha256"],
        "acceptance_plan": lock["acceptance_plan"],
        "workload": workload(days, seconds, cost), "sensitivity": sensitivity(rows),
        "deferred": {
            "pairs": len(deferred), "stories": len({r["article_id"] for r in deferred}),
            "reasons": dict(Counter(r["decisions"][VERSION]["reason"] for r in deferred)),
            "retrospective_evidence": bench.gaps(deferred),
            "sources": dict(Counter(r["evidence_source"] or "unreviewed" for r in deferred)),
            "secondary_predictions": 0,
        },
    }
    if report["decisions_sha256"] != lock["decisions_sha256"]:
        raise ValueError("Frozen development decisions changed")
    return rows, report


def markdown(report):
    lines = [bench.markdown(report), "## Fallback sensitivity", "",
             "| Deferred action | Snippet recall | Snippet removal | Article recall | Article removal |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for fallback, result in report["sensitivity"].items():
        values = [bench.percent(result[target][key]) for target in ("snippet", "article")
                  for key in ("recall", "removal")]
        lines.append("| " + " | ".join([fallback, *values]) + " |")
    d, w = report["deferred"], report["workload"]
    gap = d["retrospective_evidence"]
    lines.extend(["", "## Secondary review feasibility", "",
                  f"{d['pairs']} development pairs across {d['stories']} stories were deferred. "
                  f"{gap['reviewed']} had retrospective investigations and {gap['known']} had decisive evidence. "
                  "Decision-time availability is unknown. No secondary predictions were made.", "",
                  f"Across the frozen 30 days, {w['deferred']} of {w['pairs']} pairs "
                  f"({bench.percent(w['deferral_rate'])}) would require review, with {w['lookups']} distinct "
                  f"stories. Median daily stories: {w['median_daily_lookups']}, p95: {w['p95_daily_lookups']}.", "",
                  f"Illustrative workload at {w['seconds_per_pair']} seconds per pair and "
                  f"USD {w['cost_per_lookup_usd']} per story: {w['hours']:.1f} hours and "
                  f"USD {w['lookup_cost_usd']:.2f} in retrieval fees. Actual cost was not measured."])
    return "\n".join(lines) + "\n"


def nonnegative(value):
    n = float(value)
    if not 0 <= n < float("inf"):
        raise argparse.ArgumentTypeError("Expected a finite nonnegative number")
    return n


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "build/relevance-v2")
    parser.add_argument("--verify-volume", action="store_true", help="Replay archived Git shards")
    parser.add_argument("--seconds-per-pair", type=nonnegative, default=60)
    parser.add_argument("--usd-per-story", type=nonnegative, default=0.01)
    args = parser.parse_args()
    records, results = benchmark(args.seconds_per_pair, args.usd_per_story, args.verify_volume)
    bench.write_reports(args.output, records, results, markdown(results))
    print(f"Wrote Phase 5.3 development benchmark to {args.output}")
