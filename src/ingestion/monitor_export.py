"""Project private monitoring evidence into the public snapshot v1 contract."""

from datetime import date, datetime, timezone
import json
import math
import re

from src.ingestion.monitor_evidence import collection_time, is_preview
from src.ingestion.monitor_health import FRESHNESS_LIMIT, PIPELINE_STAGES, expected_slots, observation_expires_at
from src.ingestion.monitor_incidents import validate_incidents
from src.ingestion.monitor_model import validate_model
from src.ingestion.monitor_resources import validate_resources


HEALTH_STATES = {"unknown", "failed", "stale", "running", "degraded", "operational"}
STAGE_STATES = {"pending", "running", "passed", "skipped", "failed", "unknown"}
SLOT_STATES = {"pending", "passed", "failed", "missed", "overdue", "unknown"}
STAGES = ("scheduler", *PIPELINE_STAGES)
TRIGGERS = {"scheduled", "manual", "unknown"}

REASON_CODES = {
    "Monitoring snapshot is missing or invalid": "snapshot_invalid",
    "Monitoring snapshot has expired": "snapshot_expired",
    "Latest monitoring request failed": "monitor_request_failed",
    "Monitoring source unavailable": "monitor_source_unavailable",
    "A previous refresh failed and recovery has not been verified": "recovery_unverified",
    "Scheduler is paused": "scheduler_paused",
    "Scheduler configuration update failed": "scheduler_update_failed",
    "Scheduler invocation failed": "scheduler_invocation_failed",
    "Scheduler schedule or time zone differs from the expected cadence": "schedule_mismatch",
    "Current scheduler configuration is unavailable": "scheduler_unavailable",
    "Scheduled start was missed": "scheduled_start_missed",
    "Scheduled invocation succeeded": "scheduler_invoked",
    "Awaiting scheduled start": "awaiting_scheduled_start",
    "Current scheduled execution evidence is unavailable": "scheduled_execution_unavailable",
    "Scheduled refresh started late": "scheduled_start_late",
    "Refresh exceeded its 45-minute deadline": "refresh_overdue",
    "Verified data is more than 26 hours old": "verified_data_stale",
    "No verified publication baseline is available": "verified_baseline_unavailable",
    "Refresh is active": "refresh_active",
    "Research completed with warnings": "research_warning",
    "Historical run · Partial stage records": "legacy_evidence_partial",
    "Unverified no-change baseline": "unchanged_unverified",
    "Collector execution failed": "execution_failed",
    "Execution outcome unavailable": "execution_outcome_unavailable",
    "No matching collection record": "collection_record_unavailable",
    "Collection report available": "collection_report_available",
    "Workflow step succeeded": "legacy_step_passed",
    "Workflow step failed": "legacy_step_failed",
    "Collection record committed": "legacy_record_committed",
    "Legacy push resolved": "legacy_push_resolved",
    "Required checks failed": "checks_failed",
    "Required checks passed": "checks_passed",
    "Missing workflow evidence": "workflow_evidence_unavailable",
    "Workflow in progress": "workflow_active",
    "Awaiting production verification": "verification_pending",
    "Publication failed": "publication_failed",
    "Workflow unsuccessful": "workflow_failed",
    "Production files verified": "production_verified",
    "Production verification unavailable": "production_verification_unavailable",
    "No publishable change": "snapshot_unchanged",
    "Waiting for snapshot": "snapshot_pending",
}
for _stage in PIPELINE_STAGES:
    REASON_CODES[f"{_stage.capitalize()} evidence unavailable"] = f"{_stage}_evidence_unavailable"
    REASON_CODES[f"Blocked by {_stage}"] = f"blocked_by_{_stage}"

APPROVED_REASONS = set(REASON_CODES.values()) | {
    "checkout_failed", "setup_failed", "collected", "collection_warnings", "reason_unavailable",
    "classification_complete", "no_text_to_score", "invalid_predictions", "snapshot_id_mismatch",
    "missing_snapshot_evidence", "inference_failed", "no_session_due", "research_current",
    "research_complete", "research_provider_warning", "research_invalid_reports",
    "missing_research_coverage", "snapshot_base_unverified", "snapshot_pushed", "ci_dispatch_failed",
} | {f"{stage}_{state}" for stage in STAGES for state in STAGE_STATES}

