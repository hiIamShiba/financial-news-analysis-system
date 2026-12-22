"""Public per-attempt resource measurements and optional usage estimates."""

from datetime import date, datetime, time, timedelta, timezone
from math import isclose, isfinite
import re

from src.app.dashboard_market import get_ny_timezone
from src.ingestion.monitor_evidence import is_preview
from src.ingestion.monitor_health import _clock, _instant

WINDOW_DAYS = 30
SOURCES = {"cloud_run", "github"}
COMPUTE_SERVICE = {"cloud_run": "cloud_run", "github": "github_actions"}
COUNT_FIELDS = ("requests", "retries", "disk_cache_hits", "memory_cache_hits", "empty_probe_rounds",
                "scored_articles", "new_articles")
TIME_FIELDS = ("collection_s", "collection_cpu_s", "inference_s", "inference_cpu_s", "execution_s")
MEASUREMENTS = (*COUNT_FIELDS, *TIME_FIELDS, "scored_per_inference_second")
EXCLUSIONS = ("research_providers", "storage_and_deployment", "observer", "taxes_and_credits",
              "active_and_unobserved_attempts")
RATE_KEYS = {
    "finnhub": "finnhub_request", "cloud_run": "cloud_run_execution_second",
    "github_actions": "github_actions_execution_second",
}
TIMESTAMP_PATTERN = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z"


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _count(value):
    return type(value) is int and 0 <= value <= 2**53 - 1


def _number(value):
    return _count(value) or (type(value) is float and isfinite(value) and value >= 0)


def _measured(value, predicate=_number):
    return value if predicate(value) else None


def _elapsed(start, end, now):
    return (end - start).total_seconds() if start is not None and end is not None and start <= end <= now else None


def _stage_elapsed(stage, now):
    if stage.get("state") in ("passed", "failed", "skipped"):
        return _elapsed(_instant(stage.get("started_at")), _instant(stage.get("finished_at")), now)
    return None


def _start(item):
    return _instant(item.get("extra", {}).get("started_at")) or _instant(item["run"].get("createdAt"))


def _revision(item):
    snapshot = item["stages"].get("snapshot", {})
    revision = snapshot.get("revision")
    if snapshot.get("state") == "passed" and isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{40}", revision):
        return revision
    return None


def _article_count(item, telemetry, collection, first_by_revision):
    stages = item["stages"]
    snapshot = stages.get("snapshot", {})
    if snapshot.get("state") == "failed" and not snapshot.get("revision"):
        return 0
    if snapshot.get("state") == "skipped" and (
        snapshot.get("reason") == "snapshot_unchanged"
        or any(stages.get(stage, {}).get("state") == "failed"
               for stage in ("collection", "classification", "research"))
    ):
        return 0
    revision = _revision(item)
    if revision is not None:
        if first_by_revision[revision] != item["sequence"]:
            return 0
        return _measured(telemetry.get("totals", {}).get("new_ids", collection.get("counts", {}).get("new_ids")),
                         _count)
    return None


def _throughput(scored, elapsed):
    if scored is not None and elapsed is not None and elapsed > 0:
        return _measured(scored / elapsed)
    return None


