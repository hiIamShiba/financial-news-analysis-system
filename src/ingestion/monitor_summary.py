"""Shared health calculation for the desktop and independent observer."""
from src.ingestion import monitor_evidence as evidence
from src.ingestion.monitor_health import (
    REFRESH_DEADLINE, _clock, _instant, evaluate_health, evaluate_scheduler, expected_slots,
)
from src.ingestion.monitor_history import ordered_attempts

CLOUD = "Cloud Run"


def _current_slot_state(data, merged, source, scheduler, now):
    if source != CLOUD or scheduler is None:
        return None
    if isinstance(data.get("current_slot"), dict) and data["current_slot"].get("state"):
        return data["current_slot"]["state"]
    due = scheduler["latest_due_at"]
    scheduled = []
    for item in merged:
        run = item.get("run", {})
        if run.get("event") not in ("schedule", "scheduled"):
            continue
        assigned = _instant((item.get("telemetry") or {}).get("scheduled_at"))
        start = _instant(run.get("executionStartedAt") or run.get("createdAt"))
        slot = assigned or (expected_slots(start)["latest_due_at"] if start is not None else None)
        if slot == due:
            scheduled.append(item)
    if not scheduled:
        return None
    if any(item["run"].get("conclusion") == "success" for item in scheduled):
        return "passed"
    current = scheduled[0]["run"]
    if current.get("status") != "completed":
        return "overdue" if _clock(now) >= due + REFRESH_DEADLINE else "pending"
    return "failed" if current.get("conclusion") else "unknown"


def summarize(data, source, now, request_failed=False):
    merged = [m for m in data.get("merged", []) if not evidence.is_preview(m)]
    latest = merged[0] if merged else {}
    run = latest.get("run", {})
    scheduler = None
    if source == CLOUD:
        scheduler = evaluate_scheduler(
            now, data.get("scheduler"),
            [{"trigger": r["event"], "started_at": r["createdAt"], "scheduled_at": r.get("scheduled_at")}
             for r in data.get("runs", []) if not r.get("preview")],
            executions_observed_at=data.get("executions_observed_at"))
    verified = evidence.last_verified(merged, data.get("last_verified"))
    warnings = []
    if latest.get("warn_count"):
        warnings.append(f"{latest['warn_count']} collection warnings")
    research_reason = (latest.get("stages") or {}).get("research", {}).get("reason")
    if research_reason in ("research_provider_warning", "research_invalid_reports"):
        warnings.append("Research completed with warnings")
    elif latest.get("health") == "warn" and not warnings:
        warnings.append("Research completed with warnings")
    unresolved = False
    stages = latest.get("stages", {})
    if stages.get("snapshot", {}).get("reason") == "snapshot_unchanged":
        confirmed = verified.get("unchanged_checked_at")
        if not confirmed or confirmed != evidence.collection_time(latest):
            stages = dict(stages, publication=evidence.result("unknown", "Unverified no-change baseline"))
    for item in (merged[1:] if latest.get("health") == "failed" else merged):
        if item.get("health") == "failed":
            unresolved = True
            break
        if (item.get("health") in ("ok", "warn") and verified and
                (item.get("stages", {}).get("publication", {}).get("state") == "passed" or
                 (verified.get("unchanged_checked_at") and verified["unchanged_checked_at"] ==
                  evidence.collection_time(item)))):
            break
    summary = evaluate_health(
        now, stages, scheduler=scheduler,
        latest_attempt={"trigger": run.get("event"), "started_at": run.get("createdAt"),
                        "scheduled_at": latest.get("scheduled_at"),
                        "state": run.get("status")},
        last_verified=verified, observed_at=data.get("checked"), request_failed=request_failed,
        unresolved_failure=unresolved, warning_reasons=warnings,
        scheduled_slot_state=_current_slot_state(data, merged, source, scheduler, now))
    if (summary["state"] == "unknown" and latest.get("deploy_label") == "Verified"
            and (latest.get("telemetry") or {}).get("schema_version") == 1 and scheduler
            and scheduler["state"] == "passed" and not request_failed
            and all("evidence unavailable" in reason for reason in summary["reasons"])):
        summary = {"state": "legacy", "reasons": ["Historical run · Partial stage records"]}
    return summary, scheduler, verified


def history_summary(history, now):
    missing = history["unavailable"]
    merged = ordered_attempts(history)
    data = {
        "merged": merged, "checked": history["observed_at"],
        "scheduler": None if "scheduler" in missing else history.get("scheduler"),
        "last_verified": history["last_verified"],
        "executions_observed_at": None if "cloud" in missing else history["sources"]["cloud"],
        "current_slot": history["slots"].get(expected_slots(now)["latest_due_at"].isoformat()),
        "runs": [dict(i["run"], scheduled_at=i.get("scheduled_at"))
                 for i in merged if i["source"] == "cloud_run"],
    }
    summary, scheduler, verified = summarize(data, CLOUD, now)
    if missing:
        if summary["state"] not in ("failed", "stale"):
            summary["state"] = "unknown"
        summary["reasons"].append("Monitoring source unavailable")
    return summary, scheduler, verified
