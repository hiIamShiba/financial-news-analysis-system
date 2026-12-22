"""Pure correlation of private collector, CI and deployment evidence."""
import json
import re
from datetime import datetime

from src.ingestion.run_report import VN, iter_history_records


def history_key(run_id, attempt=None):
    return str(run_id) if not attempt or int(attempt) == 1 else f"{run_id}:{attempt}"


def parse_iso(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=VN)
        return dt
    except ValueError:
        return None


def parse_history_jsonl(text, include_unidentified=False):
    records = {}
    for item in iter_history_records((text or "").splitlines()):
        if item.get("schema_version") == 2:
            if not item.get("execution_id") or type(item.get("attempt")) is not int or item["attempt"] < 1:
                continue
            if item.get("source") != ("cloud_run" if include_unidentified else "github"):
                continue
            records[history_key(item["execution_id"], item["attempt"])] = item
        elif item.get("schema_version", 1) != 1:
            continue
        elif item.get("run_id") is not None:
            records[str(item["run_id"])] = item
        elif include_unidentified and parse_iso(item.get("started_at")):
            records[f"{item['started_at']}:{len(records)}"] = item
    return records


def ticker_queried(row):
    """Older reports prove a query only when they recorded fetched rows."""
    queried = row.get("queried")
    if type(queried) is bool:
        return queried
    fetched = row.get("fetched_rows")
    return True if type(fetched) is int and fetched > 0 else None


def linked_article_count(totals, collected):
    """A positive association count alone cannot establish a distinct article count."""
    linked = totals.get("linked_articles", collected.get("linked_articles"))
    if linked is None and totals.get("linked_existing", collected.get("linked_existing")) == 0:
        return 0
    return linked


def _extract_legacy_counts(detail_text):
    classified = None
    capped_new = None
    m_scored = re.search(r"([\d,]+) articles classified", detail_text or "")
    if m_scored:
        classified = int(m_scored.group(1).replace(",", ""))
    m_cap = re.search(r"Cap recovery: ([\d,]+) new", detail_text or "")
    if m_cap:
        capped_new = int(m_cap.group(1).replace(",", ""))
    return classified, capped_new


def legacy_revisions(patch):
    """Match records introduced in Git history. Conflicting additions are ambiguous."""
    candidates = {}
    revision = None
    for line in patch.splitlines():
        if re.fullmatch("[0-9a-f]{40}", line):
            revision = line
        elif revision and line.startswith("+{"):
            for key, record in parse_history_jsonl(line[1:]).items():
                if record.get("schema_version", 1) == 1:
                    candidates.setdefault(key, set()).add(revision)
    return {key: next(iter(shas)) for key, shas in candidates.items() if len(shas) == 1}


def legacy_steps(steps, revision=None):
    """Only infer the outcome of the workflow step, never individual report validity."""
    names = {"Collect company news": "collection", "Update sentiment snapshot": "classification",
             "Publish idempotent research": "research", "Save snapshots together": "snapshot"}
    events = {}
    for step in steps:
        stage = next((v for k, v in names.items() if step["name"].startswith(k)), None)
        if not stage:
            continue
        if step["conclusion"] == "failure":
            events[stage] = result("failed", "Workflow step failed")
        elif step["conclusion"] == "success" and stage != "snapshot":
            events[stage] = result("passed", "Workflow step succeeded")
    if revision and "snapshot" not in events:
        events["snapshot"] = result("passed", "Collection record committed", revision=revision)
    return events


def is_preview(item):
    snapshot = item.get("stages", {}).get("snapshot", {})
    return (item["run"].get("preview") or
            (snapshot.get("state") == "skipped" and snapshot.get("reason") == "preview"))


