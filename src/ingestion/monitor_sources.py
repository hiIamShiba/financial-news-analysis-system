"""Read collector and CI evidence for the desktop and independent observer."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from src.ingestion import monitor_evidence as evidence
from src.ingestion.monitor_evidence import VN, history_key, merge_run_records, parse_history_jsonl, parse_iso

REPO = "hiIamShiba/financial-news-analysis-system"
WORKFLOW = "collect-news.yml"
CI_WORKFLOW = "ci.yml"
ROOT = Path(__file__).resolve().parents[2]
HISTORY_PATH = "data/raw/collection_runs.jsonl"
LOCAL_HISTORY = ROOT / HISTORY_PATH
FIELDS = "databaseId,event,status,conclusion,createdAt,updatedAt,url,attempt"
CLOUD = "Cloud Run"
GITHUB = "GitHub Actions"
PROJECT = "deft-observer-517316-u7"
REGION = "us-central1"
JOB = "news-collector"
CLOUD_URL = f"https://console.cloud.google.com/run/jobs/details/{REGION}/{JOB}/executions?project={PROJECT}"
MARKER_FILTER = "(textPayload:HEAD OR textPayload:MONITOR_STAGE)"


def gh(*args, timeout=45):
    executable = shutil.which("gh") or str(Path(os.environ.get("ProgramFiles", "")) / "GitHub CLI" / "gh.exe")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(
        [executable, *args],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=flags,
        env={**os.environ, "GH_PROMPT_DISABLED": "1"},
    )
    if result.returncode:
        lines = result.stderr.strip().splitlines()
        raise RuntimeError(lines[-1] if lines else "GitHub query failed")
    return result.stdout


def parse_results(log):
    archive = re.findall(
        r"(?:Collected through [\d-]+; (\d+) total IDs|Classified \d+ articles; (\d+) IDs in the processed snapshot)",
        log,
    )
    scored = re.findall(r"Classified (\d+) articles;", log)
    recoveries = re.findall(r"recovered (\d+) new IDs and (\d+) existing articles", log)
    lines = []
    if archive:
        lines.append(f"{int(next(x for x in archive[-1] if x)):,} articles in archive")
    if scored:
        lines.append(f"{int(scored[-1]):,} articles classified")
    if recoveries:
        added, linked = map(sum, zip(*[(int(a), int(b)) for a, b in recoveries]))
        lines.append(f"Cap recovery: {added:,} new articles · {linked:,} existing links")
    return "\n".join(lines) or "No collection totals reported."


def _remote_reports():
    return gh("api", f"repos/{REPO}/contents/{HISTORY_PATH}",
              "-H", "Accept: application/vnd.github.raw")


def _fetch_remote_history(include_unidentified=False):
    try:
        records = parse_history_jsonl(_remote_reports(), include_unidentified)
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        records = {}
    if LOCAL_HISTORY.exists():
        try:
            local_records = parse_history_jsonl(LOCAL_HISTORY.read_text(encoding="utf-8"), include_unidentified)
            for rid, item in local_records.items():
                records.setdefault(rid, item)
        except OSError:
            pass
    return records


def _workflow_attempt(run, fields):
    return json.loads(gh("run", "view", str(run["databaseId"]), "--repo", REPO,
                         "--attempt", str(run["attempt"]), "--json", fields))


def _job_details(data):
    jobs = data.get("jobs", [])
    if not isinstance(jobs, list):
        raise ValueError("Invalid workflow jobs")
    steps = [{"job": job["name"], "name": step["name"], "status": step.get("status"),
              "conclusion": step.get("conclusion")} for job in jobs for step in job.get("steps", [])]
    return {"steps": steps, "failed_steps": [s["name"] for s in steps if s["conclusion"] == "failure"],
            "started_at": min((j["startedAt"] for j in jobs if j.get("startedAt")), default=None),
            "finished_at": max((j["completedAt"] for j in jobs if j.get("completedAt")), default=None)}


def _legacy_revisions():
    try:
        # A shallow checkout's boundary would otherwise appear to introduce
        # every existing report in one unrelated commit.
        patch = subprocess.check_output(
            ["git", "log", "origin/main", "--min-parents=1", "--format=%H", "--unified=0", "--", HISTORY_PATH],
            cwd=ROOT, text=True, encoding="utf-8", stderr=subprocess.DEVNULL, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return evidence.legacy_revisions(patch)
    except (OSError, subprocess.SubprocessError):
        return {}


def gcloud(*args):
    sdk = shutil.which("gcloud") or str(Path(os.environ.get("ProgramFiles(x86)", "")) /
                                        "Google/Cloud SDK/google-cloud-sdk/bin/gcloud.cmd")
    result = subprocess.run([sdk, *args, f"--project={PROJECT}", "--quiet"],
                            capture_output=True, encoding="utf-8", errors="replace", timeout=45,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Cloud Run query failed")
    return result.stdout


QUERY_ERRORS = (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired)


def cloud_runs(executions, history):
    return evidence.cloud_runs(executions, history, f"news-scheduler@{PROJECT}.iam.gserviceaccount.com",
                               f"https://console.cloud.google.com/run/jobs/executions/details/{REGION}/{{rid}}?project={PROJECT}")


def scheduler_status():
    try:
        raw = json.loads(gcloud("scheduler", "jobs", "describe", "news-daily-1830",
                                f"--location={REGION}", "--format=json"))
        if (not isinstance(raw, dict) or not all(isinstance(raw.get(key), str) and raw[key]
                                                 for key in ("state", "schedule", "timeZone"))
                or (raw.get("status") is not None and not isinstance(raw["status"], dict))):
            return None
    except QUERY_ERRORS:
        return None
    last = raw.get("lastAttemptTime")
    return {
        "state": raw.get("state"), "schedule": raw.get("schedule"), "time_zone": raw.get("timeZone"),
        "last_attempt_at": last, "next_invocation_at": raw.get("scheduleTime"),
        "invocation_failed": bool((raw.get("status") or {}).get("code")) if last else None,
        "observed_at": datetime.now(VN).isoformat(),
    }


def _workflow_list(workflow, limit, fields=FIELDS, *filters):
    runs = json.loads(gh("run", "list", "--repo", REPO, "--workflow", workflow,
                         "--branch", "main", "--limit", str(limit), "--json", fields, *filters))
    if not isinstance(runs, list) or not all(isinstance(run, dict) and run.get("databaseId")
                                             and type(run.get("attempt")) is int and run["attempt"] >= 1
                                             for run in runs):
        raise ValueError("Invalid workflow list")
    return runs


def _collector_workflows():
    runs = _workflow_list(WORKFLOW, 100, FIELDS + ",startedAt", "--all")
    if not all(parse_iso(run.get("createdAt")) and isinstance(run.get("status"), str) for run in runs):
        raise ValueError("Invalid collection workflow time or status")
    return runs


def _ci_details(ci, old):
    if (old.get("jobs") and ci.get("status") == "completed"
            and (old["databaseId"], old["attempt"], old.get("updatedAt")) ==
            (ci["databaseId"], ci["attempt"], ci.get("updatedAt"))):
        return dict(ci, jobs=old["jobs"]), True
    if ci.get("status") not in ("completed", "in_progress"):
        return ci, True
    attempt = _available(_workflow_attempt, ci, "jobs,headSha,attempt")
    if (not isinstance(attempt, dict) or attempt.get("headSha") != ci["headSha"]
            or attempt.get("attempt") != ci["attempt"] or not isinstance(attempt.get("jobs"), list)):
        return ci, False
    return dict(ci, jobs=attempt["jobs"]), True


def _deployments(details, previous):
    revisions = {extra.get("events", {}).get("snapshot", {}).get("revision") for extra in details.values()}
    if not any(revisions):
        return []
    try:
        runs = _workflow_list(CI_WORKFLOW, 60, FIELDS + ",headSha")
    except QUERY_ERRORS:
        return []
    cached = {(ci["databaseId"], ci.get("attempt")): ci for ci in (previous or {}).get("ci_runs", [])}

    def lookup(rev):
        ci = evidence.match_deploy_run(rev, runs)
        if not ci:
            return None
        old = cached.get((ci["databaseId"], ci["attempt"]), {})
        return _ci_details(ci, old)[0]

    with ThreadPoolExecutor(max_workers=4) as pool:
        return [ci for ci in pool.map(lookup, revisions) if ci]


def _cloud_log_entries(query, freshness="30d", limit=300):
    entries = json.loads(gcloud("logging", "read",
                                f"resource.labels.job_name={JOB} AND (logName:stdout OR logName:stderr) AND {query}",
                                f"--freshness={freshness}", f"--limit={limit}", "--format=json"))
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise ValueError("Invalid Cloud Logging results")
    return entries


def _pushed_revision(log, known="", *, exclusive=True):
    pushes = re.findall(r"\.\.([0-9a-f]{7,40})\s+HEAD -> main", log)
    if not pushes or (exclusive and len(set(pushes)) != 1):
        return None
    short = pushes[0]
    revision = known or ""
    if not revision.startswith(short):
        revision = gh("api", f"repos/{REPO}/commits/{short}", "--jq", ".sha").strip()
    return revision if revision.startswith(short) and re.fullmatch("[0-9a-f]{40}", revision) else None


def _cloud_details(details, previous, runs):
    known = {item["run_id"]: item["stages"]["snapshot"].get("revision")
             for item in (previous or {}).get("merged", []) if "stages" in item}
    # Give stage evidence its own quota so a noisy error stream cannot evict it.
    for query in (MARKER_FILTER, f"(textPayload:invalid_reports OR severity=ERROR) AND NOT {MARKER_FILTER}"):
        try:
            entries = _cloud_log_entries(query)
        except QUERY_ERRORS as exc:
            for extra in details.values():
                extra["detail"] += f"\nCloud Logging unavailable: {exc}"
            continue
        for entry in reversed(entries):
            rid = entry.get("labels", {}).get("run.googleapis.com/execution_name")
            line = entry.get("textPayload", "").strip()
            if rid in details and line:
                details[rid]["detail"] += "\n" + line
    for run in runs:
        rid = run["databaseId"]
        extra = details[rid]
        attempts = evidence.events_by_attempt(extra["detail"], rid)
        run["attempt"] = max(run["attempt"], max(attempts, default=1))
        events = attempts.get(run["attempt"], {})
        if run["attempt"] > 1:
            extra.pop("inferred", None)
        extra["events"] = events
        # Legacy pushes logged only a short SHA. Resolve it in this repository before matching CI.
        if attempts or run["attempt"] > 1:
            continue
        try:
            revision = _pushed_revision(extra["detail"], known.get(rid), exclusive=False)
        except QUERY_ERRORS:
            continue
        if revision:
            events["snapshot"] = evidence.result("passed", "Legacy push resolved", revision=revision)


def _cloud_executions(limit):
    executions = json.loads(gcloud("run", "jobs", "executions", "list", f"--job={JOB}",
                                    f"--region={REGION}", f"--limit={limit}", "--format=json"))
    if not isinstance(executions, list) or not all(isinstance(run, dict) and isinstance(run.get("metadata"), dict)
                                                   and run["metadata"].get("name")
                                                   and parse_iso(run["metadata"].get("creationTimestamp"))
                                                   for run in executions):
        raise ValueError("Invalid Cloud Run execution list")
    return executions


def collect_cloud(previous):
    scheduler = scheduler_status()
    if scheduler is None and (previous or {}).get("scheduler"):
        scheduler = dict(previous["scheduler"], read_failed=True)
    executions = _cloud_executions(15)
    observed = datetime.now(VN).isoformat()
    records = _fetch_remote_history(True)
    runs, history, details = cloud_runs(executions, records)
    _cloud_details(details, previous, runs)
    details = {history_key(r["databaseId"], r["attempt"]): details[r["databaseId"]] for r in runs}
    ci = _deployments(details, previous)
    merged = merge_run_records(runs, history, ci, details)
    return {"runs": runs, "merged": merged, "checked": datetime.now(VN).isoformat(),
            "scheduler": scheduler, "executions_observed_at": observed, "ci_runs": ci,
            "unmatched": [r["started_at"] for r in records.values() if not r.get("execution_id")
                          and r.get("run_id") is None and r not in history.values()],
            "notify_enabled": (previous or {}).get("notify_enabled", True)}


def _github_details(run, telemetry, revisions, cached, diagnostics=False, attempt_data=None):
    rid = str(run["databaseId"])
    key = history_key(rid, run["attempt"])
    extra = dict(cached)
    completed = run["status"] == "completed"
    jobs_ok = True
    logs_ok = True
    if not extra.get("steps") and (diagnostics or not extra.get("completed_fetched")):
        try:
            extra.update(_job_details(attempt_data if attempt_data is not None else _workflow_attempt(run, "jobs")))
        except QUERY_ERRORS:
            jobs_ok = False
        if (not diagnostics and jobs_ok and completed and not extra.get("steps")
                and run.get("conclusion") in ("startup_failure", "cancelled", "skipped")):
            # The run ended before any steps could emit stage evidence.
            extra.update(completed_fetched=True, push_checked=True)
    legacy = (telemetry or {}).get("schema_version", 1) == 1
    needs_push = legacy and key not in revisions and not extra.get("push_checked")
    if completed and (not extra.get("completed_fetched") or needs_push):
        try:
            log = gh("run", "view", rid, "--repo", REPO, "--attempt", str(run["attempt"]), "--log")
            events = evidence.stage_events(log, rid, run["attempt"])
            extra["events"] = {**extra.get("events", {}), **events}
            extra["completed_fetched"] = jobs_ok
            if needs_push:
                if "snapshot" not in events and (sha := _pushed_revision(log)):
                    extra["pushed_revision"] = sha
                extra["push_checked"] = True
            if diagnostics:
                extra["detail"] = parse_results(log)
                if run["conclusion"] != "success":
                    extra["log_tail"] = "\n".join(log.splitlines()[-40:])
        except QUERY_ERRORS:
            logs_ok = False
            if diagnostics:
                extra["detail"] = "Run logs unavailable."
    if completed and legacy:
        revision = extra.get("pushed_revision") or revisions.get(key)
        inferred = evidence.legacy_steps(extra.get("steps", []), revision)
        if inferred:
            extra["events"] = {**inferred, **extra.get("events", {})}
            extra["legacy"] = True
        if revision:
            extra["push_checked"] = True
    if not diagnostics:
        extra.pop("steps", None)
        extra.pop("failed_steps", None)
    return extra, jobs_ok and logs_ok


def collect(previous):
    runs = _workflow_list(WORKFLOW, 15)
    state = gh("api", f"repos/{REPO}/actions/workflows/{WORKFLOW}", "--jq", ".state").strip()
    records = _fetch_remote_history()
    history = {k: r for k, r in records.items() if r.get("source", "github") == "github"}
    revisions = _legacy_revisions()

    def lookup(run):
        key = history_key(run["databaseId"], run["attempt"])
        cached = (previous or {}).get("extra_by_id", {}).get(key, {})
        extra, _ = _github_details(run, history.get(key), revisions,
                                   cached if cached.get("completed_fetched") else {}, diagnostics=True)
        return key, extra

    with ThreadPoolExecutor(max_workers=4) as pool:
        details = dict(pool.map(lookup, runs))
    ci = _deployments(details, previous)
    return {"runs": runs, "ci_runs": ci, "state": state, "extra_by_id": details,
            "merged": merge_run_records(runs, history, ci, details),
            "notify_enabled": (previous or {}).get("notify_enabled", True),
            "checked": datetime.now(VN).isoformat()}


def _available(read, *args):
    try:
        return read(*args)
    except QUERY_ERRORS:
        return None


def _valid_reports(raw):
    if raw is None:
        return False
    return all(parse_history_jsonl(line, include_unidentified=True) or parse_history_jsonl(line)
               for line in raw.splitlines() if line.strip())


def _prior_attempts(previous, source):
    return {history_key(item["run_id"], item["run"].get("attempt")): item
            for key, item in previous.get("attempts", {}).items() if key.startswith(source + ":")}


def _log_freshness(previous, now):
    sources = previous.get("sources", {})
    observed = [parse_iso(sources.get(name)) for name in ("cloud", "logs")]
    if not all(observed):
        return "30d"
    # Overlap reads to cover delayed delivery and collect results after a failed provider read.
    hours = min(720, max(2, (now - min(observed)) // timedelta(hours=1) + 3))
    return f"{hours}h"


def _cloud_observations(executions, records, entries, prior):
    runs, reports, inferred = cloud_runs(executions, records)
    ids = {run["databaseId"] for run in runs}
    # Read logs oldest first so a recorded stage outcome replaces an earlier event.
    lines = {rid: [] for rid in ids}
    for entry in reversed(entries or []):
        rid = (entry.get("labels") or {}).get("run.googleapis.com/execution_name")
        line = entry.get("textPayload")
        if rid in ids and isinstance(line, str):
            lines[rid].append(line)

    attempts = {}
    for keyed_items in (records, prior):
        for item in keyed_items.values():
            report = item.get("run") or item
            rid = report.get("databaseId") or report.get("execution_id")
            if rid in ids:
                attempts.setdefault(rid, set()).add(report.get("attempt") or 1)

    observed, history, details = [], {}, {}
    for run in runs:
        if run.get("preview"):
            continue
        rid = run["databaseId"]
        log = "\n".join(lines[rid])
        events = evidence.events_by_attempt(log, rid)
        if any(event.get("snapshot", {}).get("reason") == "preview" for event in events.values()):
            continue
        known = attempts.get(rid, set()) | events.keys() | {run["attempt"], 1}
        latest = max(known)
        for attempt in sorted(known):
            key = history_key(rid, attempt)
            old = prior.get(key, {})
            report = records.get(key) or (reports.get(key) if latest == 1 else None) or old.get("telemetry")
            extra = dict(old.get("extra", {}))
            extra["events"] = stage_events = {**extra.get("events", {}), **events.get(attempt, {})}
            if latest == 1 and inferred[rid].get("inferred"):
                extra["inferred"] = True
            if latest != 1:
                extra.pop("inferred", None)
                if report and report.get("schema_version", 1) == 1:
                    report = None
            if latest == 1 and "snapshot" not in stage_events and not events:
                revision = _available(_pushed_revision, log, old.get("stages", {}).get("snapshot", {}).get("revision"))
                if revision:
                    stage_events["snapshot"] = evidence.result("passed", "Legacy push resolved", revision=revision)
            task = dict(run, attempt=attempt, executionStartedAt=run["createdAt"])
            if attempt > 1:
                starts = [stage["started_at"] for stage in stage_events.values() if parse_iso(stage.get("started_at"))]
                task["createdAt"] = min(starts, key=parse_iso, default=None) or (report or {}).get("started_at")
                task["createdAt"] = task["createdAt"] or old.get("run", {}).get("createdAt")
            if attempt < latest:
                # Starting a later task attempt confirms that the earlier task failed.
                # The execution's completion time belongs to its final attempt.
                ends = [stage["finished_at"] for stage in stage_events.values() if parse_iso(stage.get("finished_at"))]
                task.update(status="completed", conclusion="failure",
                            updatedAt=max(ends, key=parse_iso, default=None))
            if task.get("createdAt") is None:
                # Execution start still locates this retry when attempt-specific timing is absent.
                task["createdAt"] = run["createdAt"]
                task["executionFinishedAt"] = task.pop("updatedAt")
            observed.append(task)
            history[key] = report
            details[key] = extra
    return observed, history, details


def _github_observations(runs, records, prior, now):
    attempts = [(dict(run, attempt=attempt), run["attempt"] == attempt)
                for run in runs for attempt in range(1, run["attempt"] + 1)]
    revisions = _legacy_revisions() if any(
        (records.get(history_key(run["databaseId"], run["attempt"])) or {}).get("schema_version", 1) == 1
        and not prior.get(history_key(run["databaseId"], run["attempt"]), {}).get("extra", {}).get("push_checked")
        for run, _ in attempts
    ) else {}

    def lookup(candidate):
        run, latest = candidate
        requested_attempt = run["attempt"]
        requested_id = str(run["databaseId"])
        key = history_key(run["databaseId"], run["attempt"])
        old = prior.get(key, {})
        cached_run = old.get("run", {})
        attempt_data = None
        if not latest:
            if cached_run.get("status") == "completed":
                run = cached_run
            else:
                attempt_data = _available(_workflow_attempt, run, FIELDS + ",startedAt,jobs")
                if (not isinstance(attempt_data, dict) or str(attempt_data.get("databaseId")) != requested_id
                        or attempt_data.get("attempt") != requested_attempt
                        or not parse_iso(attempt_data.get("createdAt"))
                        or not isinstance(attempt_data.get("status"), str)):
                    recent = parse_iso(run.get("updatedAt")) or parse_iso(run.get("createdAt"))
                    return None, key, None, {}, bool(recent and now - recent > timedelta(days=91))
                run = {name: value for name, value in attempt_data.items() if name != "jobs"}
        report = records.get(key) or old.get("telemetry")
        cached = old.get("extra", {})
        if run.get("updatedAt") != cached_run.get("updatedAt"):
            cached = dict(cached, completed_fetched=False)
        activity_at = parse_iso(run.get("updatedAt")) or parse_iso(run.get("createdAt"))
        historical = activity_at and now - activity_at > timedelta(days=91)
        if historical and old:
            # Try expired attempts on backfill, while leaving their evidence gaps intact.
            extra, ok = cached, True
        else:
            extra, ok = _github_details(run, report, revisions, cached, attempt_data=attempt_data)
        # GitHub's create time is shared by reruns, while job start is attempt-specific.
        if run["attempt"] > 1:
            started = extra.get("started_at") or run.get("startedAt")
            if parse_iso(started):
                run = dict(run, createdAt=started)
        return run, key, report, extra, ok or bool(historical)

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(lookup, attempts))
    return ([run for run, _, _, _, _ in rows if run],
            {key: record for _, key, record, _, _ in rows if record},
            {key: extra for _, key, _, extra, _ in rows},
            all(ok for _, _, _, _, ok in rows))


def _observer_deployments(cloud, github, previous):
    revisions = set()
    for read in (cloud, github):
        if read is not None:
            revisions.update(extra.get("events", {}).get("snapshot", {}).get("revision") for extra in read[2].values())
    prior = set()
    cached = {}
    for item in previous.get("attempts", {}).values():
        revision = item.get("stages", {}).get("snapshot", {}).get("revision")
        publication = item.get("stages", {}).get("publication", {})
        ci = item.get("deploy_run")
        if ci and revision == ci.get("headSha"):
            cached.setdefault(revision, []).append(ci)
        if publication.get("state") not in ("passed", "skipped"):
            revisions.add(revision)
        prior.add(revision)
    revisions = {rev for rev in revisions if isinstance(rev, str) and re.fullmatch("[0-9a-f]{40}", rev)}
    fresh = _available(_workflow_list, CI_WORKFLOW, 60, FIELDS + ",headSha", "--all")
    if fresh is None:
        return [ci for rev, rows in cached.items() if (ci := evidence.match_deploy_run(rev, rows))], False

    def lookup(revision):
        old = evidence.match_deploy_run(revision, cached.get(revision, []))
        ci = evidence.match_deploy_run(revision, fresh)
        # The latest list usually includes delayed CI. For older publications, look up
        # the exact revision when first seen or when a known workflow is still incomplete.
        if ci is None and (not previous.get("sources", {}).get("ci") or "ci" in previous.get("unavailable", [])
                           or revision not in prior
                           or (old and (old.get("status") != "completed" or not old.get("jobs")))):
            exact = _available(_workflow_list, CI_WORKFLOW, 15, FIELDS + ",headSha", "--all", "--commit", revision)
            if exact is None:
                return old, False
            ci = evidence.match_deploy_run(revision, exact)
        if ci is None:
            return old, True
        return _ci_details(ci, old or {})

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lookup, sorted(revisions)))
    return [ci for ci, _ in results if ci], all(ok for _, ok in results)


def observe(previous):
    """Poll sources independently and return production evidence for one observation."""
    def read_executions():
        started = datetime.now(timezone.utc)
        return started, _available(_cloud_executions, 150)

    now = datetime.now(timezone.utc)
    with ThreadPoolExecutor(max_workers=5) as pool:
        scheduler_request = pool.submit(scheduler_status)
        executions_request = pool.submit(read_executions)
        workflow_request = pool.submit(_available, _collector_workflows)
        report_request = pool.submit(_available, _remote_reports)
        logs_request = pool.submit(_available, _cloud_log_entries, MARKER_FILTER, _log_freshness(previous, now), 1200)
        scheduler = scheduler_request.result()
        executions_observed_at, executions = executions_request.result()
        workflow = workflow_request.result()
        raw = report_request.result()
        logs = logs_request.result()

    cloud = github = None
    github_logs_ok = True
    if executions is not None:
        cloud = _cloud_observations(executions, parse_history_jsonl(raw, include_unidentified=True), logs,
                                    _prior_attempts(previous, "cloud_run"))
    if workflow is not None:
        github = _github_observations(workflow, parse_history_jsonl(raw), _prior_attempts(previous, "github"), now)
        github_logs_ok = github[3]
    ci_runs, ci_ok = _observer_deployments(cloud, github, previous)

    def merge(read):
        if read is None:
            return None
        runs, reports, details = read[:3]
        items = merge_run_records(runs, reports, ci_runs, details)
        production = [item for item in items if not evidence.is_preview(item)]
        return sorted(production, key=lambda item: (parse_iso(item["run"]["createdAt"]), item["run"]["attempt"]),
                      reverse=True)

    return {"scheduler": scheduler, "cloud": merge(cloud), "github": merge(github),
            "executions_observed_at": executions_observed_at.isoformat() if executions is not None else None,
            "logs": logs is not None and github_logs_ok, "reports": _valid_reports(raw),
            "ci": ci_ok, "ci_runs": [ci for ci in ci_runs if ci]}
