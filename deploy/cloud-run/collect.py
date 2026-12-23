"""Run the pipeline and record stage evidence independently of the Git history."""

import argparse
from datetime import datetime, timezone
import json
from math import isfinite
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile


REPOSITORY = "https://github.com/hiIamShiba/financial-news-analysis-system.git"
REPORT = ".finnhub-cache/run-report.json"
HISTORY = "data/raw/collection_runs.jsonl"
RESEARCH_SUMMARY = ".finnhub-cache/research-monitor.json"
STAGES = ("collection", "classification", "research", "snapshot")
RESEARCH_SKIPS = {"no_session_due", "research_current"}
RESEARCH_REASONS = RESEARCH_SKIPS | {
    "research_complete", "research_provider_warning", "research_invalid_reports",
    "missing_research_coverage",
}
CLASSIFICATION_REASONS = {
    "classification_complete", "no_text_to_score", "invalid_predictions",
    "snapshot_id_mismatch", "missing_snapshot_evidence", "inference_failed",
}
RESEARCH_COUNTS = (
    "expected_sessions", "expected_tickers", "expected_reports", "valid_reports",
    "reused_reports", "missing_reports", "invalid_reports", "provider_failures",
)


def now():
    return datetime.now(timezone.utc).isoformat()


def emit(stage, state, reason, *, started_at=None, finished_at=None, **details):
    identity = {}
    source = os.environ.get("MONITOR_SOURCE")
    cloud_id = os.environ.get("CLOUD_RUN_EXECUTION")
    github_id = os.environ.get("GITHUB_RUN_ID")
    if not source:
        source = "cloud_run" if cloud_id else "github" if github_id else "local"
    execution = os.environ.get("MONITOR_EXECUTION_ID")
    attempt = os.environ.get("MONITOR_ATTEMPT")
    try:
        if source == "cloud_run":
            execution = execution or cloud_id
            attempt = (
                int(attempt) if attempt is not None and attempt != ""
                else int(os.environ.get("CLOUD_RUN_TASK_ATTEMPT") or 0) + 1
            )
        elif source == "github":
            execution = execution or github_id
            attempt = int(attempt if attempt is not None and attempt != "" else os.environ.get("GITHUB_RUN_ATTEMPT") or 1)
        elif attempt is not None and attempt != "":
            attempt = int(attempt)
    except ValueError:
        attempt = None
    if execution and type(attempt) is int and attempt > 0:
        identity = {"source": source, "execution_id": execution, "attempt": attempt}
    timestamp = now()
    event = dict(identity, stage=stage, state=state, reason=reason, observed_at=timestamp, **details)
    if started_at:
        event.update(started_at=started_at, finished_at=finished_at or timestamp)
    print("MONITOR_STAGE " + json.dumps(event, separators=(",", ":")), flush=True)


def fail(stage, reason, *, started_at=None, **details):
    emit(stage, "failed", reason, started_at=started_at, **details)
    for later in STAGES[STAGES.index(stage) + 1:]:
        emit(later, "skipped", f"blocked_by_{stage}")


def read_json(path, *, jsonl=False):
    try:
        contents = path.read_text(encoding="utf-8")
        if jsonl:
            contents = contents.rstrip().rsplit("\n", 1)[-1]
        record = json.loads(contents)
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def counts_from(values, keys):
    return {key: values[key] for key in keys if type(values.get(key)) is int and values[key] >= 0}


def duration_counters(values, fields):
    return {field: values[key] for field, key in fields
            if type(values.get(key)) in (int, float) and 0 <= values[key] <= 2**53 - 1 and isfinite(values[key])}


def collection_usage(report):
    api = report.get("api")
    durations = report.get("durations_s")
    usage = duration_counters(durations, (("collection_s", "collect"), ("collection_cpu_s", "collect_cpu"))) \
        if isinstance(durations, dict) else {}
    counts = counts_from(api, ("requests", "http_attempts", "retries", "cache_hits",
                               "memory_cache_hits", "empty_retries")) if isinstance(api, dict) else {}
    return {"api": counts, "usage": usage}