def merge_run_records(runs, history_by_id, ci_runs, extra_by_id=None):
    extra_by_id = extra_by_id or {}
    merged = []
    for run in runs or ():
        rid = str(run["databaseId"])
        key = history_key(rid, run.get("attempt"))
        telemetry = (history_by_id or {}).get(key)
        extra = extra_by_id.get(key, {})
        stages, deploy_run = stage_evidence(run, telemetry, extra, ci_runs)
        deploy_label = {"passed": "Verified", "failed": "Deploy failed", "pending": "Deploying",
                        "running": "Deploying", "skipped": "Skipped"}.get(stages["publication"]["state"], "Unknown")

        duration_s = None
        if run.get("status") == "completed":
            start_dt = parse_iso(extra.get("started_at") or run.get("createdAt"))
            end_dt = parse_iso(extra.get("finished_at") or run.get("updatedAt"))
            if start_dt and end_dt:
                duration_s = max(0.0, (end_dt - start_dt).total_seconds())

        if telemetry:
            totals = telemetry.get("totals", {})
            new_count = totals.get("new_ids")
            linked_count = totals.get("linked_existing")
            classified_count = totals.get("classified")
            capped_count = totals.get("capped_ticker_days")
            anomalies = telemetry.get("anomalies", [])
            warn_count = sum(1 for a in anomalies if a.get("severity") == "warn")
            info_count = sum(1 for a in anomalies if a.get("severity") != "warn")
        else:
            classified_count, legacy_cap = _extract_legacy_counts(extra.get("detail", ""))
            counts = stages["collection"].get("counts", {})
            new_count = counts.get("new_ids")
            linked_count = counts.get("linked_existing")
            capped_count = counts.get("capped_ticker_days", legacy_cap)
            scores = stages["classification"].get("counts", {})
            if "new_scored" in scores:
                classified_count = scores["new_scored"] + scores.get("edited_scored", 0)
            anomalies = []
            warn_count = 0
            info_count = 0

        item = {
            "run": run,
            "stages": stages,
            "run_id": rid,
            "telemetry": telemetry,
            "extra": extra,
            "deploy_run": deploy_run,
            "deploy_label": deploy_label,
            "duration_s": duration_s,
            "new_count": new_count,
            "linked_count": linked_count,
            "classified_count": classified_count,
            "capped_count": capped_count,
            "anomalies": anomalies,
            "warn_count": warn_count,
            "info_count": info_count,
        }
        item["health"] = row_health(item)
        merged.append(item)
    return merged


def cloud_runs(executions, history, scheduler_email, cloud_url):
    runs, matched, details = [], {}, {}
    for execution in executions:
        meta = execution["metadata"]
        rid = meta["name"]
        state = execution.get("status") or {}
        conditions = {c["type"]: c for c in state.get("conditions", [])}
        completed = conditions.get("Completed", {}).get("status")
        started = state.get("startTime") or meta["creationTimestamp"]
        ended = state.get("completionTime")
        creator = meta.get("annotations", {}).get("run.googleapis.com/creator", "")
        containers = execution.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])
        preview = any(var.get("name") == "PUBLISH_MODE" and var.get("value") == "preview"
                      for container in containers for var in container.get("env", []))
        runs.append({
            "preview": preview,
            "databaseId": rid, "createdAt": started, "updatedAt": ended,
            "status": "completed" if completed in ("True", "False") else "in_progress",
            "conclusion": {"True": "success", "False": "failure"}.get(completed),
            "event": "schedule" if creator == scheduler_email else "Cloud Run",
            "url": cloud_url.format(rid=rid),
        })
        details[rid] = {"detail": "\n".join(c["message"] for c in conditions.values() if c.get("message"))}
        attempts = [r["attempt"] for r in history.values()
                    if r.get("source") == "cloud_run" and r.get("execution_id") == rid]
        attempt = max(attempts, default=1)
        runs[-1]["attempt"] = attempt
        key = history_key(rid, attempt)
        if key in history and history[key].get("source", "cloud_run") == "cloud_run":
            matched[key] = history[key]

    # Early production records lack an execution ID. Only use an unambiguous
    # record whose entire collection falls within one completed execution.
    candidates = {}
    for record in history.values():
        if record.get("run_id") is not None or record.get("schema_version") == 2:
            continue
        start, end = parse_iso(record.get("started_at")), parse_iso(record.get("finished_at"))
        if not start or not end or end < start:
            continue
        owners = [r["databaseId"] for r in runs if r["updatedAt"]
                  and parse_iso(r["createdAt"]) <= start <= end <= parse_iso(r["updatedAt"])]
        if len(owners) == 1:
            candidates.setdefault(owners[0], []).append(record)
    for rid, records in candidates.items():
        if len(records) == 1 and rid not in matched and not any(r.get("execution_id") == rid for r in matched.values()):
            matched[rid] = records[0]
            details[rid]["inferred"] = True
    return runs, matched, details


STAGES = ("collection", "classification", "research", "snapshot", "checks", "publication")


def _normalize_attempt(attempt):
    if isinstance(attempt, str) and attempt.isdecimal() and len(attempt) < 10:
        attempt = int(attempt)
    return attempt if type(attempt) is int and attempt >= 1 else None


