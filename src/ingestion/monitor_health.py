"""Evaluate scheduler and refresh health from supplied observations."""

from datetime import datetime, time, timedelta, timezone

from src.app.dashboard_market import get_ny_timezone

EXPECTED_CRON = "30 18 * * *"
EXPECTED_ZONE = "America/New_York"
VIETNAM = timezone(timedelta(hours=7), "ICT")
STARTUP_GRACE = timedelta(minutes=15)
REFRESH_DEADLINE = timedelta(minutes=45)
FRESHNESS_LIMIT = timedelta(hours=26)
PIPELINE_STAGES = ("collection", "classification", "research", "snapshot", "checks", "publication")
ACTIVE_STATES = {"running", "pending", "in_progress", "queued"}


def _instant(value):
    if isinstance(value, str):
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(timezone.utc)
    return None


def _clock(now):
    now = _instant(now)
    if now is None:
        raise ValueError("The observation clock requires an offset-aware time")
    return now


def expected_slots(now):
    """Return the latest due slot, the next UTC slot and its Vietnam equivalent."""
    now = _clock(now)
    zone = get_ny_timezone()
    today = now.astimezone(zone).date()
    daily_time = time(18, 30, tzinfo=zone)
    today_slot = datetime.combine(today, daily_time).astimezone(timezone.utc)
    day = timedelta(days=1)
    if now < today_slot:
        latest_due_at = datetime.combine(today - day, daily_time).astimezone(timezone.utc)
        next_due_at = today_slot
    else:
        latest_due_at = today_slot
        next_due_at = datetime.combine(today + day, daily_time).astimezone(timezone.utc)
    return {
        "latest_due_at": latest_due_at,
        "next_due_at": next_due_at,
        "next_due_vietnam": next_due_at.astimezone(VIETNAM),
    }


def observation_expires_at(observed_at):
    """Apply the monitoring cadence and upcoming startup deadline to a check."""
    observed_at = _clock(observed_at)
    local_time = observed_at.astimezone(get_ny_timezone()).time().replace(second=0, microsecond=0)
    # The next scheduled check after 20:00 is 21:00.
    minutes = 30 if time(18, 15) <= local_time < time(20) else 120
    next_deadline = expected_slots(observed_at)["next_due_at"] + STARTUP_GRACE
    return min(observed_at + timedelta(minutes=minutes), next_deadline)


def _is_current(observed_at, now):
    return observed_at is not None and observed_at <= now < observation_expires_at(observed_at)


def _scheduled_start(executions, due_at, observed_at):
    """Use the assigned slot when present, otherwise the scheduler-owned start."""
    starts = []
    incomplete = False
    for execution in executions:
        if execution.get("trigger") not in {"schedule", "scheduled"}:
            continue
        scheduled_at = execution.get("scheduled_at")
        assigned_slot = _instant(scheduled_at)
        if assigned_slot is not None and assigned_slot != due_at:
            continue
        started_at = _instant(execution.get("started_at"))
        if started_at is None or started_at > observed_at:
            incomplete = True
        elif started_at >= due_at:
            if scheduled_at is None or assigned_slot is not None:
                starts.append(started_at)
            else:
                incomplete = True
    return min(starts, default=None), incomplete


