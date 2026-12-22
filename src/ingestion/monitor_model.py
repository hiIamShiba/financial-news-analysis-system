"""Summarize verified new FinBERT output by scoring day and checkpoint."""

from collections import Counter, defaultdict
from datetime import date
import math
import re

from src.app.dashboard_market import get_ny_timezone
from src.app.securities import TICKERS_LIST
from src.ingestion.monitor_evidence import is_preview
from src.ingestion.monitor_health import _clock, _instant
from src.ingestion.run_report import PUBLISHED_MODEL, SENTIMENT_LABELS


BASELINE_DAYS = 28
MIN_CURRENT = 100
MIN_BASELINE = 1000
MIN_OBSERVED_DAYS = 14
REVIEW_CHANGE_PP = 15
_MAX_COUNT = 2**53 - 1
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_REVISION = re.compile(r"[0-9a-f]{40}")
_DISTRIBUTION = {
    "scored", "missing_scores", "edited_scored", "classes", "score_buckets", "below_060", "ticker_counts",
}


def _require(condition):
    if not condition:
        raise ValueError("Invalid model monitoring evidence")


def _keys(row, expected):
    _require(type(row) is dict and row.keys() == expected)


def _count(value):
    _require(type(value) is int and 0 <= value <= _MAX_COUNT)


def _classes(value, total):
    _keys(value, set(SENTIMENT_LABELS))
    for count in value.values():
        _count(count)
    _require(sum(value.values()) == total)


def _distribution(row):
    for name in ("scored", "missing_scores", "edited_scored", "below_060"):
        _count(row[name])
    scored = row["scored"]
    _require(scored + row["missing_scores"] + row["edited_scored"] > 0)
    _classes(row["classes"], scored)
    buckets = row["score_buckets"]
    _require(type(buckets) is list and len(buckets) == 10)
    for count in buckets:
        _count(count)
    _require(sum(buckets) == scored and sum(buckets[:6]) == row["below_060"])
    ticker_counts = row["ticker_counts"]
    _require(type(ticker_counts) is dict and ticker_counts.keys() <= set(TICKERS_LIST))
    for count in ticker_counts.values():
        _count(count)
        _require(0 < count <= scored)


def _state(row):
    baseline = row["baseline"]
    recent, prior = row["scored"], baseline["scored"]
    if recent < MIN_CURRENT or prior < MIN_BASELINE or baseline["days"] < MIN_OBSERVED_DAYS:
        return "building_baseline"
    if any(100 * abs(row["classes"][label] * prior - baseline["classes"][label] * recent)
           >= REVIEW_CHANGE_PP * recent * prior for label in SENTIMENT_LABELS):
        return "review"
    return "stable"


def validate_model(value):
    """Validate public v1 model data, including its complete field allowlist."""
    _keys(value, {"day", "revisions"})
    day = value["day"]
    _require(isinstance(day, str) and _DAY.fullmatch(day))
    date.fromisoformat(day)
    rows = value["revisions"]
    _require(type(rows) is list and bool(rows))
    revisions = set()
    for row in rows:
        _keys(row, _DISTRIBUTION | {"revision", "mean_score", "baseline", "state"})
        revision = row["revision"]
        _require(isinstance(revision, str) and _REVISION.fullmatch(revision) and revision not in revisions)
        revisions.add(revision)
        _distribution(row)
        mean = row["mean_score"]
        _require((type(mean) in (int, float) and 0 <= mean <= 1) if row["scored"] else mean is None)
        baseline = row["baseline"]
        _keys(baseline, {"scored", "days", "classes"})
        _count(baseline["scored"])
        _count(baseline["days"])
        _require(baseline["days"] <= min(BASELINE_DAYS, baseline["scored"]))
        _require(bool(baseline["days"]) == bool(baseline["scored"]))
        _classes(baseline["classes"], baseline["scored"])
        _require(row["state"] == _state(row))