def _row(item, started, now, first_by_revision):
    telemetry = item.get("telemetry") or {}
    stages = item["stages"]
    collection = stages.get("collection", {})
    classification = stages.get("classification", {})
    api = {**(collection.get("api") or {}), **(telemetry.get("api") or {})}
    durations = telemetry.get("durations_s") or {}
    collection_usage = collection.get("usage") or {}
    inference_usage = classification.get("usage") or {}
    run = item["run"]
    source = item.get("source")
    finished = _instant(item.get("extra", {}).get("finished_at")) or _instant(run.get("updatedAt"))

    requests = _measured(api.get("http_attempts"), _count)
    retries = _measured(api.get("retries"), _count)
    legacy_requests = _measured(api.get("requests"), _count)
    if requests is None and legacy_requests is not None and retries is not None:
        # Successful historical reports counted network calls before HTTP retries.
        requests = _measured(legacy_requests + retries, _count)
    if requests is not None and retries is not None and retries > requests:
        requests = retries = None

    scored = _measured(telemetry.get("totals", {}).get("classified", inference_usage.get("scored_articles")), _count)
    inference_s = _measured(durations.get("inference"), _number) if telemetry.get("finished_at") else None
    if inference_s is None:
        inference_s = _measured(inference_usage.get("inference_s"))
    collection_s = _measured(durations.get("collect", collection_usage.get("collection_s")))
    return {
        "sequence": item["sequence"], "started_at": _iso(started),
        "outcome": "passed" if run.get("conclusion") == "success" else "failed" if run.get("conclusion") else "unknown",
        "source": source if source in SOURCES else "unknown",
        "requests": requests, "retries": retries,
        "disk_cache_hits": _measured(api.get("cache_hits"), _count),
        "memory_cache_hits": _measured(api.get("memory_cache_hits"), _count),
        "empty_probe_rounds": _measured(api.get("empty_retries"), _count),
        "collection_s": collection_s if collection_s is not None else _stage_elapsed(collection, now),
        "collection_cpu_s": _measured(durations.get("collect_cpu", collection_usage.get("collection_cpu_s"))),
        "inference_s": inference_s,
        "inference_cpu_s": _measured(durations.get("inference_cpu", inference_usage.get("inference_cpu_s"))),
        "execution_s": _elapsed(started, finished, now),
        "scored_articles": scored,
        "scored_per_inference_second": _throughput(scored, inference_s),
        "new_articles": _article_count(item, telemetry, collection, first_by_revision),
    }


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value, re.ASCII):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _services(rows):
    return sorted({"finnhub", *(COMPUTE_SERVICE[row["source"]] for row in rows if row["source"] in COMPUTE_SERVICE)})


def _estimate(rows, rates, now):
    if not isinstance(rates, dict) or not rows:
        return None
    rate_date = _date(rates.get("rate_date"))
    if rates.get("currency") != "USD" or rate_date is None or rate_date > now.date():
        return None
    required = ("new_articles", "execution_s", "requests")
    if any(row["source"] not in SOURCES or any(row[key] is None for key in required) for row in rows):
        return None
    articles = sum(row["new_articles"] for row in rows)
    prices = rates.get("rates")
    services = _services(rows)
    if not articles or not _count(articles) or not isinstance(prices, dict):
        return None
    if any(not _number(prices.get(RATE_KEYS[service])) for service in services):
        return None
    cost = sum(row["requests"] * prices[RATE_KEYS["finnhub"]]
               + row["execution_s"] * prices[RATE_KEYS[COMPUTE_SERVICE[row["source"]]]] for row in rows)
    per_thousand = cost / articles * 1000
    if not _number(cost) or not _number(per_thousand):
        return None
    return {
        "currency": "USD", "rate_date": rate_date.isoformat(), "services": services,
        "exclusions": list(EXCLUSIONS), "attempts": len(rows), "new_articles": articles,
        "total_cost": cost, "per_1000_new_articles": per_thousand,
    }


def build_resources(history, now, *, rates=None):
    """Return measurements for terminal attempts in the last 30 New York dates."""
    now = _clock(now)
    zone = get_ny_timezone()
    first_date = now.astimezone(zone).date() - timedelta(days=WINDOW_DAYS - 1)
    start = datetime.combine(first_date, time.min, zone)
    attempts = sorted(
        (started, item["sequence"], item)
        for item in history.get("attempts", {}).values()
        if not is_preview(item) and item["run"].get("status") == "completed"
        and (started := _start(item)) is not None and started <= now
    )
    first_by_revision = {}
    for _, sequence, item in attempts:
        if revision := _revision(item):
            first_by_revision.setdefault(revision, sequence)
    all_rows = [_row(item, started, now, first_by_revision)
                for started, _, item in reversed(attempts) if started >= start]
    rows = [row for row in all_rows if any(row[key] is not None for key in MEASUREMENTS)]
    if not rows:
        return None
    return {
        "period_start_at": _iso(start), "period_end_at": _iso(now), "attempts": rows,
        "estimate": _estimate(all_rows, rates, now) if not history.get("unavailable") else None,
    }