def events_by_attempt(log, run_id):
    """Group valid stage events for one execution without mixing retries."""
    attempts = {}
    for line in log.splitlines():
        _, marker, payload = line.partition("MONITOR_STAGE ")
        if not marker:
            continue
        try:
            event = json.loads(payload)
        except ValueError:
            continue
        if (not isinstance(event, dict) or event.get("stage") not in STAGES
                or not isinstance(event.get("reason"), str) or not event["reason"]):
            continue
        if str(event.get("execution_id")) != str(run_id):
            continue
        attempt = _normalize_attempt(event.get("attempt"))
        if attempt is None:
            continue
        if event.get("state") in ("passed", "skipped", "failed", "unknown", "running"):
            attempts.setdefault(attempt, {})[event["stage"]] = event
    return attempts


def stage_events(log, run_id, attempt=1):
    """Return stage events for a single valid execution attempt."""
    attempt = _normalize_attempt(attempt)
    if attempt is None:
        return {}
    return events_by_attempt(log, run_id).get(attempt, {})


def match_deploy_run(revision, ci_runs):
    if not revision or not re.fullmatch("[0-9a-f]{40}", revision):
        return None
    matching = [ci for ci in ci_runs if ci.get("headSha") == revision
                and ci.get("event") in ("push", "workflow_dispatch")]
    return max(matching, key=lambda ci: (ci.get("createdAt", ""), ci.get("attempt", 1)), default=None)


def result(state, reason, **fields):
    return dict(state=state, reason=reason, **fields)


def needs_publication_check(item):
    """A pushed revision blocked by failed checks can still pass on a CI retry."""
    stages = item["stages"]
    return stages["snapshot"]["state"] == "passed" and stages["publication"]["state"] != "passed"


def check_publication(ci):
    """Workflow success alone cannot prove that production served the tested files."""
    unknown = result("unknown", "Missing workflow evidence")
    if not ci:
        return unknown, unknown
    jobs = {j["name"]: j for j in ci.get("jobs", [])}
    checks = [jobs.get(name, {}).get("conclusion") for name in ("offline-checks", "public-replay")]
    publish = jobs.get("publish", {})
    verify = next((s for s in publish.get("steps", []) if s["name"] == "Verify production files"), {})
    if any(c in ("failure", "timed_out", "cancelled") for c in checks):
        return result("failed", "Required checks failed"), result("skipped", "Blocked by checks")
    if ci["status"] != "completed":
        pending = result("pending", "Workflow in progress")
        if checks == ["success", "success"]:
            return result("passed", "Required checks passed"), result("running", "Awaiting production verification")
        return pending, pending
    if ci.get("conclusion") != "success" or verify.get("conclusion") == "failure":
        if checks == ["success", "success"]:
            return result("passed", "Required checks passed"), result("failed", "Publication failed")
        return result("failed", "Workflow unsuccessful"), unknown
    if checks != ["success", "success"]:
        return unknown, unknown
    checked = result("passed", "Required checks passed")
    if (publish.get("conclusion") == "success" and verify.get("conclusion") == "success"
            and parse_iso(verify.get("completedAt"))):
        return checked, result("passed", "Production files verified", finished_at=verify["completedAt"])
    return checked, result("unknown", "Production verification unavailable")


def stage_evidence(run, telemetry, extra, ci_runs):
    events = extra.get("events", {})
    active = run.get("status") != "completed"
    stages = {}
    for name in STAGES[:4]:
        stages[name] = events.get(name) or result("pending" if active else "unknown",
                                                  f"{name.capitalize()} evidence unavailable")
    if not telemetry and stages["collection"]["state"] == "passed":
        # A failed run can have valid collection evidence without a Git commit.
        if not (stages["collection"].get("window") and stages["collection"].get("counts")):
            stages["collection"] = result("unknown", "No matching collection record")
    if telemetry:
        if (stages["collection"]["state"] == "unknown" and telemetry.get("window")
                and telemetry.get("by_ticker") and telemetry.get("totals", {}).get("archive_ids") is not None):
            stages["collection"] = result("passed", "Collection report available",
                                           finished_at=telemetry.get("collection_finished_at"))
        classification = telemetry.get("classification", {})
        if classification.get("state") == "failed" or stages["classification"]["state"] == "unknown":
            if classification.get("state"):
                counts = {key: classification[key] for key in
                          ("new_scored", "edited_scored", "invalid_predictions", "ids_match")
                          if key in classification}
                stages["classification"] = dict(classification, counts=classification.get("counts", counts))
    snapshot = stages["snapshot"]
    ci = match_deploy_run(snapshot.get("revision"), ci_runs)
    if snapshot["state"] == "skipped" and snapshot["reason"] == "preview":
        for name in STAGES[-2:]:
            stages[name] = result("skipped", "Preview only")
    elif events.get("checks", {}).get("state") == "failed":
        stages["checks"] = events["checks"]
        stages["publication"] = result("skipped", "Blocked by checks")
    elif snapshot["state"] == "skipped" and snapshot["reason"] == "snapshot_unchanged":
        for name in STAGES[-2:]:
            stages[name] = result("skipped", "No publishable change")
    elif active and not ci:
        for name in STAGES[-2:]:
            stages[name] = result("pending", "Waiting for snapshot")
    else:
        stages["checks"], stages["publication"] = check_publication(ci)
    if not active and run.get("conclusion") not in (None, "success") and not any(s["state"] == "failed" for s in stages.values()):
        # The provider may know only that the process failed, not the failing step.
        stages["execution"] = result("failed", "Collector execution failed")
    elif not active and not run.get("conclusion"):
        stages["snapshot"] = result("unknown", "Execution outcome unavailable")
    blocked = None
    for name in STAGES:
        if blocked and stages[name]["state"] in ("pending", "unknown"):
            stages[name] = result("skipped", f"Blocked by {blocked}")
        if stages[name]["state"] == "failed" and not blocked:
            blocked = name
    return stages, ci


