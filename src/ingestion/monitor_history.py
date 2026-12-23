"""Private observer state. Never serialize this object to a public location."""
from copy import deepcopy
from datetime import datetime, time, timedelta, timezone

from src.app.dashboard_market import get_ny_timezone
from src.ingestion import monitor_evidence as evidence
from src.ingestion.monitor_health import (
    REFRESH_DEADLINE, STARTUP_GRACE, _clock, _instant, expected_slots,
)

SOURCES = ("scheduler", "cloud", "github", "reports", "logs", "ci")
DAY = timedelta(days=1)


def ordered_attempts(history):
    return sorted(history["attempts"].values(), key=lambda item: (
        _clock(item["run"]["createdAt"]), item["sequence"]), reverse=True)


def _combine(old, item, ci_runs):
    """Rebuild the attempt with prior stage events and exact-revision CI evidence."""
    run = dict(item["run"])
    if old and old["run"]["status"] == "completed" and run["status"] != "completed":
        run = old["run"]
    key = evidence.history_key(run["databaseId"], run["attempt"])
    telemetry = item.get("telemetry") or old.get("telemetry")
    if telemetry:
        telemetry = {k: v for k, v in telemetry.items() if k not in ("notable_headlines", "top_publishers")}
    prior = old.get("extra", {})
    extra = {k: v for k, v in {**prior, **item.get("extra", {})}.items()
             if k in ("inferred", "started_at", "finished_at", "completed_fetched",
                      "legacy", "pushed_revision", "push_checked")}
    events = dict(prior.get("events", {}))
    for name, event in item.get("extra", {}).get("events", {}).items():
        if name not in events or events[name]["state"] in ("running", "unknown", "pending"):
            events[name] = event
    extra["events"] = events
    revision = events.get("snapshot", {}).get("revision")
    matches = [ci for ci in [*ci_runs, item.get("deploy_run"), old.get("deploy_run")] if ci]
    ci = evidence.match_deploy_run(revision, matches)
    cached = old.get("deploy_run")
    if ci and cached and ci["databaseId"] == cached["databaseId"] and ci["attempt"] == cached["attempt"]:
        if cached["status"] == "completed" and (ci["status"] != "completed" or not ci.get("jobs")):
            ci = cached
    return evidence.merge_run_records([run], {key: telemetry}, [ci] if ci else [], {key: extra})[0]


CLOCK_SKEW_TOLERANCE = timedelta(seconds=60)


def _clamp_skew(ts, now):
    if now < ts <= now + CLOCK_SKEW_TOLERANCE:
        return now
    return ts


def _record_attempt(history, source, item, ci_runs, now):
    run = item["run"]
    if evidence.is_preview(item):
        return
    started = _clamp_skew(_clock(run["createdAt"]), now)
    if started > now or not run["databaseId"] or type(run.get("attempt")) is not int or run["attempt"] < 1:
        raise ValueError("Invalid execution identity or start")
    if _instant(run.get("updatedAt")):
        ended = _clamp_skew(_clock(run["updatedAt"]), now)
        if not started <= ended <= now:
            raise ValueError("Invalid execution end")
        if ended == now and _clock(run["updatedAt"]) > now:
            run = {**run, "updatedAt": now.isoformat()}
    if _clock(run["createdAt"]) > now:
        run = {**run, "createdAt": started.isoformat()}
    if run is not item["run"]:
        item = {**item, "run": run}
    key = f"{source}:{run['databaseId']}:{run['attempt']}"
    old = history["attempts"].get(key, {})
    merged = _combine(old, item, ci_runs)
    if not old:
        history["sequence"] += 1
    merged.update(source=source, sequence=old.get("sequence", history["sequence"]),
                  invoked_at=old.get("invoked_at") or item.get("invoked_at"))
    slot = _slot_time(merged)
    merged["scheduled_at"] = slot.isoformat() if slot else None
    if source == "github" and run["attempt"] == 1:
        merged["invoked_at"] = run["createdAt"]
    history["attempts"][key] = merged


def _slot_time(item):
    run = item["run"]
    if item["source"] != "cloud_run" or run["event"] not in ("schedule", "scheduled"):
        return None
    assigned = (item.get("telemetry") or {}).get("scheduled_at")
    start = run.get("executionStartedAt") or run["createdAt"]
    return _clock(assigned) if assigned else expected_slots(start)["latest_due_at"]


