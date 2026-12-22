"""Persistent incident transitions derived from reconciled monitoring evidence."""

from datetime import timedelta
import re

from src.ingestion.monitor_health import (
    EXPECTED_CRON, EXPECTED_ZONE, FRESHNESS_LIMIT, PIPELINE_STAGES, _clock, _instant,
    REFRESH_DEADLINE, STARTUP_GRACE, expected_slots, observation_expires_at,
)


INCIDENT_REASONS = {
    "scheduler": {"scheduler_paused", "scheduler_update_failed", "scheduler_invocation_failed",
                  "scheduled_start_missed"},
    "execution": {"execution_failed", "refresh_overdue"},
    "collection": {"collection_failed", "checkout_failed", "setup_failed", "legacy_step_failed"},
    "classification": {"classification_failed", "inference_failed", "invalid_predictions",
                       "snapshot_id_mismatch", "legacy_step_failed"},
    "research": {"research_failed", "missing_research_coverage", "legacy_step_failed"},
    "snapshot": {"snapshot_failed", "snapshot_base_unverified", "legacy_step_failed"},
    "checks": {"checks_failed", "workflow_failed", "ci_dispatch_failed"},
    "publication": {"publication_failed", "verified_data_stale"},
    "monitoring": {"monitor_source_unavailable", "observer_observation_gap"},
}
VERIFIED_RECOVERY_SKIPS = {
    "classification": {"no_text_to_score"},
    "research": {"research_current"},
    "snapshot": {"snapshot_unchanged"},
    "checks": {"snapshot_unchanged"},
    "publication": {"snapshot_unchanged"},
}
FIELDS = ("stage", "reason", "detected_at", "last_observed_at", "scheduled_at", "recovered_at")
UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z")
WINDOW = timedelta(days=91)


def _iso(value):
    return _clock(value).isoformat().replace("+00:00", "Z")


def _identity(row):
    return _clock(row["detected_at"]), row["stage"], row["reason"]


def _time(value):
    if type(value) is not str or not UTC.fullmatch(value):
        raise ValueError("Invalid incident timestamp")
    return _clock(value)


def validate_incidents(value, observed_at=None):
    """Validate the public list without echoing rejected data."""
    if type(value) is not list:
        raise ValueError("Invalid incident list")
    observed = _clock(observed_at) if observed_at is not None else None
    identities, active = [], set()
    for row in value:
        if type(row) is not dict or row.keys() != set(FIELDS):
            raise ValueError("Invalid incident fields")
        stage, reason = row["stage"], row["reason"]
        if (type(stage) is not str or type(reason) is not str or
                reason not in INCIDENT_REASONS.get(stage, ())):
            raise ValueError("Invalid incident reason")
        detected, seen = _time(row["detected_at"]), _time(row["last_observed_at"])
        recovered = _time(row["recovered_at"]) if row["recovered_at"] is not None else None
        slot = _time(row["scheduled_at"]) if row["scheduled_at"] is not None else None
        if (seen < detected or recovered is not None and recovered < seen or
                slot is not None and (slot > detected or stage == "monitoring") or
                observed is not None and (recovered or seen) > observed):
            raise ValueError("Invalid incident timestamp ordering")
        if recovered is None:
            if (stage, reason) in active:
                raise ValueError("Duplicate open incident")
            active.add((stage, reason))
        identities.append((detected, stage, reason))
    if identities != sorted(set(identities), reverse=True):
        raise ValueError("Invalid incident order")


def _attempt_conditions(snapshot):
    failures, recoveries = {}, {}
    unchanged = snapshot["last_verified"]["unchanged_checked_at"]
    newer_verified = False
    for row in snapshot["history"]["attempts"]:
        order = (_clock(row["created_at"]), row["sequence"])
        stages = row["stages"]
        verified = stages["publication"]["state"] == "passed" or (
            unchanged is not None and stages["collection"]["finished_at"] == unchanged and
            stages["snapshot"]["reason"] == "snapshot_unchanged")
        if verified and row["state"] == "passed":
            newer_verified = True
            recoveries.setdefault("execution", order)
            for stage in PIPELINE_STAGES:
                stage_state = stages[stage]["state"]
                if (stage_state == "passed" or
                        (stage_state == "skipped" and
                         stages[stage]["reason"] in VERIFIED_RECOVERY_SKIPS.get(stage, ()))):
                    recoveries.setdefault(stage, order)
        if newer_verified:
            continue
        failed = [(stage, item["reason"]) for stage, item in stages.items() if item["state"] == "failed"]
        if not failed and row["state"] == "failed":
            failed.append(("execution", "execution_failed"))
        for stage, reason in failed:
            if reason not in INCIDENT_REASONS[stage]:
                reason = f"{stage}_failed"
            failures.setdefault((stage, reason), (row["scheduled_at"], order))
    return failures, recoveries