STAGE_COUNTS = {
    "scheduler": (),
    "collection": ("archive_ids", "new_ids", "linked_existing", "capped_ticker_days", "recovered_new",
                   "recovered_linked", "configured_tickers", "queried_tickers"),
    "classification": ("new_scored", "edited_scored", "invalid_predictions"),
    "research": ("expected_sessions", "expected_tickers", "expected_reports", "valid_reports",
                 "reused_reports", "missing_reports", "invalid_reports", "provider_failures"),
    "snapshot": (),
    "checks": (),
    "publication": (),
}
ATTEMPT_COUNTS = ("new_articles", "linked_articles", "scored_articles", "edited_articles",
                  "capped_ticker_days", "retries", "warnings", "informational_alerts")
ALERT_KINDS = {"capped", "zero_fetched", "zero_new", "low_volume", "api_retries"}
OPTIONAL_SECTIONS = ("model", "incidents", "resources")

_UTC_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)")
_SENSITIVE_TEXT = re.compile(
    rb"https?://|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    rb"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AIza[A-Za-z0-9_-]{35}|"
    rb"AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{20,}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)|"
    rb"\b(?:projects/[^/]+/(?:locations|secrets)/|run\.googleapis\.com/)",
    re.IGNORECASE,
)


def _iso(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        except ValueError:
            return None
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return None


def _reason(value, fallback="reason_unavailable"):
    if isinstance(value, str):
        if value in APPROVED_REASONS:
            return value
        if value in REASON_CODES:
            return REASON_CODES[value]
        if re.fullmatch(r"[0-9]+ collection warnings", value):
            return "collection_warnings"
    return fallback


def _stage_summary(name, evidence):
    state = evidence.get("state")
    state = state if state in STAGE_STATES else "unknown"
    start = _iso(evidence.get("started_at"))
    finish = _iso(evidence.get("finished_at"))
    duration = (_timestamp(finish) - _timestamp(start)).total_seconds() if start and finish else None
    counts = evidence.get("counts") or {}
    return {"state": state, "reason": _reason(evidence.get("reason"), f"{name}_{state}"),
            "started_at": start, "finished_at": finish, "duration_s": duration,
            "counts": {key: counts.get(key) for key in STAGE_COUNTS[name]}}


def _attempt_stages(item):
    private = item.get("stages") or {}
    telemetry = item.get("telemetry") or {}
    collection = private.get("collection") or {}
    totals = telemetry.get("totals") or {}
    ticker_rows = telemetry.get("by_ticker") or {}
    counts = {**totals, **(collection.get("counts") or {})}
    if ticker_rows:
        counts.setdefault("configured_tickers", len(ticker_rows))
        queried = [_ticker_queried(row) for row in ticker_rows.values()]
        counts.setdefault("queried_tickers", sum(queried) if None not in queried else None)
    started_at = collection.get("started_at") or telemetry.get("started_at")
    finished_at = collection.get("finished_at") or telemetry.get("collection_finished_at")
    if (private.get("snapshot") or {}).get("reason") == "snapshot_unchanged":
        finished_at = collection_time(item) or finished_at
    collection = {**collection, "started_at": started_at, "finished_at": finished_at, "counts": counts}
    return {name: _stage_summary(name, collection if name == "collection" else private.get(name) or {})
            for name in PIPELINE_STAGES}


def _ticker_queried(row):
    queried = row.get("queried")
    if type(queried) is bool:
        return queried
    fetched = row.get("fetched_rows")
    return True if type(fetched) is int and fetched > 0 else None


def _attempt_summary(item):
    run = item["run"]
    event = run.get("event")
    trigger = "scheduled" if event in {"schedule", "scheduled"} else (
        "manual" if event in {"workflow_dispatch", "Cloud Run", "manual"} else "unknown")
    status = run.get("status")
    state = {"in_progress": "running", "running": "running", "queued": "pending",
             "requested": "pending", "waiting": "pending", "pending": "pending"}.get(status, "unknown")
    if status == "completed" and run.get("conclusion"):
        state = "passed" if run["conclusion"] == "success" else "failed"
    extra = item.get("extra") or {}
    telemetry = item.get("telemetry") or {}
    totals = telemetry.get("totals") or {}
    collected = item["stages"].get("collection", {}).get("counts") or {}
    linked = totals.get("linked_articles", collected.get("linked_articles"))
    if linked is None and totals.get("linked_existing", collected.get("linked_existing")) == 0:
        linked = 0
    warnings = item.get("warn_count") if item.get("telemetry") is not None else None
    info = item.get("info_count") if item.get("telemetry") is not None else None
    api = telemetry.get("api") or {}
    retries = api.get("retries")
    if retries is not None:
        retries += api.get("empty_retries", 0)
    return {
        "sequence": item["sequence"], "trigger": trigger, "state": state,
        "scheduled_at": _iso(item.get("scheduled_at")) if trigger == "scheduled" else None,
        "invoked_at": _iso(item.get("invoked_at")),
        "created_at": _iso(run.get("createdAt")),
        "started_at": _iso(extra.get("started_at") or run.get("createdAt")),
        "finished_at": _iso(extra.get("finished_at") or run.get("updatedAt")) if status == "completed" else None,
        "duration_s": item.get("duration_s"),
        "counts": dict(zip(ATTEMPT_COUNTS, (item.get("new_count"), linked,
                       item.get("classified_count"), totals.get("edited_ids"), item.get("capped_count"),
                       retries, warnings, info))),
        "alerts": [{"code": row["kind"], "severity": row["severity"]} for row in item.get("anomalies", ())
                   if row.get("kind") in ALERT_KINDS and row.get("severity") in {"warn", "info"}],
    }


def build_snapshot(history, now, summary, scheduler, verified, metrics):
    """Select public evidence. Validate with encode_snapshot before publication."""
    clock = _timestamp(_iso(now))
    observed_at = _timestamp(_iso(history.get("observed_at", clock)))
    _require(observed_at <= clock, "observation time")
    verified = verified or {}
    rows = [dict(_attempt_summary(item), stages=_attempt_stages(item))
            for item in history["attempts"].values() if not is_preview(item)]
    rows.sort(key=lambda row: (_attempt_time(row), row["sequence"]), reverse=True)
    latest = {key: value for key, value in rows[0].items() if key != "stages"} if rows else None
    stages = {"scheduler": _stage_summary("scheduler", scheduler or {}),
              **(rows[0]["stages"] if rows else _attempt_stages({}))}
    if (latest and stages["snapshot"]["reason"] == "snapshot_unchanged"
            and (not verified.get("unchanged_checked_at") or
                 _iso(verified["unchanged_checked_at"]) != stages["collection"]["finished_at"])):
        stages["publication"] = _stage_summary("publication", {"reason": "Unverified no-change baseline"})
    slots = [{"due_at": _iso(due), "state": slot["state"], "overdue": slot["overdue"], "late": slot.get("late")}
             for due, slot in history["slots"].items()]
    slots.sort(key=lambda row: row["due_at"], reverse=True)
    health = "unknown" if summary["state"] == "legacy" else summary["state"]
    return {
        "schema_version": 1, "observed_at": _iso(observed_at),
        "expires_at": _iso(observation_expires_at(observed_at)),
        "health": health, "reasons": list(dict.fromkeys(_reason(reason) for reason in summary["reasons"])),
        "next_due_at": _iso(expected_slots(observed_at)["next_due_at"]),
        "last_verified": {"collection_finished_at": _iso(verified.get("collection_finished_at")),
                          "published_at": _iso(verified.get("published_at")),
                          "unchanged_checked_at": _iso(verified.get("unchanged_checked_at")),
                          "archive_count": (verified.get("totals") or {}).get("archive_ids")},
        "latest_attempt": latest, "stages": stages,
        "daily": metrics["daily"], "ranges": metrics["ranges"],
        "history": {"slots": slots, "attempts": rows},
    }


def _require(condition, field):
    if not condition:
        # The field name comes from the schema. Never echo a rejected value.
        raise ValueError(f"Invalid public snapshot field: {field}")


def _keys(row, keys, field):
    _require(type(row) is dict and row.keys() == set(keys), field)


def _timestamp(value):
    _require(isinstance(value, str) and _UTC_TIMESTAMP.fullmatch(value), "UTC timestamp")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _date(value):
    _require(isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value), "date")
    return date.fromisoformat(value)


