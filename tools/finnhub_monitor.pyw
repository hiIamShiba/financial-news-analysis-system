"""Windows desktop monitor for Cloud Run and GitHub Actions news collections."""
import ctypes
from concurrent.futures import ThreadPoolExecutor
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import messagebox, ttk
except ImportError:  # Allow headless unit tests on environments without Tk.
    tk = None
    messagebox = None
    ttk = None

REPO = "hiIamShiba/financial-news-analysis-system"
WORKFLOW = "collect-news.yml"
CI_WORKFLOW = "ci.yml"
TITLE = "Finnhub collection monitor"
VN = timezone(timedelta(hours=7))
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ingestion import monitor_evidence as evidence
from src.ingestion.monitor_evidence import history_key, merge_run_records, parse_history_jsonl, parse_iso
from src.ingestion.monitor_health import evaluate_health, evaluate_scheduler

CACHE = ROOT / ".finnhub-cache" / "desktop-status.json"
LOCAL_HISTORY = ROOT / "data" / "raw" / "collection_runs.jsonl"
FIELDS = "databaseId,event,status,conclusion,createdAt,updatedAt,url,attempt"
CLOUD = "Cloud Run"
GITHUB = "GitHub Actions"
PROJECT = "deft-observer-517316-u7"
REGION = "us-central1"
JOB = "news-collector"
CLOUD_URL = f"https://console.cloud.google.com/run/jobs/details/{REGION}/{JOB}/executions?project={PROJECT}"

BG = "#f1f4f3"
CARD = "#ffffff"
INK = "#18312d"
DIM = "#506760"
GREEN = "#12674e"
AMBER = "#9a5b13"
RED = "#a62626"
BLUE = "#1d5fa7"


def number(value):
    return f"{value:,}" if value is not None else "—"


def stamp(value):
    dt = parse_iso(value)
    if dt is None:
        return "—"
    return dt.astimezone(VN).strftime("%d %b  %H:%M")


def format_duration(seconds):
    if seconds is None:
        return "—"
    total = max(0, int(round(float(seconds))))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def status(run):
    return ((run.get("conclusion") or run.get("status") or "unknown").replace("_", " ").capitalize())


def trigger(run):
    return {"schedule": "Scheduled", "workflow_dispatch": "Manual"}.get(run.get("event"), run.get("event") or "—")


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


def cache_path(source):
    return CACHE.with_name("cloud-status.json") if source == CLOUD else CACHE


def load_cache(source=GITHUB):
    try:
        data = json.loads(cache_path(source).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cache(source, data):
    path = cache_path(source)
    try:
        path.parent.mkdir(exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data), encoding="utf-8")
        temp.replace(path)
    except OSError:
        pass


def _fetch_remote_history(include_unidentified=False):
    try:
        raw = gh(
            "api",
            f"repos/{REPO}/contents/data/raw/collection_runs.jsonl",
            "-H",
            "Accept: application/vnd.github.raw",
        )
        records = parse_history_jsonl(raw, include_unidentified)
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


def _job_details(run):
    data = json.loads(gh("run", "view", str(run["databaseId"]), "--repo", REPO,
                         "--attempt", str(run["attempt"]), "--json", "jobs"))
    jobs = data.get("jobs", [])
    steps = [{"job": job["name"], "name": step["name"], "status": step.get("status"),
              "conclusion": step.get("conclusion")} for job in jobs for step in job.get("steps", [])]
    return {"steps": steps, "failed_steps": [s["name"] for s in steps if s["conclusion"] == "failure"],
            "started_at": min((j["startedAt"] for j in jobs if j.get("startedAt")), default=None),
            "finished_at": max((j["completedAt"] for j in jobs if j.get("completedAt")), default=None)}