def classification_evidence(checkout):
    report = read_json(checkout / REPORT)
    classification = report.get("classification")
    if not isinstance(classification, dict):
        return "unknown", "classification_evidence_unavailable", {}, {}
    state, reason = classification.get("state"), classification.get("reason")
    if (state not in ("passed", "skipped", "failed", "unknown")
            or not isinstance(reason, str) or reason not in CLASSIFICATION_REASONS):
        return "unknown", "classification_evidence_unavailable", {}, {}
    counts = counts_from(classification, ("new_scored", "edited_scored", "invalid_predictions"))
    if type(classification.get("ids_match")) is bool:
        counts["ids_match"] = classification["ids_match"]
    if state in ("passed", "skipped") and (
        len(counts) != 4 or not counts["ids_match"] or counts["invalid_predictions"]
    ):
        return "unknown", "classification_evidence_unavailable", {}, {}
    durations = report.get("durations_s")
    usage = duration_counters(durations, (("inference_s", "inference"), ("inference_cpu_s", "inference_cpu"))) \
        if isinstance(durations, dict) else {}
    totals = report.get("totals")
    if isinstance(totals, dict):
        scored = counts_from(totals, ("classified",))
        if "classified" in scored:
            usage["scored_articles"] = scored["classified"]
    details = {"usage": usage}
    # Successful output comes from the committed report. A rejected batch has
    # no accepted scores. Never pass a free-form report object into job logs.
    output = report.get("model_output")
    if state == "failed" and reason in ("invalid_predictions", "inference_failed") and isinstance(output, dict):
        checkpoint, missing = output.get("checkpoint"), output.get("missing_scores")
        if (isinstance(checkpoint, str) and
                re.fullmatch(r"PhongTuThe/finbert-financial-sentiment@[0-9a-f]{40}", checkpoint)
                and type(missing) is int and 0 < missing <= 2**53 - 1):
            details["model_output"] = {
                "checkpoint": checkpoint, "scored": 0, "missing_scores": missing, "edited_scored": 0,
                "classes": {"Positive": 0, "Neutral": 0, "Negative": 0}, "score_sum": 0,
                "score_buckets": [0] * 10, "below_060": 0, "ticker_counts": {},
            }
    return state, reason, counts, details


def research_evidence(checkout, shadow):
    summary = read_json(checkout / RESEARCH_SUMMARY)
    reason = summary.get("reason")
    if isinstance(reason, str) and reason in RESEARCH_REASONS and isinstance(summary.get("counts"), dict):
        counts = counts_from(summary["counts"], RESEARCH_COUNTS)
        if len(counts) == len(RESEARCH_COUNTS):
            if counts["missing_reports"]:
                return "failed", "missing_research_coverage", counts
            if reason == "missing_research_coverage":
                return "unknown", "research_evidence_unavailable", {}
            return ("skipped" if reason in RESEARCH_SKIPS else "passed"), reason, counts
    # Collectors and publishers can roll out separately. Preserve the original
    # check for missing reports when an older publisher has no monitor summary.
    legacy = read_json(checkout / shadow / "telemetry/pipeline_runs.jsonl", jsonl=True)
    if isinstance(legacy.get("missing_sessions"), list) and legacy["missing_sessions"]:
        return "failed", "missing_research_coverage", {"missing_reports": len(legacy["missing_sessions"])}
    return "unknown", "research_evidence_unavailable", {}