def _count(value):
    _require(type(value) is int and value >= 0, "count")


def _number(value):
    _require(type(value) is int and value >= 0 or type(value) is float and math.isfinite(value) and value >= 0,
             "number")


def _enum(value, choices, field):
    _require(type(value) is str and value in choices, field)


def _nullable(value, validate):
    return validate(value) if value is not None else None


def _counts(row, keys, *, nullable=False):
    _keys(row, keys, "counts")
    for value in row.values():
        if value is not None or not nullable:
            _count(value)


def _times(row, keys, observed):
    timestamps = [_nullable(row[key], _timestamp) for key in keys]
    known = [value for value in timestamps if value is not None]
    _require(known == sorted(known) and all(value <= observed for value in known), "timestamp ordering")
    return timestamps


def _stages(rows, names, observed):
    _keys(rows, names, "stages")
    for name, row in rows.items():
        _keys(row, ("state", "reason", "started_at", "finished_at", "duration_s", "counts"), "stage")
        _enum(row["state"], STAGE_STATES, "stage state")
        _enum(row["reason"], APPROVED_REASONS, "stage reason")
        start, finish = _times(row, ("started_at", "finished_at"), observed)
        _nullable(row["duration_s"], _number)
        _require(row["duration_s"] == ((finish - start).total_seconds() if start and finish else None),
                 "stage duration")
        _counts(row["counts"], STAGE_COUNTS[name], nullable=True)
    collection = rows["collection"]["counts"]
    _bounded(collection["queried_tickers"], collection["configured_tickers"], "stage ticker coverage")