def _read_output(row):
    _keys(row, _DISTRIBUTION | {"checkpoint", "score_sum"})
    checkpoint = row["checkpoint"]
    _require(isinstance(checkpoint, str))
    name, _, revision = checkpoint.rpartition("@")
    _require(name == PUBLISHED_MODEL and _REVISION.fullmatch(revision))
    _distribution(row)
    score_sum = row["score_sum"]
    _require(type(score_sum) in (int, float) and 0 <= score_sum <= row["scored"])
    return revision


def _evidence(item):
    telemetry = item.get("telemetry") or {}
    classification = telemetry.get("classification") or {}
    if classification.get("state") == "passed" and telemetry.get("model_output"):
        return classification, telemetry["model_output"]
    # Failed attempts cannot commit a run report. A classified failure can only
    # contribute missing scores, never increase either scored denominator.
    event = item.get("stages", {}).get("classification", {})
    if event.get("state") == "failed" and event.get("reason") in ("invalid_predictions", "inference_failed"):
        return event, event.get("model_output")
    return {}, None


def _summarize(revision, attempts, prior, observed_days):
    scored = sum(row["scored"] for row in attempts)
    ticker_counts = Counter()
    for row in attempts:
        ticker_counts.update(row["ticker_counts"])
    baseline = {"scored": sum(prior.values()), "days": observed_days, "classes": dict(prior)}
    return {
        "revision": revision, "scored": scored,
        "missing_scores": sum(row["missing_scores"] for row in attempts),
        "edited_scored": sum(row["edited_scored"] for row in attempts),
        "mean_score": math.fsum(row["score_sum"] for row in attempts) / scored if scored else None,
        "classes": {label: sum(row["classes"][label] for row in attempts) for label in SENTIMENT_LABELS},
        "score_buckets": [sum(row["score_buckets"][i] for row in attempts) for i in range(10)],
        "below_060": sum(row["below_060"] for row in attempts),
        "ticker_counts": dict(ticker_counts), "baseline": baseline,
    }


def _effective_outputs(entries):
    passed = [(finished, seq, output) for finished, seq, ok, output in entries if ok]
    failed = [(finished, seq, output) for finished, seq, ok, output in entries if not ok]
    selected = [output for _, _, output in passed]
    if failed:
        latest_failed = max(failed, key=lambda row: (row[0], row[1]))
        # Edits contribute to usage but cannot resolve missing predictions for new articles.
        latest_scoring = max(((finished, seq) for finished, seq, output in passed if output["scored"]),
                             default=None)
        if latest_scoring is None or latest_failed[:2] > latest_scoring:
            selected.append(latest_failed[2])
    return selected


def build_model(history, now):
    """Use the latest evidenced New York day and its preceding 28 calendar days."""
    clock = _clock(now)
    zone = get_ny_timezone()
    batches = defaultdict(lambda: defaultdict(list))
    for item in history["attempts"].values():
        if is_preview(item):
            continue
        classification, output = _evidence(item)
        finished = _instant(classification.get("finished_at"))
        if output is None or finished is None or finished > clock:
            continue
        try:
            revision = _read_output(output)
            if classification["state"] == "failed":
                _require(not output["scored"] and not output["edited_scored"])
        except ValueError:
            continue
        batches[finished.astimezone(zone).date()][revision].append(
            (finished, item.get("sequence", 0), classification["state"] == "passed", output)
        )
    if not batches:
        return None

    day = max(batches)
    revisions = []
    for revision, attempts in sorted(batches[day].items()):
        prior = Counter(dict.fromkeys(SENTIMENT_LABELS, 0))
        observed_days = 0
        for prior_day, outputs in batches.items():
            if not 1 <= (day - prior_day).days <= BASELINE_DAYS:
                continue
            scored_outputs = [output for _, _, ok, output in outputs.get(revision, ()) if ok and output["scored"]]
            observed_days += bool(scored_outputs)
            for output in scored_outputs:
                prior.update(output["classes"])
        row = _summarize(revision, _effective_outputs(attempts), prior, observed_days)
        row["state"] = _state(row)
        revisions.append(row)
    model = {"day": day.isoformat(), "revisions": revisions}
    validate_model(model)
    return model