def _slots(history, observation, now, first_day):
    due = expected_slots(now)["latest_due_at"]
    zone = get_ny_timezone()
    by_due = {}
    for item in ordered_attempts(history):
        slot = _slot_time(item)
        if slot is not None:
            by_due.setdefault(slot, []).append(item)
    prior = history["slots"]
    earliest = min([due, *by_due, *map(_clock, prior)])
    day = max(first_day, earliest.astimezone(zone).date())
    slots = {}
    while day <= due.astimezone(zone).date():
        instant = datetime.combine(day, time(18, 30), zone).astimezone(timezone.utc)
        key = instant.isoformat()
        row = prior.get(key, {"state": "unknown", "overdue": False, "schedule_version": 1})
        slots[key] = row
        day += DAY
        items = by_due.get(instant, [])
        if instant == due:
            scheduler = observation.get("scheduler")
            if scheduler:
                row["scheduler_state"] = scheduler.get("state")
                row["observed_at"] = scheduler["observed_at"]
                invoked = _instant(scheduler.get("last_attempt_at"))
                if invoked and instant <= invoked <= now:
                    row["invoked_at"] = invoked.isoformat()
                    row["invocation_failed"] = scheduler.get("invocation_failed")
            if not items and observation.get("cloud") is not None:
                checked = _clock(observation.get("executions_observed_at") or now)
                if checked >= instant + STARTUP_GRACE:
                    row["state"] = "missed"
                elif instant <= checked <= now:
                    row["state"] = "pending"
            if not items and row.get("invocation_failed"):
                row["state"] = "failed"
        if not items:
            if row["state"] == "pending" and now >= instant + STARTUP_GRACE:
                row["state"] = "unknown"
            continue
        # Do not assign one invocation to multiple executions.
        invoked = _instant(row.get("invoked_at"))
        if len({i["run_id"] for i in items}) == 1 and invoked:
            for item in items:
                if invoked <= _clock(item["run"]["createdAt"]):
                    item["invoked_at"] = row["invoked_at"]
        successful = [item for item in items if item["run"].get("conclusion") == "success"]
        current = successful[-1] if successful else items[0]
        run = current["run"]
        deadline = instant + REFRESH_DEADLINE
        finish = _instant(run.get("executionFinishedAt") or run.get("updatedAt"))
        row["late"] = _clock(run.get("executionStartedAt") or run["createdAt"]) >= instant + STARTUP_GRACE
        if run["status"] == "completed":
            row["state"] = "passed" if successful else ("failed" if run.get("conclusion") else "unknown")
            row["overdue"] |= bool(finish and finish > deadline)
        elif now < deadline:
            row["state"] = "pending"
        elif any(r["run"]["databaseId"] == run["databaseId"] and
                 r["run"]["attempt"] == run["attempt"] for r in observation.get("cloud") or []):
            row.update(state="overdue", overdue=True)
        elif row["state"] != "overdue":
            row["state"] = "unknown"
    history["slots"] = slots


def reconcile(previous, observation, now):
    """Fold a read into a versioned ledger, preserving unavailable sources and late results."""
    now = _clock(now)
    if previous is not None:
        if previous.get("schema_version") != 1:
            raise ValueError("Unsupported private history")
        if _clock(previous["observed_at"]) >= now:
            return previous
    history = deepcopy(previous) if previous else {
        "schema_version": 1, "sources": {}, "slots": {}, "attempts": {}, "sequence": 0,
    }
    history["observed_at"] = now.isoformat()
    history["unavailable"] = []
    for name in SOURCES:
        value = observation.get(name)
        if value is None or value is False:
            history["unavailable"].append(name)
            continue
        at = now
        if name == "scheduler":
            at = _clock(value["observed_at"])
        elif name == "cloud":
            at = _clock(observation.get("executions_observed_at") or now)
        if at > now or (name in history["sources"] and at < _clock(history["sources"][name])):
            raise ValueError("Out-of-order source observation")
        history["sources"][name] = at.isoformat()
    if observation.get("scheduler"):
        history["scheduler"] = observation["scheduler"]
    ci_runs = observation.get("ci_runs") or []
    # Revisit unverified publications even after an execution leaves the provider listing.
    for item in list(history["attempts"].values()):
        if evidence.needs_publication_check(item):
            _record_attempt(history, item["source"], item, ci_runs, now)
    first_day = now.astimezone(get_ny_timezone()).date() - 90 * DAY
    incoming = [(source, item) for name, source in (("cloud", "cloud_run"), ("github", "github"))
                for item in observation.get(name) or []]
    for source, item in sorted(incoming, key=lambda pair: (
            _clock(pair[1]["run"]["createdAt"]), pair[1]["run"]["attempt"])):
        _record_attempt(history, source, item, ci_runs, now)
    _slots(history, observation, now, first_day)
    ordered = ordered_attempts(history)
    history["last_verified"] = evidence.last_verified(ordered, history.get("last_verified"))
    # Keep one complete successful publication before the rolling window.
    preceding = next((i for i in ordered if _clock(i["run"]["createdAt"]).astimezone(
        get_ny_timezone()).date() < first_day and evidence.last_verified([i])), None)
    history["attempts"] = {k: i for k, i in history["attempts"].items() if i is preceding or
                           _clock(i["run"]["createdAt"]).astimezone(get_ny_timezone()).date() >= first_day}
    return history