def _attempt_time(row):
    return _timestamp(row["created_at"])


def _attempt(row, observed, *, historical=False):
    fields = ("sequence", "trigger", "state", "scheduled_at", "invoked_at", "created_at", "started_at",
              "finished_at", "duration_s", "counts", "alerts")
    _keys(row, (*fields, "stages") if historical else fields, "attempt")
    _count(row["sequence"])
    _require(row["sequence"] >= 1, "attempt sequence")
    _enum(row["state"], STAGE_STATES - {"skipped"}, "attempt state")
    _enum(row["trigger"], TRIGGERS, "attempt trigger")
    _require(row["trigger"] == "scheduled" or row["scheduled_at"] is None, "attempt scheduled time")
    _times(row, ("scheduled_at", "invoked_at", "started_at", "finished_at"), observed)
    _require(_attempt_time(row) <= observed, "attempt creation time")
    _nullable(row["duration_s"], _number)
    _counts(row["counts"], ATTEMPT_COUNTS, nullable=True)
    _require(type(row["alerts"]) is list, "alerts")
    for alert in row["alerts"]:
        _keys(alert, ("code", "severity"), "alert")
        _enum(alert["code"], ALERT_KINDS, "alert code")
        _enum(alert["severity"], {"info", "warn"}, "alert severity")
    if historical:
        _stages(row["stages"], PIPELINE_STAGES, observed)


def _history(history, observed):
    _keys(history, ("slots", "attempts"), "history")
    _require(all(type(history[key]) is list for key in history), "history lists")
    slots = []
    for row in history["slots"]:
        _keys(row, ("due_at", "state", "overdue", "late"), "slot")
        slots.append(_timestamp(row["due_at"]))
        _enum(row["state"], SLOT_STATES, "slot state")
        _require(type(row["overdue"]) is bool, "slot deadline")
        _require(row["late"] is None or type(row["late"]) is bool, "slot delayed start")
    _require(slots == sorted(set(slots), reverse=True), "slot order")
    sequences = set()
    attempt_order = []
    for row in history["attempts"]:
        _attempt(row, observed, historical=True)
        sequence = row["sequence"]
        _require(sequence not in sequences, "attempt sequence")
        sequences.add(sequence)
        attempt_order.append((_attempt_time(row), sequence))
    _require(attempt_order == sorted(attempt_order, reverse=True), "attempt order")


def _bounded(part, total, field):
    _require(part is None or total is None or part <= total, field)


def _rate(value, part, total):
    _bounded(part, total, "rate counts")
    _nullable(value, _number)
    expected = part / total if part is not None and total else None
    _require(value == expected, "rate")


def _distribution(row):
    _keys(row, ("samples", "median_s", "p95_s"), "duration summary")
    _count(row["samples"])
    for name in ("median_s", "p95_s"):
        if row["samples"]:
            _number(row[name])
        else:
            _require(row[name] is None, "duration summary without samples")
    _bounded(row["median_s"], row["p95_s"], "duration percentiles")