def _legacy_revisions():
    try:
        patch = subprocess.check_output(
            ["git", "log", "origin/main", "--format=%H", "--unified=0", "--", "data/raw/collection_runs.jsonl"],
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
    except QUERY_ERRORS:
        return None
    last = raw.get("lastAttemptTime")
    return {
        "state": raw.get("state"), "schedule": raw.get("schedule"), "time_zone": raw.get("timeZone"),
        "last_attempt_at": last, "next_invocation_at": raw.get("scheduleTime"),
        "invocation_failed": bool((raw.get("status") or {}).get("code")) if last else None,
        "observed_at": datetime.now(VN).isoformat(),
    }


def _deployments(details, previous):
    revisions = {extra.get("events", {}).get("snapshot", {}).get("revision") for extra in details.values()}
    if not any(revisions):
        return []
    try:
        runs = json.loads(gh("run", "list", "--repo", REPO, "--workflow", CI_WORKFLOW,
                             "--branch", "main", "--limit", "60", "--json", FIELDS + ",headSha"))
    except QUERY_ERRORS:
        return []
    cached = {(ci["databaseId"], ci.get("attempt")): ci for ci in (previous or {}).get("ci_runs", [])}

    def lookup(rev):
        ci = evidence.match_deploy_run(rev, runs)
        if not ci:
            return None
        old = cached.get((ci["databaseId"], ci["attempt"]), {})
        if old.get("jobs") and old.get("updatedAt") == ci["updatedAt"] and ci["status"] == "completed":
            ci["jobs"] = old["jobs"]
            return ci
        try:
            attempt = json.loads(gh("run", "view", str(ci["databaseId"]), "--repo", REPO,
                                    "--attempt", str(ci["attempt"]), "--json", "jobs,headSha,attempt"))
            if attempt["headSha"] == rev and attempt["attempt"] == ci["attempt"]:
                ci["jobs"] = attempt["jobs"]
        except QUERY_ERRORS:
            pass
        return ci

    with ThreadPoolExecutor(max_workers=4) as pool:
        return [ci for ci in pool.map(lookup, revisions) if ci]


def _cloud_details(details, previous, runs):
    known = {item["run_id"]: item["stages"]["snapshot"].get("revision")
             for item in (previous or {}).get("merged", []) if "stages" in item}
    # Give stage evidence its own quota so a noisy error stream cannot evict it.
    markers = "(textPayload:HEAD OR textPayload:MONITOR_STAGE)"
    for query in (markers, f"(textPayload:invalid_reports OR severity=ERROR) AND NOT {markers}"):
        try:
            entries = json.loads(gcloud(
                "logging", "read", f"resource.labels.job_name={JOB} AND (logName:stdout OR logName:stderr) "
                f"AND {query}", "--freshness=30d", "--limit=300", "--format=json"))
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
        commit = re.search(r"\.\.([0-9a-f]{7,40})\s+HEAD -> main", extra["detail"])
        if not commit or attempts or run["attempt"] > 1:
            continue
        short = commit.group(1)
        revision = known.get(rid) or ""
        if not revision.startswith(short):
            try:
                revision = gh("api", f"repos/{REPO}/commits/{short}", "--jq", ".sha").strip()
            except QUERY_ERRORS:
                continue
        if revision.startswith(short) and re.fullmatch("[0-9a-f]{40}", revision):
            events["snapshot"] = evidence.result("passed", "Legacy push resolved", revision=revision)


def collect_cloud(previous):
    scheduler = scheduler_status()
    if scheduler is None and (previous or {}).get("scheduler"):
        scheduler = dict(previous["scheduler"], read_failed=True)
    executions = json.loads(gcloud("run", "jobs", "executions", "list", f"--job={JOB}",
                                   f"--region={REGION}", "--limit=15", "--format=json"))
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


def collect(previous):
    args = ["run", "list", "--repo", REPO, "--workflow", WORKFLOW, "--branch", "main", "--json", FIELDS]
    runs = json.loads(gh(*args, "--limit", "15"))
    state = gh("api", f"repos/{REPO}/actions/workflows/{WORKFLOW}", "--jq", ".state").strip()
    records = _fetch_remote_history()
    history = {k: r for k, r in records.items() if r.get("source", "github") == "github"}
    revisions = _legacy_revisions()

    def lookup(run):
        rid = str(run["databaseId"])
        key = history_key(rid, run["attempt"])
        cached = (previous or {}).get("extra_by_id", {}).get(key, {})
        extra = dict(cached) if cached.get("completed_fetched") else {}
        completed = run["status"] == "completed"
        if not extra.get("steps"):
            try:
                extra.update(_job_details(run))
            except QUERY_ERRORS:
                pass
        legacy = history.get(key, {}).get("schema_version", 1) == 1
        needs_push = legacy and key not in revisions and not extra.get("push_checked")
        if completed and (not extra.get("completed_fetched") or needs_push):
            try:
                log = gh("run", "view", rid, "--repo", REPO, "--attempt", str(run["attempt"]), "--log")
                extra.update(events=evidence.stage_events(log, rid, run["attempt"]),
                             detail=parse_results(log), completed_fetched=True)
                if needs_push:
                    pushed = set(re.findall(r"\.\.([0-9a-f]{7,40})\s+HEAD -> main", log))
                    if len(pushed) == 1:
                        short = pushed.pop()
                        sha = gh("api", f"repos/{REPO}/commits/{short}", "--jq", ".sha").strip()
                        if sha.startswith(short) and re.fullmatch("[0-9a-f]{40}", sha):
                            extra["pushed_revision"] = sha
                    extra["push_checked"] = True
                if run["conclusion"] != "success":
                    extra["log_tail"] = "\n".join(log.splitlines()[-40:])
            except QUERY_ERRORS:
                extra["detail"] = "Run logs unavailable."
        if completed and legacy:
            revision = extra.get("pushed_revision") or revisions.get(key)
            inferred = evidence.legacy_steps(extra.get("steps", []), revision)
            if inferred:
                extra["events"] = {**inferred, **extra.get("events", {})}
                extra["legacy"] = True
        return key, extra

    with ThreadPoolExecutor(max_workers=4) as pool:
        details = dict(pool.map(lookup, runs))
    ci = _deployments(details, previous)
    return {"runs": runs, "ci_runs": ci, "state": state, "extra_by_id": details,
            "merged": merge_run_records(runs, history, ci, details),
            "notify_enabled": (previous or {}).get("notify_enabled", True),
            "checked": datetime.now(VN).isoformat()}


def summarize(data, source, now, request_failed=False):
    merged = [m for m in data.get("merged", []) if not evidence.is_preview(m)]
    latest = merged[0] if merged else {}
    run = latest.get("run", {})
    scheduler = None
    if source == CLOUD:
        scheduler = evaluate_scheduler(
            now, data.get("scheduler"),
            [{"trigger": r["event"], "started_at": r["createdAt"]} for r in data.get("runs", []) if not r.get("preview")],
            executions_observed_at=data.get("executions_observed_at"))
    verified = evidence.last_verified(merged, data.get("last_verified"))
    warnings = []
    if latest.get("warn_count"):
        warnings.append(f"{latest['warn_count']} collection warnings")
    if latest.get("health") == "warn" and not warnings:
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
                        "state": run.get("status")},
        last_verified=verified, observed_at=data.get("checked"), request_failed=request_failed,
        unresolved_failure=unresolved, warning_reasons=warnings)
    if (summary["state"] == "unknown" and latest.get("deploy_label") == "Verified"
            and (latest.get("telemetry") or {}).get("schema_version") == 1 and scheduler
            and scheduler["state"] == "passed" and not request_failed
            and all("evidence unavailable" in reason for reason in summary["reasons"])):
        summary = {"state": "legacy", "reasons": ["Historical run · Partial stage records"]}
    return summary, scheduler, verified


def send_windows_toast(title, message):
    if os.name != "nt":
        return
    ps_script = (
        "$t=[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime];"
        "$x=$t::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$n=$x.GetElementsByTagName('text');"
        f"$n.Item(0).AppendChild($x.CreateTextNode({json.dumps(title)}))|Out-Null;"
        f"$n.Item(1).AppendChild($x.CreateTextNode({json.dumps(message)}))|Out-Null;"
        "$toast=[Windows.UI.Notifications.ToastNotification]::new($x);"
        "$t::CreateToastNotifier('Finnhub Collection Monitor').Show($toast);"
    )
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        pass


