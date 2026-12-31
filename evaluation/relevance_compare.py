"""Reproduce the Phase 5.2 development benchmark without providers or model weights."""

import argparse
import csv
import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from evaluation.news_sample import DATA, ROOT, fingerprint
from evaluation.relevance_policies import CANDIDATE, INDIRECT, METHOD_VERSION, POLICIES, catalog, decide
from src.ingestion.snapshot import atomic_text_writer, write_json

SEED = 42
RUNS = 2000
CLASSES = ("relevant", "irrelevant")
ACTIONS = ("keep", "exclude", "defer")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def read_sheet(directory, name):
    with (directory / name).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    result = {row["pair_id"]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError(f"Duplicate pair in {name}")
    return dict(sorted(result.items()))


def load_inputs(directory=DATA):
    sample = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    pins = json.loads((directory / "benchmark.json").read_text(encoding="utf-8"))
    source = read_sheet(directory, "labels.csv")
    if sample["purpose"] != "development":
        raise ValueError("This benchmark only evaluates the development sample")
    if len(source) != sample["pairs"] or fingerprint(source.values()) != sample["sample_sha256"]:
        raise ValueError("Frozen source mismatch")
    if not pins["recovery_evidence"].keys() <= source.keys():
        raise ValueError("Unknown recovered pair")
    snippets = read_sheet(directory, "snippet_review.csv")
    articles = read_sheet(directory, "article_review.csv")
    for label, sheet in (("snippet", snippets), ("article", articles)):
        if sheet.keys() != source.keys() or digest(list(sheet.values())) != pins[label + "_sha256"]:
            raise ValueError(f"Frozen {label} review mismatch")
    records = []
    for key, row in source.items():
        ticker, title, summary = (row[k] for k in ("ticker", "title", "summary"))
        snippet, article = snippets[key], articles[key]
        if (key != row["article_id"] + "/" + ticker or article["ticker"] != ticker
                or any(snippet[k] != row[k] for k in ("ticker", "title", "summary"))):
            raise ValueError(f"Review source mismatch for {key}")
        records.append({
            "pair_id": key, "article_id": row["article_id"], "ticker": ticker,
            "group": "single" if int(row["ticker_count"]) == 1 else "multi",
            "origin": "recovered" if key in pins["recovery_evidence"] else "presumed_direct",
            "text_sha256": digest([title, summary]), "title": title,
            "snippet": snippet["snippet_relevance"],
            "article": article["article_relevance"] or "unreviewed",
            "review": article["review_reason"] or "unreviewed",
            "evidence_source": article["evidence_source"],
            "decisions": decide(ticker, title, summary),
        })
    keep = {r["pair_id"]: r["decisions"][METHOD_VERSION]["action"] == "keep" for r in records}
    if METHOD_VERSION != pins["matcher_version"] or digest(keep) != pins["matcher_keep_sha256"]:
        raise ValueError("Deployed baseline changed. Review the matcher revision before comparing.")
    return records, {"sample": sample, "pins": pins}


def ratio(n, d):
    return n / d if d else None


def metrics(matrix):
    """Binary metrics on decisions only. Deferred pairs remain visible in the matrix."""
    tp, fn = (matrix["relevant"][a] for a in ACTIONS[:2])
    fp, tn = (matrix["irrelevant"][a] for a in ACTIONS[:2])
    decided = tp + fn + fp + tn
    total = sum(sum(matrix[c].values()) for c in CLASSES)
    return dict(relevant_kept=tp, relevant_hidden=fn, irrelevant_kept=fp, irrelevant_removed=tn,
                decided=decided, eligible=total, coverage=ratio(decided, total),
                precision=ratio(tp, tp + fp), recall=ratio(tp, tp + fn),
                f1=ratio(2 * tp, 2 * tp + fp + fn), removal=ratio(tn, tn + fp))


def score(rows, policy, target, stage):
    labels = (*CLASSES, "insufficient") if target == "snippet" else (*CLASSES, "unknown", "unreviewed")
    matrix = {label: dict.fromkeys(ACTIONS, 0) for label in labels}
    errors = []
    for row in rows:
        label = row[target]
        prediction = row["decisions"][policy][stage]
        matrix[label][prediction] += 1
        if (label, prediction) in (("relevant", "exclude"), ("irrelevant", "keep")):
            errors.append(row["pair_id"])
    return {"counts": matrix, **metrics(matrix), "errors": errors}


def gaps(rows):
    counts = Counter((r["snippet"], r["article"]) for r in rows)
    resolved = sum(counts["insufficient", c] for c in CLASSES)
    reversals = counts["relevant", "irrelevant"] + counts["irrelevant", "relevant"]
    known = sum(r["article"] in CLASSES for r in rows)
    return {
        "pairs": len(rows), "reviewed": sum(r["article"] != "unreviewed" for r in rows),
        "known": known, "resolved": resolved, "reversals": reversals,
        "hidden_relevant": counts["insufficient", "relevant"] + counts["irrelevant", "relevant"],
        "gap_rate_among_known": ratio(resolved + reversals, known),
        "table": {s: {a: counts[s, a] for a in (*CLASSES, "unknown", "unreviewed")}
                  for s in (*CLASSES, "insufficient")},
    }


def summarize(rows, versions=POLICIES):
    policies = {}
    for policy in versions:
        policies[policy] = {
            "deferred": sum(r["decisions"][policy]["action"] == "defer" for r in rows),
            "decided_snippets": score(rows, policy, "snippet", "action"),
            "final_snippets": score(rows, policy, "snippet", "final"),
            "article_actions": score(rows, policy, "article", "action")["counts"],
            "final_articles": score(rows, policy, "article", "final"),
        }
    return {"articles": len({r["article_id"] for r in rows}), "gaps": gaps(rows), "policies": policies}


def intervals(rows, versions=POLICIES):
    """Paired article bootstrap within each company-count stratum, for snippet diagnostics."""
    strata = defaultdict(lambda: defaultdict(list))
    for row in rows:
        strata[row["group"]][row["article_id"]].append(row)
    groups = [list(group.values()) for group in strata.values()]
    rng = random.Random(SEED)
    values = {p: {"recall": [], "removal": []} for p in versions}
    for _ in range(RUNS):
        sample = [r for g in groups for cluster in rng.choices(g, k=len(g)) for r in cluster]
        for policy in versions:
            stats = score(sample, policy, "snippet", "final")
            for metric, draws in values[policy].items():
                if stats[metric] is not None:
                    draws.append(stats[metric])
    result = {}
    for policy, metrics_by_name in values.items():
        result[policy] = {}
        for metric, draws in metrics_by_name.items():
            draws.sort()
            result[policy][metric] = [draws[round(q * (len(draws) - 1))] for q in (.025, .975)] if draws else None
    return result


def comparisons(rows, versions=POLICIES):
    groups = {"overall": rows}
    for field in ("group", "origin", "ticker", "review"):
        for value in sorted({r[field] for r in rows}):
            groups[f"{field}/{value}"] = [r for r in rows if r[field] == value]
    return {
        "groups": {name: summarize(group, versions) for name, group in groups.items()},
        "snippet_final_95pct": {"seed": SEED, "runs": RUNS, "intervals": intervals(rows, versions)},
        "decisions_sha256": digest({r["pair_id"]: r["decisions"] for r in rows}),
    }


def benchmark():
    rows, metadata = load_inputs()
    report = {
        **metadata, "scope": "development_only", "rollout": "not_evaluated",
        "fallback": METHOD_VERSION, "candidate": CANDIDATE,
        "aliases_sha256": digest([catalog(), INDIRECT]),
        **comparisons(rows),
    }
    return rows, report


def percent(value):
    return "n/a" if value is None else f"{value:.1%}"


def markdown(report):
    groups = report["groups"]
    lines = ["# Ticker relevance · development results", "",
             "The labels include AI judgments. The article audit was targeted and cannot establish "
             "rollout readiness or feed-wide rates. " + (
                 "Deferred pairs fall back to the deployed matcher." if report["fallback"] == METHOD_VERSION
                 else "Deferred tags remain retrievable, with no independent evidence of relevance."), "",
             "## Snippet decisions before fallback", "",
             "| Policy | Deferred (all) | Decided / eligible | Precision | Recall | F1 | Insufficient keep / exclude / defer |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for policy, result in groups["overall"]["policies"].items():
        s = result["decided_snippets"]
        actions = " / ".join(str(s["counts"]["insufficient"][a]) for a in ACTIONS)
        lines.append(f"| {policy} | {result['deferred']} | {s['decided']} / {s['eligible']} | "
                     f"{percent(s['precision'])} | {percent(s['recall'])} | {percent(s['f1'])} | {actions} |")
    for target, title in (("final_snippets", "Decisive snippets"), ("final_articles", "Known article judgments")):
        lines.extend(["", f"## {title} after fallback", "",
                      "| Group | Policy | Relevant kept / total | Recall | Irrelevant removed / total | Removal | F1 |",
                      "| --- | --- | ---: | ---: | ---: | ---: | ---: |"])
        for name, group in groups.items():
            if name.startswith(("ticker/", "review/")):
                continue
            for policy, result in group["policies"].items():
                s = result[target]
                tp, tn = s["relevant_kept"], s["irrelevant_removed"]
                lines.append(f"| {name} | {policy} | {tp} / {tp + s['relevant_hidden']} | {percent(s['recall'])} | "
                             f"{tn} / {tn + s['irrelevant_kept']} | {percent(s['removal'])} | {percent(s['f1'])} |")
    lines.extend(["", "## Overall snippet uncertainty after fallback", "",
                  "95% percentile intervals from 2,000 article resamples within single and multi groups.", "",
                  "| Policy | Recall | Removal |", "| --- | ---: | ---: |"])
    for policy, results in report["snippet_final_95pct"]["intervals"].items():
        ranges = [" to ".join(map(percent, bounds)) if bounds else "n/a" for bounds in results.values()]
        lines.append(f"| {policy} | {ranges[0]} | {ranges[1]} |")
    gap = groups["overall"]["gaps"]
    candidate = groups["overall"]["policies"][report["candidate"]]
    actions = candidate["article_actions"]["relevant"]
    lines.extend(["", "## Evidence gaps", "",
                  f"Of {gap['reviewed']} targeted reviews, {gap['known']} had decisive article evidence. "
                  f"Fuller evidence resolved {gap['resolved']} insufficient snippets and reversed "
                  f"{gap['reversals']} decisive judgments. {gap['hidden_relevant']} relevant pairs "
                  "lacked a relevant snippet judgment.", "",
                  f"Of the article-relevant pairs, the candidate initially kept {actions['keep']}, "
                  f"excluded {actions['exclude']} and deferred {actions['defer']}. "
                  f"After fallback it kept {candidate['final_articles']['relevant_kept']}.", "",
                  "See report.json for the cross-tabulation, bootstrap intervals, per-ticker results and error IDs. "
                  "Filter decisions.csv by pair ID for the headline and reasons."])
    return "\n".join(lines) + "\n"


def write_reports(output, rows, report, summary):
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "report.json", report, indent=2)
    with atomic_text_writer(output / "decisions.csv") as stream:
        fields = [k for k in rows[0] if k != "decisions"]
        writer = csv.DictWriter(stream, fieldnames=fields + ["policy", "action", "reason", "final"],
                                lineterminator="\n")
        writer.writeheader()
        for row in rows:
            for policy, choice in row["decisions"].items():
                writer.writerow({**{k: row[k] for k in fields}, "policy": policy, **choice})
    with atomic_text_writer(output / "summary.md") as stream:
        stream.write(summary)


def run(output):
    rows, report = benchmark()
    write_reports(output, rows, report, markdown(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "build/relevance")
    args = parser.parse_args()
    run(args.output)
    print(f"Wrote development benchmark to {args.output}")