def _range(row, days, observed):
    date_fields = ("start_date", "end_date", "coverage_start_date", "coverage_end_date")
    _keys(row, (*date_fields, "scheduled", "publication", "classification", "ticker", "durations", "freshness"),
          "range")
    start, end = _date(row["start_date"]), _date(row["end_date"])
    _require((end - start).days == days - 1, "range dates")
    coverage_start = _nullable(row["coverage_start_date"], _date)
    coverage_end = _nullable(row["coverage_end_date"], _date)
    _require((coverage_start is coverage_end is None) or (
        coverage_start is not None and coverage_end is not None and start <= coverage_start <= coverage_end <= end
    ), "coverage dates")

    schedule = row["scheduled"]
    counts = ("elapsed", "known", "passed", "failed", "missed", "overdue", "deadline_missed", "pending", "unknown")
    _keys(schedule, (*counts, "rate"), "scheduled metrics")
    _counts({key: schedule[key] for key in counts}, counts)
    _require(schedule["known"] == sum(schedule[key] for key in ("passed", "failed", "missed", "overdue")),
             "known slots")
    _require(schedule["elapsed"] == schedule["known"] + schedule["pending"] + schedule["unknown"] <= days,
             "elapsed slots")
    _require(schedule["overdue"] <= schedule["deadline_missed"] <= schedule["elapsed"], "overdue slots")
    _rate(schedule["rate"], schedule["passed"], schedule["known"])

    publication = row["publication"]
    counts = ("terminal", "passed", "failed", "pending", "unknown", "skipped")
    _keys(publication, (*counts, "rate"), "publication metrics")
    _counts({key: publication[key] for key in counts}, counts)
    _require(publication["terminal"] == publication["passed"] + publication["failed"], "terminal publications")
    _rate(publication["rate"], publication["passed"], publication["terminal"])

    classification = row["classification"]
    _keys(classification, ("new_articles", "scored_articles", "rate"), "classification metrics")
    for key in ("new_articles", "scored_articles"):
        _nullable(classification[key], _count)
    _rate(classification["rate"], classification["scored_articles"], classification["new_articles"])

    ticker = row["ticker"]
    _counts(ticker, ("configured", "queried", "zero_fetched", "zero_new", "capped", "recovered_articles"),
            nullable=True)
    _bounded(ticker["queried"], ticker["configured"], "ticker coverage")
    for key in ("zero_fetched", "zero_new", "capped"):
        _bounded(ticker[key], ticker["queried"], "ticker outcome counts")

    durations = row["durations"]
    _keys(durations, ("collection", "inference", "research", "execution", "end_to_end"), "durations")
    for duration in durations.values():
        _distribution(duration)
    freshness = row["freshness"]
    _keys(freshness, ("age_s", "latest_article_at"), "freshness")
    _nullable(freshness["age_s"], _number)
    _times(freshness, ("latest_article_at",), observed)
    return end


def _metrics(snapshot, observed):
    ranges = snapshot["ranges"]
    _keys(ranges, ("7", "30", "90"), "ranges")
    range_ends = {_range(row, int(days), observed) for days, row in ranges.items()}
    _require(len(range_ends) == 1, "range end dates")
    _require(type(snapshot["daily"]) is list, "daily metrics")
    days = []
    counts = ("new_articles", "linked_articles", "edited_articles")
    for row in snapshot["daily"]:
        _keys(row, ("date", *counts, "latency"), "daily row")
        days.append(_date(row["date"]))
        _counts({key: row[key] for key in counts}, counts, nullable=True)
        _distribution(row["latency"])
    if days:
        _require(days == sorted(set(days)) and _date(ranges["90"]["start_date"]) <= days[0]
                 and days[-1] <= _date(ranges["90"]["end_date"]), "daily date order")


def _validate_operational(snapshot, observed):
    """Check current evidence without disqualifying a verified recovery for prior failures."""
    verified = snapshot["last_verified"]
    _require(verified["collection_finished_at"] and verified["published_at"], "verified baseline")
    anchor = verified["unchanged_checked_at"] or verified["collection_finished_at"]
    _require(observed - _timestamp(anchor) <= FRESHNESS_LIMIT, "verified freshness")
    latest = snapshot["latest_attempt"]
    _require(not snapshot["reasons"] and latest and latest["state"] == "passed", "operational attempt")
    slots = snapshot["history"]["slots"]
    due = expected_slots(observed)["latest_due_at"]
    _require(slots and _timestamp(slots[0]["due_at"]) == due, "current scheduled slot")
    recovered = (slots[0]["state"] == "failed" and latest["trigger"] == "manual"
                 and _attempt_time(latest) >= due)
    _require(slots[0]["state"] == "passed" or recovered, "scheduled outcome")

    stages = snapshot["stages"]
    _require(stages["scheduler"]["state"] == "passed", "operational scheduler")
    _require(all(stages[name] == snapshot["history"]["attempts"][0]["stages"][name]
                 for name in PIPELINE_STAGES), "latest stage evidence")
    allowed_skips = {"classification": {"no_text_to_score"}, "research": {"no_session_due", "research_current"}}
    for name in ("collection", "classification", "research"):
        stage = stages[name]
        _require(stage["state"] == "passed" or (
            stage["state"] == "skipped" and stage["reason"] in allowed_skips.get(name, ())
        ), "operational " + name)

    publication = [stages[name] for name in ("snapshot", "checks", "publication")]
    if stages["snapshot"]["state"] == "skipped":
        _require(verified["unchanged_checked_at"] and
                 verified["unchanged_checked_at"] == stages["collection"]["finished_at"] and
                 all(row["state"] == "skipped" and row["reason"] == "snapshot_unchanged"
                     for row in publication), "verified unchanged check")
    else:
        _require(all(row["state"] == "passed" for row in publication), "verified publication")