if tk is not None:
    class Monitor:
        def __init__(self, window):
            self.window = window
            self.source = tk.StringVar(value=CLOUD)
            self.data = load_cache(CLOUD)
            self.messages = queue.Queue()
            self.busy = False
            self.timer = None
            self.selected_run_id = None
            self.initial_refresh_done = False
            self.notify_var = tk.BooleanVar(value=bool(self.data.get("notify_enabled", True)))
            self.merged_by_id = {}
            self.headline_links = {}

            window.title(TITLE)
            window.configure(bg=BG)
            window.geometry("1220x790")
            window.minsize(940, 650)
            style = ttk.Style()
            style.theme_use("clam")
            style.configure(".", font=("Segoe UI", 9), background=BG, foreground=INK)
            style.configure("TButton", padding=(10, 6), background=CARD, bordercolor="#d6e1e1")
            style.map("TButton", background=[("active", "#e5efef")])
            style.configure("Source.TRadiobutton", indicatoron=False, padding=(15, 7),
                            background=CARD, font=("Segoe UI", 10, "bold"))
            style.layout("Source.TRadiobutton", [("Radiobutton.padding", {"children": [
                ("Radiobutton.label", {"sticky": "nswe"})]})])
            style.map("Source.TRadiobutton", background=[("selected", INK)], foreground=[("selected", CARD)])
            style.configure("Treeview", rowheight=29, background=CARD, fieldbackground=CARD,
                            borderwidth=0, font=("Segoe UI", 9))
            style.configure("History.Treeview", rowheight=46, font=("Segoe UI", 10))
            style.map("Treeview", background=[("selected", "#dfedff")], foreground=[("selected", "#174e94")])
            style.configure("Treeview.Heading", padding=(3, 7), foreground=DIM, background="#f4f8f8",
                            font=("Segoe UI", 9, "bold"), relief="flat")
            style.configure("TNotebook", background=BG, borderwidth=0)
            style.configure("TNotebook.Tab", padding=(6, 8), foreground=DIM)
            style.map("TNotebook.Tab", background=[("selected", CARD)], foreground=[("selected", GREEN)])

            root_frame = tk.Frame(window, bg=BG, padx=16, pady=12)
            root_frame.pack(fill="both", expand=True)
            header = tk.Frame(root_frame, bg=BG)
            header.pack(fill="x", pady=(0, 12))
            tk.Label(header, text=" FN ", bg="#105648", fg=CARD, font=("Segoe UI", 12, "bold"),
                     pady=5).pack(side="left", padx=(0, 10))
            tk.Label(header, text="Finnhub collection monitor", bg=BG, fg=INK,
                     font=("Segoe UI", 16, "bold")).pack(side="left")
            self.open_source_btn = ttk.Button(header, text="Open Cloud Run", command=self.open_source)
            self.open_source_btn.pack(side="right")
            self.refresh_btn = ttk.Button(header, text="Refresh now", command=self.refresh)
            self.refresh_btn.pack(side="right", padx=6)
            self.run_btn = ttk.Button(header, text="Run GitHub workflow", command=self.trigger_run)

            self.production = self.metric_strip(root_frame, (
                "Production publication", "Published archive", "Data age", "Next scheduled run"), True)
            self.health = tk.Label(root_frame, bg=BG, fg=DIM, font=("Segoe UI", 9), anchor="w", justify="left")
            self.health.pack(fill="x", pady=(5, 8))
            self.health.bind("<Configure>", lambda e: self.health.config(wraplength=max(100, e.width)))
            sources = tk.Frame(root_frame, bg=BG)
            sources.pack(fill="x", pady=(0, 10))
            for name in (CLOUD, GITHUB):
                ttk.Radiobutton(sources, text=name, value=name, variable=self.source, style="Source.TRadiobutton",
                                command=self.switch_source).pack(side="left")
            self.schedule_lbl = tk.Label(sources, bg=BG, fg=DIM, font=("Segoe UI", 9))
            self.schedule_lbl.pack(side="right")

            footer = tk.Frame(root_frame, bg=BG)
            footer.pack(side="bottom", fill="x", pady=(9, 0))
            ttk.Checkbutton(footer, text="Notify on completion", variable=self.notify_var,
                            command=self._save_cache).pack(side="right")
            self.notice = tk.Label(footer, bg=BG, fg=DIM, anchor="w", font=("Segoe UI", 9))
            self.notice.pack(side="left", fill="x", expand=True)

            paned = ttk.PanedWindow(root_frame, orient="horizontal")
            paned.pack(fill="both", expand=True)
            top_pane = tk.Frame(paned, bg=CARD, width=485)
            paned.add(top_pane, weight=4)
            tk.Label(top_pane, text="Recent runs    ·    Vietnam time", bg=CARD, fg=INK, anchor="w",
                     font=("Segoe UI", 11, "bold"), padx=12, pady=12).grid(row=0, column=0, columnspan=2, sticky="ew")
            run_cols = ("Started", "Trigger", "Result", "+New", "Deploy", "Alerts", "Linked", "Classified", "Capped", "Duration")
            self.runs_tree = ttk.Treeview(top_pane, columns=run_cols, show="headings", height=7,
                                          style="History.Treeview", selectmode="browse")
            for col, width in zip(run_cols, (110, 90, 88, 64, 94, 60, 64, 85, 70, 84)):
                anchor = "e" if col in {"+New", "Linked", "Classified", "Capped", "Duration"} else "w"
                self.runs_tree.heading(col, text=col, anchor=anchor)
                self.runs_tree.column(col, width=width, minwidth=width, anchor=anchor)
            self.scroll_table(top_pane, self.runs_tree)
            for tag, color in (("ok", GREEN), ("warn", AMBER), ("failed", RED), ("running", BLUE), ("unknown", DIM)):
                self.runs_tree.tag_configure(tag, foreground=color)
            self.runs_tree.bind("<<TreeviewSelect>>", self.on_run_select)
            self.runs_tree.bind("<Return>", lambda _: self.open_selected_run())
            bottom_pane = tk.Frame(paned, bg=BG, padx=6)
            paned.add(bottom_pane, weight=6)
            def place_divider(event):
                if event.width > 200:
                    paned.unbind("<Configure>", binding)
                    paned.sashpos(0, int(event.width * .43))
            binding = paned.bind("<Configure>", place_divider)
            overview = tk.Frame(bottom_pane, bg=CARD, padx=12, pady=10)
            overview.pack(fill="x", pady=(0, 8))
            ov_top = tk.Frame(overview, bg=CARD)
            ov_top.pack(fill="x")
            self.open_deploy_btn = ttk.Button(ov_top, text="Open deploy", command=self.open_selected_deploy)
            self.open_deploy_btn.pack(side="right", padx=(6, 0))
            self.open_run_btn = ttk.Button(ov_top, text="Open run", command=self.open_selected_run)
            self.open_run_btn.pack(side="right")
            self.ov_title = tk.Label(ov_top, bg=CARD, fg=INK, anchor="w", font=("Segoe UI", 11, "bold"))
            self.ov_title.pack(side="left", fill="x", expand=True)
            self.ov_meta = tk.Label(overview, bg=CARD, fg=DIM, anchor="w", justify="left", font=("Segoe UI", 9))
            self.ov_meta.pack(fill="x", pady=(3, 8))
            self.metrics = self.metric_strip(overview, ("New articles", "Linked", "Classified", "Warnings"))
            self.alert_banner = tk.Label(overview, bg="#fdf5e6", fg=AMBER, anchor="w", justify="left",
                                         padx=8, pady=4, font=("Segoe UI", 9, "bold"))
            overview.bind("<Configure>", lambda e: [w.configure(wraplength=max(100, e.width-40))
                                                    for w in (self.ov_meta, self.alert_banner)])
            self.notebook = ttk.Notebook(bottom_pane)
            self.notebook.pack(fill="both", expand=True)

            # Tab 1: By Ticker
            tab_ticker = tk.Frame(self.notebook, bg=CARD, padx=6, pady=6)
            self.notebook.add(tab_ticker, text="By Ticker")
            t_cols = ("Ticker", "Fetched", "+New", "Linked", "Capped", "Recovered", "Status")
            self.ticker_tree = ttk.Treeview(tab_ticker, columns=t_cols, show="headings", height=9)
            t_widths = {"Ticker": 75, "Fetched": 75, "+New": 70, "Linked": 70, "Capped": 115, "Recovered": 125, "Status": 260}
            for col in t_cols:
                anchor = "e" if col in {"Fetched", "+New", "Linked"} else "w"
                self.ticker_tree.heading(col, text=col, anchor=anchor)
                self.ticker_tree.column(col, width=t_widths[col], minwidth=t_widths[col], anchor=anchor)
            self.scroll_table(tab_ticker, self.ticker_tree)
            self.ticker_tree.tag_configure("warn", background="#fdf5e6", foreground=AMBER)
            self.ticker_tree.tag_configure("info", background="#f4f6f5", foreground=DIM)

            # Tab 2: Sentiment & Dates
            tab_sent = tk.Frame(self.notebook, bg=CARD, padx=12, pady=10)
            self.notebook.add(tab_sent, text="Sentiment & Dates")
            sent_left = tk.Frame(tab_sent, bg=CARD)
            sent_left.pack(side="left", fill="both", expand=True, padx=(0, 12))
            tk.Label(sent_left, text="New batch sentiment", bg=CARD, fg=INK, anchor="w",
                     font=("Segoe UI", 10, "bold")).pack(fill="x")
            self.sent_canvas = tk.Canvas(sent_left, width=190, height=28, bg=CARD, highlightthickness=0)
            self.sent_canvas.pack(fill="x", pady=8)
            self.sent_summary = tk.Label(sent_left, text="", bg=CARD, fg=DIM, anchor="w", justify="left", font=("Segoe UI", 9))
            self.sent_summary.pack(fill="x")
            self.sent_canvas.bind("<Configure>", self.resize_sentiment)
            tk.Label(sent_left, text="Top publishers", bg=CARD, fg=INK, anchor="w",
                     font=("Segoe UI", 10, "bold")).pack(fill="x", pady=(12, 4))
            self.pub_summary = tk.Label(sent_left, text="", bg=CARD, fg=DIM, anchor="w", justify="left", font=("Segoe UI", 9))
            self.pub_summary.pack(fill="x")

            sent_right = tk.Frame(tab_sent, bg=CARD)
            sent_right.pack(side="right", fill="both", expand=True)
            tk.Label(sent_right, text="New articles by publication date", bg=CARD, fg=INK, anchor="w",
                     font=("Segoe UI", 10, "bold")).pack(fill="x", pady=(0, 4))
            self.date_tree = ttk.Treeview(sent_right, columns=("Date", "New articles", "Note"), show="headings", height=7)
            for col, w, anc in (("Date", 110, "w"), ("New articles", 95, "e"), ("Note", 180, "w")):
                self.date_tree.heading(col, text=col, anchor=anc)
                self.date_tree.column(col, width=w, minwidth=w, anchor=anc)
            self.date_tree.pack(fill="both", expand=True)
            date_bar = ttk.Scrollbar(sent_right, command=self.date_tree.xview, orient="horizontal")
            date_bar.pack(fill="x")
            self.date_tree.configure(xscrollcommand=date_bar.set)

            # Tab 3: Headlines
            tab_head = tk.Frame(self.notebook, bg=CARD, padx=6, pady=6)
            self.notebook.add(tab_head, text="Headlines")
            h_cols = ("Sentiment", "Score", "Tickers", "Publisher", "Headline (double-click to open)")
            self.head_tree = ttk.Treeview(tab_head, columns=h_cols, show="headings", height=8)
            h_widths = {"Sentiment": 82, "Score": 58, "Tickers": 115, "Publisher": 125, "Headline (double-click to open)": 520}
            for col in h_cols:
                anchor = "e" if col == "Score" else "w"
                self.head_tree.heading(col, text=col, anchor=anchor)
                self.head_tree.column(col, width=h_widths[col], minwidth=h_widths[col], anchor=anchor)
            self.scroll_table(tab_head, self.head_tree)
            self.head_tree.bind("<Double-1>", self.on_headline_open)
            self.head_tree.bind("<Return>", self.on_headline_open)

            pipeline = tk.Frame(self.notebook, bg=CARD)
            self.notebook.insert(0, pipeline, text="Pipeline")
            self.notebook.select(pipeline)
            self.stage_text = tk.Text(pipeline, bg=CARD, fg=INK, wrap="word", font=("Segoe UI", 10),
                                      padx=8, pady=4, relief="flat", state="disabled")
            scroll = ttk.Scrollbar(pipeline, command=self.stage_text.yview)
            self.stage_text.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            self.stage_text.configure(tabs=("94p",), height=10, width=30, padx=14, pady=12)
            self.stage_text.pack(fill="both", expand=True)

            # Tab 4: Steps / Logs
            tab_logs = tk.Frame(self.notebook, bg=CARD, padx=6, pady=6)
            self.notebook.add(tab_logs, text="Steps / Logs")
            self.logs_text = tk.Text(tab_logs, bg=CARD, fg=INK, wrap="word", font=("Consolas", 9), relief="flat")
            l_scroll = ttk.Scrollbar(tab_logs, orient="vertical", command=self.logs_text.yview)
            self.logs_text.configure(yscrollcommand=l_scroll.set, state="disabled")
            self.logs_text.pack(side="left", fill="both", expand=True)
            l_scroll.pack(side="right", fill="y")

            self.cloud_data = self.data
            self.cloud_failed = False
            self.draw_cached()
            self.refresh()
            window.after(250, self.poll)
            window.after(60000, self.tick)

        def tick(self):
            self.draw_health()
            self.window.after(60000, self.tick)

        def draw_cached(self):
            self.request_failed = self.cloud_failed if self.source.get() == CLOUD else False
            if self.data.get("runs"):
                history = dict(self.data.get("history_by_id", {}))
                extras = dict(self.data.get("extra_by_id", {}))
                for item in self.data.get("merged", []):
                    key = history_key(item["run_id"], item["run"].get("attempt"))
                    if item.get("telemetry"):
                        history[key] = item["telemetry"]
                    extras[key] = item.get("extra", {})
                self.data["merged"] = merge_run_records(self.data["runs"], history, self.data.get("ci_runs", []), extras)
            self.draw()

        def switch_source(self):
            self.selected_run_id = None
            self.initial_refresh_done = False
            if self.source.get() == GITHUB:
                self.cloud_data = self.data
                self.cloud_failed = self.request_failed
            if self.source.get() == CLOUD:
                self.data = self.cloud_data
            else:
                self.data = load_cache(GITHUB)
            self.notify_var.set(self.data.get("notify_enabled", True))
            self.open_source_btn.config(text=f"Open {self.source.get()}")
            if self.source.get() == GITHUB:
                self.run_btn.pack(side="right", before=self.refresh_btn, padx=(0, 6))
            else:
                self.run_btn.pack_forget()
            self.draw_cached()
            self.refresh()

        def _save_cache(self):
            if not self.data:
                return
            self.data["notify_enabled"] = bool(self.notify_var.get())
            save_cache(self.source.get(), self.data)

        @staticmethod
        def scroll_table(parent, tree):
            horizontal = ttk.Scrollbar(parent, orient="horizontal", command=tree.xview)
            vertical = ttk.Scrollbar(parent, command=tree.yview)
            def show_horizontal(first, last):
                horizontal.set(first, last)
                if float(first) <= 0 and float(last) >= 1:
                    horizontal.grid_remove()
                else:
                    horizontal.grid()
            tree.configure(xscrollcommand=show_horizontal, yscrollcommand=vertical.set)
            parent.rowconfigure(1, weight=1)
            parent.columnconfigure(0, weight=1)
            tree.grid(row=1, column=0, sticky="nsew")
            vertical.grid(row=1, column=1, sticky="ns")
            horizontal.grid(row=2, column=0, sticky="ew")

        @staticmethod
        def metric_strip(parent, labels, large=False):
            frame = tk.Frame(parent, bg=CARD, pady=10 if large else 0)
            frame.pack(fill="x")
            cells = []
            for index, label in enumerate(labels):
                frame.columnconfigure(index, weight=1, uniform="metrics")
                if index:
                    tk.Frame(frame, bg="#d8e4e5", width=1).grid(row=0, column=index, sticky="nsw")
                cell = tk.Frame(frame, bg=CARD)
                cell.grid(row=0, column=index, sticky="ew", padx=14 if large else 6)
                tk.Label(cell, text=label, bg=CARD, fg=DIM, font=("Segoe UI", 9)).pack(anchor="w")
                value = tk.Label(cell, text="—", bg=CARD, fg=INK, font=("Segoe UI", 15 if large else 12, "bold"))
                value.pack(anchor="w")
                detail = tk.Label(cell, bg=CARD, fg=DIM, font=("Segoe UI", 9))
                if large:
                    detail.pack(anchor="w")
                cells.append((value, detail))
            return cells

        def draw_health(self):
            now = datetime.now(VN)
            cloud = self.source.get() == CLOUD
            current = self.data if cloud else self.cloud_data
            summary, scheduler, verified = summarize(current, CLOUD, now,
                                                     self.request_failed if cloud else self.cloud_failed)
            totals = verified.get("totals", {})
            at = verified.get("unchanged_checked_at") or verified.get("collection_finished_at")
            instant = parse_iso(at)
            age = format_duration((now - instant).total_seconds()) if instant else "—"
            action = "Checked unchanged " if verified.get("unchanged_checked_at") else "Collected "
            enabled = scheduler["scheduler_state"] if not (current.get("scheduler") or {}).get("read_failed") else None
            cards = [
                ("✓ Verified" if verified else "Unverified", stamp(verified.get("published_at")) + " ICT",
                 GREEN if verified else DIM),
                (number(totals.get("archive_ids")), "+" + number(totals["new_ids"]) + " last refresh"
                 if "new_ids" in totals else "Last verified snapshot", INK),
                (age, action + stamp(at), AMBER if instant and now - instant > timedelta(hours=26) else INK),
                (stamp(scheduler["next_due_at"]) + " ICT", "Scheduler " + (enabled or "unavailable"),
                 RED if scheduler["confirmed_failure"] else INK)]
            for (value, detail), (text, note, color) in zip(self.production, cards):
                value.config(text=text, fg=color)
                detail.config(text=note)
            state = summary["state"]
            label = "Partial history" if state == "legacy" else state.capitalize()
            reasons = summary["reasons"]
            self.health.config(text="   ·   ".join([label, *reasons, "Checked " + stamp(current.get("checked"))]),
                               fg={"operational": GREEN, "running": BLUE, "failed": RED, "legacy": DIM}.get(state, AMBER))
            if cloud:
                text = f"Daily 18:30 New York   ·   Last attempt {stamp(scheduler['last_attempt_at'])} ICT"
                if scheduler["schedule_mismatch"]:
                    text += "   ·   Configured next " + stamp(scheduler["next_invocation_at"])
            else:
                text = "Manual recovery   ·   " + self.data.get("state", "unknown") + "   ·   Daily schedule on Cloud Run"
            self.schedule_lbl.config(text=text)

        def draw(self):
            data = self.data
            merged = data.get("merged") or []
            self.merged_by_id = {item["run_id"]: item for item in merged}
            self.draw_health()
            self.runs_tree.delete(*self.runs_tree.get_children())
            for item in merged:
                r = item["run"]
                rid = item["run_id"]
                alerts_str = (
                    f"{item['warn_count']}W" if item["warn_count"] else ("OK" if item["telemetry"] else "—")
                )
                if item["info_count"]:
                    alerts_str = f"{alerts_str} {item['info_count']}i".strip()
                vals = (
                    stamp(r.get("createdAt")),
                    "Preview" if evidence.is_preview(item) else trigger(r),
                    status(r),
                    "+" + number(item["new_count"]) if item["new_count"] is not None else "—",
                    item["deploy_label"], alerts_str,
                    number(item["linked_count"]), number(item["classified_count"]),
                    number(item["capped_count"]), format_duration(item["duration_s"]),
                )
                self.runs_tree.insert("", "end", iid=rid, values=vals, tags=(item["health"],))

            target_id = self.selected_run_id if self.selected_run_id in self.merged_by_id else (
                merged[0]["run_id"] if merged else None
            )
            if target_id:
                self.runs_tree.selection_set(target_id)
                self.runs_tree.focus(target_id)
                self.selected_run_id = target_id
                self.runs_tree.see(target_id)
                self.show_run(target_id)
            else:
                self.stage_text.configure(state="normal")
                self.stage_text.delete("1.0", "end")
                self.stage_text.configure(state="disabled")
                self.ov_title.config(text="Select a run to inspect")
                self.ov_meta.config(text="")
                self.alert_banner.pack_forget()
                for tree in (self.ticker_tree, self.date_tree, self.head_tree):
                    tree.delete(*tree.get_children())
                self.sent_canvas.delete("all")
                self.sent_summary.config(text="")
                self.pub_summary.config(text="")
                self.logs_text.configure(state="normal")
                self.logs_text.delete("1.0", "end")
                self.logs_text.configure(state="disabled")
                self.open_deploy_btn.state(["disabled"])
                self.open_run_btn.state(["disabled"])
                for label, _ in self.metrics:
                    label.config(text="—")

            self.notice.config(text=f"Last checked {stamp(data.get('checked'))} · Auto-refreshes (1m active / 5m idle)")

        def resize_sentiment(self, event):
            self.sent_summary.configure(wraplength=event.width)
            sel = self.runs_tree.selection()
            if sel:
                item = self.merged_by_id.get(sel[0])
                if item:
                    self.draw_sentiment_bar(item["telemetry"])

        def draw_sentiment_bar(self, telemetry):
            self.sent_canvas.delete("all")
            if not telemetry:
                return
            sent = telemetry.get("sentiment_new", {})
            width = max(self.sent_canvas.winfo_width(), 1)
            total = sum(sent.get(key, 0) for key in ("Positive", "Neutral", "Negative"))
            if not total:
                self.sent_canvas.create_rectangle(0, 4, width, 22, fill="#dfe6e3", outline="")
                return
            left = cumulative = 0
            for key, color in (("Positive", GREEN), ("Neutral", "#8aa098"), ("Negative", RED)):
                cumulative += sent.get(key, 0)
                right = round(width * cumulative / total)
                if right > left:
                    self.sent_canvas.create_rectangle(left, 4, right, 22, fill=color, outline="")
                left = right

        def on_run_select(self, _event=None):
            sel = self.runs_tree.selection()
            if sel:
                self.selected_run_id = sel[0]
                self.show_run(sel[0])

        def show_run(self, run_id):
            item = self.merged_by_id.get(run_id)
            if not item:
                return
            r = item["run"]
            tel = item["telemetry"]
            extra = item["extra"]
            preview = evidence.is_preview(item)
            kind = "Preview" if preview else trigger(r)
            self.ov_title.config(text=f"{kind}  ·  {stamp(r['createdAt'])}  ·  {status(r)}",
                                 fg=RED if r.get("conclusion") == "failure" else INK)
            self.open_deploy_btn.state(["!disabled"] if item.get("deploy_run") else ["disabled"])
            self.open_run_btn.state(["!disabled"])
            events = extra.get("events", {})
            collection = events.get("collection", {})
            meta = [f"{run_id}   ·   Attempt {r.get('attempt', 1)}   ·   {format_duration(item['duration_s'])} total"
                    f"   ·   Deploy {item['deploy_label']}"]
            win = (tel or collection).get("window", {})
            if win:
                meta.append(f"{win.get('from')} to {win.get('to')}   ·   Archive {number((tel or {}).get('totals', collection.get('counts', {})).get('archive_ids'))}")
            self.ov_meta.config(text="\n".join(meta))
            alerts_known = tel is not None or item["warn_count"]
            for (label, _), n in zip(self.metrics, [item["new_count"], item["linked_count"], item["classified_count"],
                                                    item["warn_count"] if alerts_known else None]):
                label.configure(text=number(n), fg=AMBER if label is self.metrics[-1][0] and n else INK)

            warns = [a for a in item["anomalies"] if a.get("severity") == "warn"]
            if item["health"] == "failed":
                failed_steps = extra.get("failed_steps") or []
                msg = "Run failed" + (f" at step: {', '.join(failed_steps)}" if failed_steps else "")
                if item["deploy_label"] == "Deploy failed":
                    msg = "Downstream Cloudflare Pages deploy (ci.yml) failed."
                self.alert_banner.config(text=msg, bg="#fbeaea", fg=RED)
                self.alert_banner.pack(fill="x", pady=(6, 0))
            elif warns:
                summary = "  |  ".join(f"{a.get('ticker') or 'API'}: {a.get('detail')}" for a in warns[:4])
                if len(warns) > 4:
                    summary += f" (+{len(warns) - 4} more)"
                self.alert_banner.config(text=f"Alerts ({len(warns)}): {summary}", bg="#fdf5e6", fg=AMBER)
                self.alert_banner.pack(fill="x", pady=(6, 0))
            else:
                self.alert_banner.pack_forget()

            # Tab 1: By Ticker
            self.ticker_tree.delete(*self.ticker_tree.get_children())
            if (tel or collection).get("by_ticker"):
                anom_by_ticker = {}
                for a in item["anomalies"]:
                    if a.get("ticker"):
                        anom_by_ticker.setdefault(a["ticker"], []).append(a)
                rows = list((tel or collection)["by_ticker"].items())
                rows.sort(
                    key=lambda kv: (
                        0 if any(a.get("severity") == "warn" for a in anom_by_ticker.get(kv[0], ())) else 1,
                        -kv[1].get("new_articles", 0),
                        kv[0],
                    )
                )
                for sym, info in rows:
                    anoms = anom_by_ticker.get(sym, [])
                    tag = ()
                    if any(a.get("severity") == "warn" for a in anoms):
                        tag = ("warn",)
                    elif anoms:
                        tag = ("info",)
                    capped = ", ".join(info.get("capped_days") or []) or "—"
                    rec = f"+{info.get('recovered_new', 0)} / {info.get('recovered_linked', 0)} link"
                    status_txt = "; ".join(a.get("detail", "") for a in anoms) or ("OK" if tel else "From run log")
                    self.ticker_tree.insert(
                        "",
                        "end",
                        values=(
                            sym,
                            info.get("fetched_rows", 0),
                            info.get("new_articles", 0),
                            info.get("linked_existing", 0),
                            capped,
                            rec,
                            status_txt,
                        ),
                        tags=tag,
                    )

            # Tab 2: Sentiment & Dates
            self.draw_sentiment_bar(tel)
            self.date_tree.delete(*self.date_tree.get_children())
            if tel:
                sent = tel.get("sentiment_new", {})
                pos, neu, neg = sent.get("Positive", 0), sent.get("Neutral", 0), sent.get("Negative", 0)
                total_s = pos + neu + neg
                avg = sent.get("avg_score")
                avg_str = f"{avg:.3f}" if isinstance(avg, (int, float)) else "—"
                if total_s:
                    self.sent_summary.config(
                        text=(
                            f"Positive: {pos} ({pos * 100 / total_s:.0f}%)   "
                            f"Neutral: {neu} ({neu * 100 / total_s:.0f}%)   "
                            f"Negative: {neg} ({neg * 100 / total_s:.0f}%)\n"
                            f"Average FinBERT confidence: {avg_str}"
                        )
                    )
                else:
                    self.sent_summary.config(text="No new articles scored in this run.")

                pubs = tel.get("top_publishers") or []
                self.pub_summary.config(
                    text="\n".join(f"{name}: {cnt}" for name, cnt in pubs) if pubs else "No publisher data."
                )

                win_to = tel.get("window", {}).get("to", "")
                for day_key, cnt in (tel.get("by_pub_date") or {}).items():
                    note = "Current day" if day_key == win_to else "Revisited / late arrival"
                    self.date_tree.insert("", "end", values=(day_key, cnt, note))
            else:
                self.sent_summary.config(text="No sentiment data available for this run.")
                self.pub_summary.config(text="")

            # Tab 3: Headlines
            self.head_tree.delete(*self.head_tree.get_children())
            self.headline_links.clear()
            for idx, h in enumerate((tel or {}).get("notable_headlines") or []):
                iid = f"h_{idx}"
                score = h.get("score")
                score_str = f"{score:.2f}" if isinstance(score, (int, float)) else "—"
                self.headline_links[iid] = h.get("link") or ""
                self.head_tree.insert(
                    "",
                    "end",
                    iid=iid,
                    values=(
                        h.get("sentiment") or "—",
                        score_str,
                        ", ".join(h.get("tickers") or []),
                        h.get("publisher") or "",
                        h.get("title") or "",
                    ),
                )

            self.show_pipeline(item)

            # Tab 4: Steps / Logs
            lines = [f"Run {run_id} · {trigger(r)} · {r.get('createdAt')} → {r.get('updatedAt')}"]
            if not tel:
                lines.extend(f"{name} · {json.dumps(stage.get('counts'))}" for name, stage in events.items()
                             if stage.get("counts"))
            for step in extra.get("steps", []):
                lines.append(f"{step['name']} · {step.get('conclusion') or step.get('status')}")
            if tel:
                if extra.get("log_tail"):
                    lines.append(extra["log_tail"])
                dur = tel.get("durations_s", {})
                lines.append(f"Collection {format_duration(dur.get('collect'))} · FinBERT {format_duration(dur.get('inference'))} · Batch {format_duration(dur.get('total'))}")
                if extra.get("detail"):
                    lines.append(extra["detail"])
                lines.append(f"Run #{run_id} ({trigger(r)}) · {tel.get('started_at')} -> {tel.get('finished_at')}")
                lines.append(f"API stats: {json.dumps(tel.get('api', {}))}")
                if item["anomalies"]:
                    lines.append("\nAnomalies:")
                    for a in item["anomalies"]:
                        lines.append(f"  [{a.get('severity', 'info').upper()}] {a.get('ticker') or 'API'}: {a.get('detail')}")
                else:
                    lines.append("\nNo anomalies detected.")
            else:
                if extra.get("detail"):
                    lines.append(extra["detail"])
                if extra.get("log_tail"):
                    lines.append("\nFailed log tail:\n" + extra["log_tail"])
                if not lines:
                    lines.append("No detailed logs cached for this run.")

            self.logs_text.configure(state="normal")
            self.logs_text.delete("1.0", "end")
            self.logs_text.insert("1.0", "\n".join(lines))
            self.logs_text.configure(state="disabled")

        def show_pipeline(self, item):
            box = self.stage_text
            box.configure(state="normal")
            box.delete("1.0", "end")
            preview = evidence.is_preview(item)
            tel = item.get("telemetry") or {}
            extra = item["extra"]
            tags = {"passed": ("✓  Passed", GREEN), "failed": ("×  Failed", RED),
                    "skipped": ("–  Skipped", DIM), "unknown": ("?  Unverified", AMBER),
                    "pending": ("○  Pending", BLUE), "running": ("●  Running", BLUE)}
            box.tag_configure("label", font=("Segoe UI", 10, "bold"))
            box.tag_configure("note", foreground=DIM, spacing1=4)
            if preview:
                box.insert("end", "Preview only   ·   No changes to the published archive\n\n", "label")
            elif extra.get("legacy") or tel.get("schema_version") == 1:
                box.insert("end", "Historical run   ·   Only recorded checks are shown as passed.\n\n", "note")
            if item["run"].get("event") != "schedule":
                box.insert("end", "–  Skipped\t", "note")
                box.insert("end", "Scheduler   ", "label")
                box.insert("end", "Manual execution\n\n")
            for name, stage in item.get("stages", {}).items():
                state = stage["state"]
                badge, color = tags.get(state, tags["unknown"])
                box.tag_configure(state, foreground=color, font=("Segoe UI", 10, "bold"))
                box.insert("end", badge + "\t", state)
                box.insert("end", name.capitalize() + "   ", "label")
                reason = stage.get("reason", "").replace("_", " ")
                reason = reason[:1].upper() + reason[1:]
                if stage.get("revision"):
                    reason += " · " + stage["revision"][:9]
                if stage.get("finished_at"):
                    reason += " · " + stamp(stage["finished_at"]) + " ICT"
                box.insert("end", reason + "\n")
                counts = stage.get("counts", {})
                if name == "collection" and "queried_tickers" in counts:
                    box.insert("end", f"\t{counts['queried_tickers']} of {counts.get('configured_tickers', '—')} companies queried\n", "note")
                elif name == "classification" and counts:
                    box.insert("end", f"\t{counts.get('new_scored', '—')} new scored · {counts.get('edited_scored', '—')} edited"
                               f" · {counts.get('invalid_predictions', '—')} invalid\n", "note")
                elif name == "research" and counts and counts.get("expected_reports"):
                    box.insert("end", f"\t{counts.get('valid_reports', '—')} valid · {counts.get('reused_reports', '—')} reused"
                               f" · {counts.get('missing_reports', '—')} missing\n", "note")
                box.insert("end", "\n")
            if tel.get("classification"):
                n = tel["totals"].get("new_ids")
                coverage = f"{tel['classification']['new_scored']}/{n}" if n else "No new articles"
                box.insert("end", f"New article coverage · {coverage} · Edited {tel['classification']['edited_scored']}\n", "note")
            if extra.get("inferred"):
                box.insert("end", "Matched by a unique historical collection interval.\n", "note")
            if self.data.get("unmatched"):
                box.insert("end", "Unmatched legacy records · " + ", ".join(self.data["unmatched"]), "note")
            box.configure(state="disabled")

        def on_headline_open(self, _event=None):
            sel = self.head_tree.selection()
            if not sel:
                return
            url = self.headline_links.get(sel[0], "")
            if url.startswith(("https://", "http://")):
                webbrowser.open(url)

        def open_source(self):
            webbrowser.open(CLOUD_URL if self.source.get() == CLOUD else f"https://github.com/{REPO}/actions/workflows/{WORKFLOW}")

        def open_selected_run(self):
            item = self.merged_by_id.get(self.selected_run_id or "")
            url = (item or {}).get("run", {}).get("url")
            if url and url.startswith("https://"):
                webbrowser.open(url)
            else:
                self.open_source()

        def open_selected_deploy(self):
            item = self.merged_by_id.get(self.selected_run_id or "")
            url = ((item or {}).get("deploy_run") or {}).get("url")
            if url and url.startswith("https://"):
                webbrowser.open(url)

        def trigger_run(self):
            if not messagebox.askyesno(TITLE, "Dispatch 'Collect Finnhub news' on branch main now?"):
                return
            self.run_btn.state(["disabled"])

            def dispatch():
                try:
                    gh("workflow", "run", WORKFLOW, "--repo", REPO, "--ref", "main")
                    self.messages.put(("dispatched", None))
                except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    self.messages.put(("dispatched", str(exc)))

            threading.Thread(target=dispatch, daemon=True).start()

        def refresh(self):
            if self.busy:
                return
            if self.timer:
                self.window.after_cancel(self.timer)
                self.timer = None
            self.busy = True
            self.refresh_btn.state(["disabled"])
            previous = dict(self.data)
            cloud_previous = dict(self.cloud_data)
            source = self.source.get()

            def worker():
                try:
                    data = collect_cloud(previous) if source == CLOUD else collect(previous)
                    # A recovery can verify the same archive from the other source.
                    # Share only the baseline, never the source's run list or health.
                    other = load_cache(GITHUB) if source == CLOUD else cloud_previous
                    baseline = evidence.newest_verified(other.get("last_verified"), previous.get("last_verified"))
                    baseline = evidence.last_verified(other.get("merged", []) + previous.get("merged", []), baseline)
                    data["last_verified"] = evidence.last_verified(data["merged"], baseline)
                    if source == GITHUB:
                        try:
                            cloud = collect_cloud(cloud_previous)
                            cloud["last_verified"] = evidence.last_verified(cloud["merged"], data["last_verified"])
                        except QUERY_ERRORS:
                            cloud = None
                        self.messages.put(("cloud", cloud))
                    self.messages.put(("data", (source, data)))
                except Exception as exc:  # Always release the UI through poll(), even on unexpected data.
                    self.messages.put(("error", (source, str(exc))))

            threading.Thread(target=worker, daemon=True).start()

        def _maybe_notify(self, prev_data, new_data):
            if not self.initial_refresh_done or not self.notify_var.get():
                return
            prev_completed = {
                history_key(r["databaseId"], r.get("attempt"))
                for r in (prev_data or {}).get("runs", [])
                if r.get("status") == "completed"
            }
            for item in new_data.get("merged", []):
                r = item["run"]
                rid = item["run_id"]
                if r.get("status") == "completed" and history_key(rid, r.get("attempt")) not in prev_completed:
                    if r.get("conclusion") == "success":
                        if item["telemetry"]:
                            t = item["telemetry"].get("totals", {})
                            msg = (
                                f"+{t.get('new_ids', 0):,} new, {t.get('linked_existing', 0):,} linked, "
                                f"Deploy: {item['deploy_label']}"
                            )
                            if item["warn_count"]:
                                msg += f" ({item['warn_count']} alert)"
                        else:
                            msg = f"Completed · Deploy: {item['deploy_label']}"
                            if evidence.is_preview(item):
                                msg = f"Preview · {number(item['new_count'])} new · No publication"
                        send_windows_toast("Finnhub collection completed", msg)
                    else:
                        send_windows_toast("Finnhub collection failed", f"Run #{rid} ended with {status(r)}")
                    break

        def poll(self):
            try:
                while True:
                    kind, payload = self.messages.get_nowait()
                    if kind in ("data", "error"):
                        source, payload = payload
                        if source != self.source.get():
                            self.busy = False
                            self.refresh()
                            continue
                    if kind == "cloud":
                        self.cloud_failed = payload is None
                        if payload is not None:
                            self.cloud_data = payload
                            save_cache(CLOUD, payload)
                    elif kind == "dispatched":
                        self.run_btn.state(["!disabled"])
                        if payload:
                            messagebox.showerror(TITLE, f"Failed to trigger workflow:\n{payload}")
                        elif self.source.get() == GITHUB:
                            self.notice.config(text="Workflow dispatched · refreshing shortly…")
                            self.window.after(4000, self.refresh)
                    elif kind == "data":
                        self.busy = False
                        self.refresh_btn.state(["!disabled"])
                        prev = self.data
                        self.data = payload
                        self.request_failed = False
                        if source == CLOUD:
                            self.cloud_data = payload
                            self.cloud_failed = False
                        self._save_cache()
                        self._maybe_notify(prev, payload)
                        self.initial_refresh_done = True
                        self.draw()
                        active = any(m["health"] == "running" for m in self.data.get("merged", []))
                        self.timer = self.window.after(60000 if active else 300000, self.refresh)
                    elif kind == "error":
                        self.busy = False
                        self.refresh_btn.state(["!disabled"])
                        self.initial_refresh_done = True
                        last = f"Last checked {stamp(self.data.get('checked'))}. " if self.data else ""
                        self.request_failed = True
                        if source == CLOUD:
                            self.cloud_failed = True
                        self.draw()
                        self.notice.config(text=f"{last}Refresh failed · {str(payload)[:160]}")
                        self.timer = self.window.after(60000, self.refresh)
            except queue.Empty:
                pass
            self.window.after(250, self.poll)


if __name__ == "__main__":
    if tk is None:
        raise SystemExit("Tkinter is required to run the Finnhub collection monitor GUI.")
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\FinnhubNewsCollectionMonitor")
    if ctypes.windll.kernel32.GetLastError() == 183:
        hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 9)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
    else:
        root = tk.Tk()
        Monitor(root)
        root.mainloop()