def save_snapshot(checkout, run, publish, github):
    run("git", "add", "--", "data/raw/bert_news_db*.json", "data/raw/finnhub_through.txt",
        "data/processed/news_with_sentiment*.json")
    if (checkout / "data/published/research/v1").is_dir():
        run("git", "add", "--", "data/published/research/v1")
    public_changed = bool(subprocess.check_output(["git", "diff", "--cached", "--name-only"], cwd=checkout))
    run("git", "add", "--", HISTORY)
    run("git", "diff", "--cached", "--stat")
    if not publish:
        return "skipped", "preview", {}

    base_revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    revision = None
    if subprocess.check_output(["git", "diff", "--cached", "--name-only"], cwd=checkout):
        name = "github-actions[bot]" if github else "News Collector"
        email = ("41898282+github-actions[bot]@users.noreply.github.com" if github
                 else "news-collector@users.noreply.github.com")
        run("git", "-c", f"user.name={name}", "-c", f"user.email={email}",
            "commit", "-m", "Refresh Finnhub company news")
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
        for push_attempt in range(3):
            push = subprocess.run(["git", "push", "origin", "HEAD:main"], cwd=checkout)
            if push.returncode == 0:
                break
            if push_attempt == 2:
                raise subprocess.CalledProcessError(push.returncode, push.args)
            subprocess.run(["git", "fetch", "origin", "main"], cwd=checkout, check=True)
            rebase = subprocess.run(["git", "rebase", "origin/main"], cwd=checkout)
            if rebase.returncode != 0:
                subprocess.run(["git", "rebase", "--abort"], cwd=checkout)
                raise subprocess.CalledProcessError(rebase.returncode, rebase.args)
            base_revision = subprocess.check_output(["git", "rev-parse", "origin/main"], cwd=checkout, text=True).strip()
            revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    if not public_changed and (github or revision is None):
        details = {"base_revision": base_revision}
        if revision is not None:
            details["history_revision"] = revision
        else:
            remote = subprocess.check_output(["git", "ls-remote", "origin", "refs/heads/main"],
                                             cwd=checkout, text=True).split()
            if not remote or remote[0] != base_revision:
                return "unknown", "snapshot_base_unverified", {}
        return "skipped", "snapshot_unchanged", details
    return "passed", "snapshot_pushed", {"revision": revision}