def _validate(snapshot):
    _require(type(snapshot) is dict, "snapshot")
    optional = [key for key in OPTIONAL_SECTIONS if key in snapshot]
    _keys(snapshot, ("schema_version", "observed_at", "expires_at", "health", "reasons", "next_due_at",
                     "last_verified", "latest_attempt", "stages", "daily", "ranges", "history", *optional), "snapshot")
    _require(type(snapshot["schema_version"]) is int and snapshot["schema_version"] == 1, "schema version")
    observed = _timestamp(snapshot["observed_at"])
    expiry = _timestamp(snapshot["expires_at"])
    due = _timestamp(snapshot["next_due_at"])
    _require(observed < expiry <= observation_expires_at(observed) and due == expected_slots(observed)["next_due_at"],
             "snapshot timestamps")
    _enum(snapshot["health"], HEALTH_STATES, "health")
    _require(type(snapshot["reasons"]) is list, "health reasons")
    for reason in snapshot["reasons"]:
        _enum(reason, APPROVED_REASONS, "health reason")
    verified = snapshot["last_verified"]
    _keys(verified, ("collection_finished_at", "published_at", "unchanged_checked_at", "archive_count"),
          "last verified")
    _times(verified, ("collection_finished_at", "published_at"), observed)
    _times(verified, ("collection_finished_at", "unchanged_checked_at"), observed)
    _nullable(verified["archive_count"], _count)
    _stages(snapshot["stages"], STAGES, observed)
    _history(snapshot["history"], observed)
    attempts = snapshot["history"]["attempts"]
    latest = snapshot["latest_attempt"]
    if latest is not None:
        _attempt(latest, observed)
    _require(latest == ({key: value for key, value in attempts[0].items() if key != "stages"} if attempts else None),
             "latest attempt")
    if snapshot["health"] == "operational":
        _validate_operational(snapshot, observed)
    _metrics(snapshot, observed)
    if "model" in snapshot:
        validate_model(snapshot["model"])
        _require(snapshot["model"]["day"] <= snapshot["ranges"]["90"]["end_date"], "model date")
    if "incidents" in snapshot:
        validate_incidents(snapshot["incidents"], snapshot["observed_at"])
    if "resources" in snapshot:
        resources = snapshot["resources"]
        validate_resources(resources)
        _require(_timestamp(resources["period_end_at"]) == observed, "resource observation")
        evidence = {row["sequence"]: (row["started_at"], row["state"]) for row in attempts}
        for row in resources["attempts"]:
            _require(evidence.get(row["sequence"]) == (row["started_at"], row["outcome"]), "resource attempt")
    return observed, expiry


def encode_snapshot(snapshot):
    """Validate and serialize before any caller opens or replaces a public object."""
    try:
        _validate(snapshot)
        payload = json.dumps(snapshot, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (OverflowError, RecursionError, TypeError):
        raise ValueError("Invalid public snapshot") from None
    _require(not _SENSITIVE_TEXT.search(payload), "serialized content")
    return payload


def _unique_keys(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "duplicate JSON key")
    return result


def read_snapshot(payload, now):
    """Read snapshot v1 and expire cached observations against the reader's clock."""
    now = _timestamp(_iso(now))
    try:
        _require(isinstance(payload, (str, bytes)), "snapshot payload")
        snapshot = json.loads(payload, object_pairs_hook=_unique_keys)
        observed, expiry = _validate(snapshot)
        _require(observed <= now, "observation time")
    except (ValueError, OverflowError, RecursionError, TypeError):
        return {"health": "unknown", "reasons": ["snapshot_invalid"], "observed_at": None}
    if now >= expiry:
        snapshot["health"] = "unknown"
        snapshot["reasons"] = list(dict.fromkeys(("snapshot_expired", *snapshot["reasons"])))
    return snapshot