def update_incidents(history, snapshot):
    """Fold one observation into private state and project the sanitized public rows."""
    now = _clock(snapshot["observed_at"])
    at = _iso(now)
    state = history.setdefault("incident_monitor", {"rows": [], "review": {}})
    previous = _instant(state.get("observed_at"))
    if previous is not None and now <= previous:
        return [{key: row[key] for key in FIELDS} for row in state["rows"]]

    rows = [row for row in state["rows"]
            if row["recovered_at"] is None or _clock(row["recovered_at"]) >= now - WINDOW]
    open_rows = {(row["stage"], row["reason"]): row for row in rows if row["recovered_at"] is None}
    due = _iso(expected_slots(now)["latest_due_at"])
    unavailable = history["unavailable"]
    transition_counts = {"opened": 0, "recovered": 0}

    def report(stage, reason, scheduled_at, reference=None, detected_at=at):
        row = open_rows.get((stage, reason))
        if row is None:
            row = dict(stage=stage, reason=reason, detected_at=detected_at, last_observed_at=detected_at,
                       scheduled_at=scheduled_at, recovered_at=None, reference=reference)
            open_rows[(stage, reason)] = row
            rows.append(row)
            transition_counts["opened"] += 1
        else:
            row["last_observed_at"] = at
            if reference is not None:
                row["reference"] = reference
        return row

    def recover(row):
        row["recovered_at"] = at
        transition_counts["recovered"] += 1

    if previous is not None and now > (expiry := observation_expires_at(previous)):
        recover(report("monitoring", "observer_observation_gap", None, detected_at=_iso(expiry)))
    monitor_loss = ("monitoring", "monitor_source_unavailable")
    if unavailable:
        report(*monitor_loss, None)
    elif monitor_loss in open_rows:
        recover(open_rows[monitor_loss])

    latest = snapshot["latest_attempt"] or {}
    freshness = _instant(snapshot["last_verified"]["unchanged_checked_at"] or
                         snapshot["last_verified"]["collection_finished_at"])
    verified_at = _instant(snapshot["last_verified"]["unchanged_checked_at"] or
                           snapshot["last_verified"]["published_at"])
    fresh = freshness is not None and now - freshness <= FRESHNESS_LIMIT
    scheduler = snapshot["stages"]["scheduler"]
    scheduler_reason = scheduler["reason"]
    configuration = history.get("scheduler") or {}
    scheduler_current = ("scheduler" not in unavailable and
                         (checked := _instant(configuration.get("observed_at"))) is not None and
                         checked <= now < observation_expires_at(checked))
    configuration_restored = (scheduler_current and
                              str(configuration.get("state")).lower() in {"enabled", "active"} and
                              configuration.get("schedule") == EXPECTED_CRON and
                              configuration.get("time_zone") == EXPECTED_ZONE)
    scheduler_failures = INCIDENT_REASONS["scheduler"] - {"scheduled_start_missed"}
    if scheduler_reason in scheduler_failures:
        report("scheduler", scheduler_reason, due)
    for reason in scheduler_failures - {scheduler_reason}:
        row = open_rows.get(("scheduler", reason))
        if row is not None and (scheduler["state"] == "passed" if reason == "scheduler_invocation_failed"
                                else configuration_restored):
            recover(row)

    confirmed = set(snapshot["reasons"])
    slot_overdue = any(row["due_at"] == due and row["state"] == "overdue"
                       for row in snapshot["history"]["slots"])
    overdue_slot = due if slot_overdue else latest.get("scheduled_at")
    deadlines = {
        ("scheduler", "scheduled_start_missed"): (due, due, STARTUP_GRACE),
        ("execution", "refresh_overdue"): (
            overdue_slot, overdue_slot or latest.get("started_at") or due, REFRESH_DEADLINE),
        ("publication", "verified_data_stale"): (due, due, timedelta()),
    }

    def deadline_recovered(reason, reference, grace):
        if reason == "verified_data_stale":
            return fresh
        start = _clock(reference)
        return (freshness is not None and freshness > start and
                verified_at is not None and verified_at >= start + grace)

    for (stage, reason), (slot, reference, grace) in deadlines.items():
        row = open_rows.get((stage, reason))
        if reason in confirmed:
            restored = deadline_recovered(reason, reference, grace)
            if not restored or (row is None and not any(
                (prior["stage"], prior["reason"], prior["reference"]) == (stage, reason, reference)
                for prior in rows
            )):
                row = report(stage, reason, slot, reference)
        if row is not None and deadline_recovered(reason, row["reference"], grace):
            recover(row)

    failures, recoveries = _attempt_conditions(snapshot)
    for (stage, reason), (slot, (started, sequence)) in failures.items():
        report(stage, reason, slot, [_iso(started), sequence])
    for (stage, reason), row in open_rows.items():
        if (row["recovered_at"] is None and (stage, reason) not in failures and
                (stage, reason) not in deadlines and stage in recoveries and
                (_clock(row["reference"][0]), row["reference"][1]) <= recoveries[stage]):
            recover(row)

    state["rows"] = sorted(rows, key=_identity, reverse=True)
    state["observed_at"] = at
    review = {slot: row for slot, row in state["review"].items() if _clock(slot) >= now - WINDOW}
    review_row = review.setdefault(due, {"checks": 0, "incomplete_checks": 0, "observation_gaps": 0,
                                         "opened": 0, "recovered": 0})
    review_row["checks"] += 1
    review_row["incomplete_checks"] += bool(unavailable)
    review_row["observation_gaps"] += bool(previous and now > observation_expires_at(previous))
    for transition, count in transition_counts.items():
        review_row[transition] += count
    state["review"] = review
    return [{key: row[key] for key in FIELDS} for row in state["rows"]]