def evaluate_scheduler(now, scheduler=None, executions=None, *, executions_observed_at=None):
    """Reconcile a scheduler check with a separately observed execution listing.

    A successful empty execution listing can establish a miss. An unavailable
    listing is represented by None. Times may be aware datetimes or ISO strings.
    """
    now = _clock(now)
    slots = expected_slots(now)
    due_at = slots["latest_due_at"]
    startup_deadline = due_at + STARTUP_GRACE
    scheduler = scheduler or {}
    checked_at = _instant(scheduler.get("observed_at"))
    execution_checked_at = _instant(executions_observed_at)
    scheduler_current = not scheduler.get("read_failed") and _is_current(checked_at, now)
    executions_current = executions is not None and _is_current(execution_checked_at, now)
    scheduler_state = str(scheduler.get("state") or "").lower()
    cron = " ".join(str(scheduler.get("schedule") or "").split())
    zone = scheduler.get("time_zone")
    enabled = scheduler_state in {"active", "enabled"}
    paused = scheduler_state in {"paused", "disabled", "disabled_manually", "disabled_inactivity"}
    configuration_known = scheduler_current and enabled and bool(cron and zone)
    schedule_mismatch = scheduler_current and bool(
        (cron and cron != EXPECTED_CRON) or (zone and zone != EXPECTED_ZONE)
    )
    started_at, incomplete = None, False
    if executions_current:
        started_at, incomplete = _scheduled_start(executions, due_at, execution_checked_at)
    attempted_at = _instant(scheduler.get("last_attempt_at"))
    invocation_failed = scheduler_current and scheduler.get("invocation_failed") is True
    configuration_failed = scheduler_current and scheduler_state == "update_failed"
    confirmed_failure = scheduler_current and (paused or configuration_failed or invocation_failed)

    # An execution read before the startup deadline cannot establish that it was missed.
    no_start = executions_current and started_at is None and not incomplete
    missed = no_start and execution_checked_at >= startup_deadline
    awaiting_start = configuration_known and no_start and now < startup_deadline
    late = started_at is not None and started_at >= startup_deadline and not incomplete
    evidence_available = configuration_known and (started_at is not None or missed or awaiting_start)
    if paused and scheduler_current:
        state, reason = "failed", "Scheduler is paused"
    elif configuration_failed:
        state, reason = "failed", "Scheduler configuration update failed"
    elif invocation_failed:
        state, reason = "failed", "Scheduler invocation failed"
    elif schedule_mismatch:
        state, reason = "unknown", "Scheduler schedule or time zone differs from the expected cadence"
    elif not configuration_known:
        state, reason = "unknown", "Current scheduler configuration is unavailable"
    elif missed:
        state, reason = "unknown", "Scheduled start was missed"
    elif started_at is not None:
        state, reason = "passed", "Scheduled invocation succeeded"
    elif awaiting_start:
        state, reason = "pending", "Awaiting scheduled start"
    else:
        state, reason = "unknown", "Current scheduled execution evidence is unavailable"

    if started_at is not None:
        slot_state = "running"
    elif missed:
        slot_state = "missed"
    elif awaiting_start:
        slot_state = "pending"
    else:
        slot_state = "unknown"
    return {
        **slots,
        "state": state,
        "reason": reason,
        "slot_state": slot_state,
        "scheduler_state": scheduler.get("state"),
        "observed_at": checked_at,
        "last_attempt_at": attempted_at,
        "next_invocation_at": _instant(scheduler.get("next_invocation_at")),
        "started_at": started_at,
        "missed": missed,
        "late": late,
        "awaiting_start": awaiting_start,
        "confirmed_failure": confirmed_failure,
        "schedule_mismatch": schedule_mismatch,
        "evidence_available": evidence_available,
        "evidence_reason": ("Current scheduler configuration is unavailable" if not configuration_known
                            else "Current scheduled execution evidence is unavailable"),
    }