def row_health(item):
    states = {s["state"] for s in item["stages"].values()}
    if "failed" in states:
        return "failed"
    if "unknown" in states:
        return "unknown"
    if states.intersection(("running", "pending")):
        return "running"
    if item["warn_count"] or item["stages"]["research"].get("reason") in (
            "research_provider_warning", "research_invalid_reports"):
        return "warn"
    return "ok"


def collection_time(item):
    telemetry = item.get("telemetry") or {}
    return telemetry.get("collection_finished_at") or telemetry.get("finished_at")


def newest_verified(*baselines):
    """Keep a complete publication and its most recent verified no-change chain."""
    candidates = []
    for record in baselines:
        if not isinstance(record, dict) or not record.get("revision"):
            continue
        published = parse_iso(record.get("published_at"))
        collected = parse_iso(record.get("collection_finished_at"))
        if not published or not collected:
            continue
        candidate = dict(record)
        checked = parse_iso(record.get("unchanged_checked_at"))
        if not checked or checked < collected:
            candidate.pop("unchanged_checked_at", None)
            candidate.pop("equivalent_revision", None)
            checked = collected
        if not isinstance(candidate.get("totals"), dict):
            candidate["totals"] = {}
        candidates.append((published, checked, candidate))
    return max(candidates, key=lambda entry: entry[:2])[2] if candidates else {}


def last_verified(merged, baseline=None):
    """A verified unchanged check advances freshness only with a known baseline."""
    verified = newest_verified(baseline)
    dated = [(started, item) for item in merged
             if not is_preview(item) and (started := parse_iso(item["run"].get("createdAt")))]
    for _, item in sorted(dated, key=lambda pair: pair[0]):
        stages = item.get("stages", {})
        pub = stages.get("publication", {})
        tel = item.get("telemetry") or {}
        collected = collection_time(item)
        collected_at = parse_iso(collected)
        if not collected_at:
            continue
        previous = verified.get("unchanged_checked_at") or verified.get("collection_finished_at")
        if previous and collected_at <= parse_iso(previous):
            if collected == previous and pub.get("state") == "passed" and verified.get("revision") == stages["snapshot"].get("revision"):
                verified["totals"] = tel.get("totals", {})
                if tel.get("latest_article_at"):
                    verified["latest_article_at"] = tel["latest_article_at"]
            continue
        if pub.get("state") == "passed" and parse_iso(pub.get("finished_at")) and stages["snapshot"].get("revision"):
            verified = {"collection_finished_at": collected, "published_at": pub["finished_at"],
                        "revision": stages["snapshot"]["revision"], "totals": tel.get("totals", {})}
            if tel.get("latest_article_at"):
                verified["latest_article_at"] = tel["latest_article_at"]
        elif (verified and item["health"] in ("ok", "warn")
              and stages.get("snapshot", {}).get("reason") == "snapshot_unchanged"
              and stages["snapshot"].get("base_revision") == verified.get("equivalent_revision", verified["revision"])):
            verified["unchanged_checked_at"] = collected
            if stages["snapshot"].get("history_revision"):
                verified["equivalent_revision"] = stages["snapshot"]["history_revision"]
    return verified