def _require(condition, label):
    if not condition:
        raise ValueError(f"Invalid public resource {label}")


def _keys(value, keys, label):
    _require(isinstance(value, dict) and value.keys() == set(keys), label)


def _timestamp(value):
    instant = (_instant(value) if isinstance(value, str) and re.fullmatch(TIMESTAMP_PATTERN, value, re.ASCII)
               else None)
    _require(instant is not None, "timestamp")
    return instant


def validate_resources(value):
    """Reject unexpected fields, private values and inconsistent metrics."""
    _keys(value, ("period_start_at", "period_end_at", "attempts", "estimate"), "section")
    start = _timestamp(value["period_start_at"])
    end = _timestamp(value["period_end_at"])
    zone = get_ny_timezone()
    local_start = start.astimezone(zone)
    _require(local_start.time() == time.min and
             (end.astimezone(zone).date() - local_start.date()).days == WINDOW_DAYS - 1, "period")
    rows = value["attempts"]
    _require(isinstance(rows, list) and bool(rows), "attempts")
    sequences = set()
    previous = None
    for row in rows:
        _keys(row, ("sequence", "started_at", "outcome", "source", *MEASUREMENTS), "attempt")
        sequence = row["sequence"]
        started = _timestamp(row["started_at"])
        _require(_count(sequence) and sequence > 0 and sequence not in sequences, "sequence")
        sequences.add(sequence)
        _require(start <= started <= end and (previous is None or previous >= (started, sequence)), "attempt time")
        previous = (started, sequence)
        _require(row["outcome"] in ("passed", "failed", "unknown"), "outcome")
        _require(row["source"] in ("cloud_run", "github", "unknown"), "source")
        _require(any(row[key] is not None for key in MEASUREMENTS), "measurements")
        for key in COUNT_FIELDS:
            _require(row[key] is None or _count(row[key]), key)
        for key in (*TIME_FIELDS, "scored_per_inference_second"):
            _require(row[key] is None or _number(row[key]), key)
        if row["requests"] is not None and row["retries"] is not None:
            _require(row["retries"] <= row["requests"], "retry count")
        expected = _throughput(row["scored_articles"], row["inference_s"])
        actual = row["scored_per_inference_second"]
        _require(actual is expected is None or
                 (actual is not None and expected is not None and isclose(actual, expected)), "throughput")

    estimate = value["estimate"]
    if estimate is None:
        return
    _keys(estimate, ("currency", "rate_date", "services", "exclusions", "attempts", "new_articles",
                     "total_cost", "per_1000_new_articles"), "estimate")
    rate_date = _date(estimate["rate_date"])
    _require(estimate["currency"] == "USD" and rate_date is not None and rate_date <= end.date(), "rate date")
    _require(estimate["services"] == _services(rows) and estimate["exclusions"] == list(EXCLUSIONS), "services")
    _require(all(row["source"] in SOURCES and all(row[key] is not None
                 for key in ("requests", "execution_s", "new_articles")) for row in rows), "estimate coverage")
    articles = estimate["new_articles"]
    _require(_count(estimate["attempts"]) and estimate["attempts"] == len(rows) and
             _count(articles) and articles > 0 and articles == sum(row["new_articles"] for row in rows), "estimate base")
    total, relative = estimate["total_cost"], estimate["per_1000_new_articles"]
    _require(_number(total) and _number(relative) and isclose(relative, total / articles * 1000), "estimate amount")