def evaluate_health(now, stages, *, scheduler=None, latest_attempt=None, last_verified=None,
                    observed_at=None, expires_at=None, snapshot_valid=True, request_failed=False,
                    unresolved_failure=False, warning_reasons=(), scheduled_slot_state=None):
    """Apply the health priority rules and retain each applicable reason.

    The scheduler value is the result of evaluate_scheduler. A manual history
    view can omit it. Last verified times must describe verified evidence.
    """
    now = _clock(now)
    observed_at = _instant(observed_at)
    expiry = _instant(expires_at) if expires_at is not None else (
        observation_expires_at(observed_at) if observed_at is not None else None
    )
    snapshot_issues = []
    if request_failed:
        snapshot_issues.append("Latest monitoring request failed")
    if not snapshot_valid or observed_at is None or expiry is None or observed_at > now or expiry <= observed_at:
        snapshot_issues.append("Monitoring snapshot is missing or invalid")
    elif now >= expiry:
        snapshot_issues.append("Monitoring snapshot has expired")

    latest_attempt = latest_attempt or {}
    last_verified = last_verified or {}
    failed, stale, unknown, running, degraded = [], [], [], [], []
    stage_states = []
    for name in PIPELINE_STAGES:
        stage = stages.get(name) or {}
        state = stage.get("state")
        reason = stage.get("reason")
        stage_states.append(state)
        if state == "failed":
            failed.append(reason or f"{name.capitalize()} failed")
        elif state in ACTIVE_STATES:
            running.append(reason or f"{name.capitalize()} is {state}")
        elif state not in {"passed", "skipped"} or (state == "skipped" and not reason):
            unknown.append(reason or f"{name.capitalize()} evidence is unavailable")

    execution = stages.get("execution") or {}
    if execution.get("state") == "failed":
        failed.append(execution.get("reason") or "Collector execution failed")
    if unresolved_failure:
        failed.append("A previous refresh failed and recovery has not been verified")
    if scheduler is not None:
        if scheduler.get("confirmed_failure"):
            failed.append(scheduler["reason"])
        if scheduler.get("missed") or scheduled_slot_state == "missed":
            stale.append("Scheduled start was missed")
        elif scheduled_slot_state == "overdue":
            stale.append("Refresh exceeded its 45-minute deadline")
        if not scheduler.get("evidence_available") and not scheduler.get("confirmed_failure"):
            unknown.append(scheduler.get("evidence_reason") or scheduler["reason"])
        elif scheduled_slot_state == "unknown" and not scheduler.get("confirmed_failure"):
            unknown.append("Execution outcome unavailable")
        if scheduler.get("awaiting_start"):
            running.append("Awaiting scheduled start")
        elif scheduled_slot_state == "pending":
            running.append("Refresh is active")
        if scheduler.get("schedule_mismatch"):
            degraded.append("Scheduler schedule or time zone differs from the expected cadence")
        if scheduler.get("late"):
            degraded.append("Scheduled refresh started late")

    attempt_active = any(state in ACTIVE_STATES for state in stage_states) or (
        latest_attempt.get("state") in ACTIVE_STATES
    )
    if attempt_active:
        if not running:
            running.append("Refresh is active")
        deadline_start = _instant(latest_attempt.get("scheduled_at"))
        if deadline_start is None:
            started_at = _instant(latest_attempt.get("started_at"))
            if latest_attempt.get("trigger") in {"schedule", "scheduled"} and started_at is not None:
                deadline_start = expected_slots(started_at)["latest_due_at"]
            else:
                deadline_start = started_at
        if deadline_start is not None and now >= deadline_start + REFRESH_DEADLINE:
            stale.append("Refresh exceeded its 45-minute deadline")

    collected_at = _instant(last_verified.get("collection_finished_at"))
    unchanged_at = _instant(last_verified.get("unchanged_checked_at"))
    if collected_at is not None and collected_at <= now:
        freshness_at = collected_at
        if unchanged_at is not None and collected_at <= unchanged_at <= now:
            freshness_at = unchanged_at
        if now - freshness_at > FRESHNESS_LIMIT:
            stale.append("Verified data is more than 26 hours old")
    elif not attempt_active:
        unknown.append("No verified publication baseline is available")

    degraded.extend(warning_reasons)
    groups = (("unknown", snapshot_issues), ("failed", failed), ("stale", stale),
              ("unknown", unknown), ("running", running), ("degraded", degraded))
    state = next((state for state, reasons in groups if reasons), "operational")
    reasons = list(dict.fromkeys(reason for _, group in groups for reason in group))
    return {"state": state, "reasons": reasons}