def collect(checkout, publish, *, github=False):
    def run(*args, **kwargs):
        subprocess.run(args, cwd=checkout, check=True, **kwargs)

    started = now()
    report_path = checkout / REPORT
    try:
        report_path.unlink(missing_ok=True)
    except OSError:
        fail("collection", "collection_failed", started_at=started)
        raise
    try:
        run(sys.executable, "src/ingestion/collect_news.py", "--report", REPORT)
    except (OSError, subprocess.CalledProcessError):
        fail("collection", "collection_failed", started_at=started, **collection_usage(read_json(report_path)))
        raise
    report = read_json(report_path)
    usage = collection_usage(report)
    if (all(isinstance(report.get(key), dict) and report[key] for key in ("window", "totals", "by_ticker"))
            and {"from", "to"} <= report["window"].keys()):
        counts = counts_from(report["totals"], (
            "archive_ids", "new_ids", "linked_existing", "capped_ticker_days", "recovered_new", "recovered_linked",
        ))
        counts["configured_tickers"] = len(report["by_ticker"])
        counts["queried_tickers"] = sum(
            ticker_report.get("queried", report.get("schema_version") == 1) is True
            for ticker_report in report["by_ticker"].values() if isinstance(ticker_report, dict)
        )
        by_ticker = {
            ticker: counts_from(ticker_report, ("fetched_rows", "new_articles", "linked_existing",
                                                "recovered_new", "recovered_linked"))
            for ticker, ticker_report in report["by_ticker"].items() if isinstance(ticker_report, dict)
        }
        if {"archive_ids", "new_ids"} <= counts.keys() and counts["queried_tickers"] == counts["configured_tickers"]:
            emit("collection", "passed", "collected", started_at=report.get("started_at") or started,
                 finished_at=report.get("collection_finished_at"), counts=counts,
                 window={key: report["window"][key] for key in ("from", "to")}, by_ticker=by_ticker, **usage)
        else:
            emit("collection", "unknown", "collection_evidence_unavailable", started_at=started, counts=counts, **usage)
    else:
        emit("collection", "unknown", "collection_evidence_unavailable", started_at=started, **usage)

    started = now()
    try:
        summary = ["--github-summary"] if github else []
        run(sys.executable, "src/ingestion/sentiment_inference.py", "--published",
            "--report", REPORT, "--history", HISTORY, *summary)
    except (OSError, subprocess.CalledProcessError):
        state, reason, counts, details = classification_evidence(checkout)
        fail("classification", reason if state == "failed" else "inference_failed",
             started_at=started, counts=counts, **details)
        raise
    state, reason, counts, details = classification_evidence(checkout)
    if state == "failed" or reason == "missing_snapshot_evidence":
        fail("classification", reason, started_at=started, counts=counts, **details)
        raise RuntimeError(f"Classification validation did not pass: {reason}")
    emit("classification", state, reason, started_at=started, counts=counts, **details)

    started = now()
    refresh = ["--refresh-session"] if os.environ.get("REFRESH_SESSION") == "1" else []
    shadow = ".finnhub-cache/shadow"
    try:
        env = dict(os.environ, MONITOR_RESEARCH_SUMMARY=RESEARCH_SUMMARY)
        private_output = {"stdout": subprocess.DEVNULL, "stderr": subprocess.PIPE, "text": True} if github else {}
        proc = subprocess.run(
            [
                sys.executable, "src/app/publish_research.py", "--collection-report", REPORT, *refresh,
                "--market-provider", "yfinance", "--allow-public-stance", "--llm-delay-seconds", "65",
                "--publish-dir", "data/published", "--shadow-dir", shadow,
            ],
            cwd=checkout,
            check=False,
            env=env,
            **private_output,
        )
        if proc.returncode != 0:
            if github and proc.stderr:
                last_line = next(
                    (ln.strip() for ln in reversed(proc.stderr.splitlines()) if ln.strip()), ""
                )
                exc_type = last_line.split(":", 1)[0][:60] if re.match(r"^[A-Za-z_][A-Za-z0-9_.]*:", last_line) else "Error"
                print(f"publish_research.py exited {proc.returncode} ({exc_type})", flush=True)
            raise subprocess.CalledProcessError(proc.returncode, proc.args)
    except (OSError, subprocess.CalledProcessError):
        fail("research", "research_failed", started_at=started)
        raise
    state, reason, counts = research_evidence(checkout, shadow)
    if state == "failed":
        fail("research", reason, started_at=started, counts=counts)
        raise RuntimeError(f"Missing research sessions: {counts['missing_reports']}")
    emit("research", state, reason, started_at=started, counts=counts)

    started = now()
    try:
        state, reason, details = save_snapshot(checkout, run, publish, github)
    except (OSError, subprocess.CalledProcessError):
        fail("snapshot", "snapshot_failed", started_at=started)
        raise
    emit("snapshot", state, reason, started_at=started, **details)
    return details.get("revision")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github", action="store_true", help="Use the checked-out workflow workspace.")
    args = parser.parse_args()
    if args.github:
        revision = collect(Path.cwd(), True, github=True)
        if revision:
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write(f"revision={revision}\n")
        return

    mode = os.environ.get("PUBLISH_MODE", "preview")
    if mode not in {"preview", "push"}:
        raise ValueError("PUBLISH_MODE must be preview or push")
    with tempfile.TemporaryDirectory() as temp:
        checkout = Path(temp) / "repository"
        started = now()
        try:
            subprocess.run(["git", "clone", "--depth=1", "--branch", "main", REPOSITORY, str(checkout)],
                           check=True)
            if mode == "push":
                key = Path(temp) / "deploy-key"
                key.touch(mode=0o600)
                key.write_bytes(Path("/secrets/github/key").read_bytes())
                os.environ["GIT_SSH_COMMAND"] = (
                    f"ssh -i {shlex.quote(str(key))} -o IdentitiesOnly=yes "
                    "-o BatchMode=yes -o StrictHostKeyChecking=yes"
                )
                subprocess.run(["git", "remote", "set-url", "--push", "origin",
                                "git@github.com:hiIamShiba/financial-news-analysis-system.git"],
                               cwd=checkout, check=True)
        except (OSError, subprocess.CalledProcessError):
            fail("collection", "checkout_failed", started_at=started)
            raise
        collect(checkout, mode == "push")


if __name__ == "__main__":
    main()
