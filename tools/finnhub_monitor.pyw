"""Windows desktop monitor for Cloud Run and GitHub Actions news collections."""
import ctypes
import json
import os
import queue
import re
import shutil
import subprocess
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
CACHE = ROOT / ".finnhub-cache" / "desktop-status.json"
LOCAL_HISTORY = ROOT / "data" / "raw" / "collection_runs.jsonl"
FIELDS = "databaseId,event,status,conclusion,createdAt,updatedAt,url"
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


def parse_history_jsonl(text, include_unidentified=False):
    records = {}
    for line in (text or "").splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("run_id") is not None:
            records[str(item["run_id"])] = item
        elif include_unidentified and isinstance(item, dict) and parse_iso(item.get("started_at")):
            records[item["started_at"]] = item
    return records


def match_deploy_run(collect_run, ci_runs):
    if not collect_run or collect_run.get("status") != "completed":
        return None
    end_dt = parse_iso(collect_run.get("updatedAt") or collect_run.get("createdAt"))
    if end_dt is None:
        return None

    def find_match(event_name, window_seconds):
        candidates = []
        for ci in ci_runs or ():
            if ci.get("event") != event_name:
                continue
            ci_dt = parse_iso(ci.get("createdAt"))
            if ci_dt is None:
                continue
            delta = (ci_dt - end_dt).total_seconds()
            if -30 <= delta <= window_seconds:
                candidates.append((ci_dt, ci))
        if not candidates:
            return None
        candidates.sort(key=lambda pair: pair[0])
        return candidates[0][1]

    return find_match("workflow_dispatch", 15 * 60) or find_match("push", 5 * 60)


def classify_run_health(merged):
    run = merged["run"]
    if run.get("status") != "completed":
        return "running"
    if run.get("conclusion") != "success" or merged.get("deploy_label") == "Deploy failed":
        return "failed"
    if merged.get("warn_count", 0) > 0:
        return "warn"
    return "ok"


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


def merge_run_records(runs, history_by_id, ci_runs, extra_by_id=None, *, deploys_by_id=None):
    extra_by_id = extra_by_id or {}
    merged = []
    for run in runs or ():
        rid = str(run["databaseId"])
        telemetry = (history_by_id or {}).get(rid)
        extra = extra_by_id.get(rid, {})
        deploy_run = (match_deploy_run(run, ci_runs) if deploys_by_id is None
                      else deploys_by_id.get(rid))

        if deploy_run:
            if deploy_run.get("status") != "completed":
                deploy_label = "Deploying"
            elif deploy_run.get("conclusion") == "success":
                deploy_label = "Deployed"
            else:
                deploy_label = "Deploy failed"
        elif telemetry and deploys_by_id is None:
            totals = telemetry.get("totals", {})
            if (
                totals.get("new_ids", 0) == 0
                and totals.get("linked_existing", 0) == 0
                and totals.get("classified", 0) == 0
            ):
                deploy_label = "Skipped"
            else:
                deploy_label = "—"
        else:
            deploy_label = "—"

        duration_s = None
        if telemetry and telemetry.get("durations_s", {}).get("total") is not None:
            duration_s = telemetry["durations_s"]["total"]
        elif run.get("status") == "completed":
            start_dt = parse_iso(run.get("createdAt"))
            end_dt = parse_iso(run.get("updatedAt"))
            if start_dt and end_dt:
                duration_s = max(0.0, (end_dt - start_dt).total_seconds())

        if telemetry:
            totals = telemetry.get("totals", {})
            new_count = totals.get("new_ids", 0)
            linked_count = totals.get("linked_existing", 0)
            classified_count = totals.get("classified", 0)
            capped_count = totals.get("capped_ticker_days", 0)
            anomalies = telemetry.get("anomalies", [])
            warn_count = sum(1 for a in anomalies if a.get("severity") == "warn")
            info_count = sum(1 for a in anomalies if a.get("severity") != "warn")
        else:
            classified_count, legacy_cap = _extract_legacy_counts(extra.get("detail", ""))
            new_count = None
            linked_count = None
            capped_count = legacy_cap if legacy_cap is not None else None
            anomalies = []
            warn_count = 0
            info_count = 0

        item = {
            "run": run,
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
        item["health"] = classify_run_health(item)
        merged.append(item)
    return merged


def cache_path(source):
    return CACHE.with_name("cloud-status.json") if source == CLOUD else CACHE


def load_cache(source=GITHUB):
    try:
        return json.loads(cache_path(source).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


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


def _fetch_jobs(run_id):
    data = json.loads(gh("run", "view", str(run_id), "--repo", REPO, "--json", "jobs"))
    steps = []
    for job in data.get("jobs", []):
        for step in job.get("steps", []):
            steps.append({
                "job": job.get("name", ""),
                "name": step.get("name", ""),
                "status": step.get("status", ""),
                "conclusion": step.get("conclusion") or "",
            })
    return steps


def cloud_runs(executions, history):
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
        runs.append({
            "databaseId": rid, "createdAt": started, "updatedAt": ended,
            "status": "completed" if completed in ("True", "False") else "in_progress",
            "conclusion": {"True": "success", "False": "failure"}.get(completed),
            "event": "schedule" if creator == f"news-scheduler@{PROJECT}.iam.gserviceaccount.com" else "Cloud Run",
            "url": f"https://console.cloud.google.com/run/jobs/executions/details/{REGION}/{rid}?project={PROJECT}",
        })
        details[rid] = {"detail": "\n".join(c["message"] for c in conditions.values() if c.get("message"))}
        if rid in history:
            matched[rid] = history[rid]

    # Early production records lack an execution ID. Only use an unambiguous
    # record whose entire collection falls within one completed execution.
    candidates = {}
    for record in history.values():
        if record.get("run_id") is not None:
            continue
        start, end = parse_iso(record.get("started_at")), parse_iso(record.get("finished_at"))
        if not start or not end or end < start:
            continue
        owners = [r["databaseId"] for r in runs if r["updatedAt"]
                  and parse_iso(r["createdAt"]) <= start <= end <= parse_iso(r["updatedAt"])]
        if len(owners) == 1:
            candidates.setdefault(owners[0], []).append(record)
    for rid, records in candidates.items():
        if len(records) == 1:
            matched.setdefault(rid, records[0])
    return runs, matched, details


def gcloud(*args):
    sdk = shutil.which("gcloud") or str(Path(os.environ.get("ProgramFiles(x86)", "")) /
                                        "Google/Cloud SDK/google-cloud-sdk/bin/gcloud.cmd")
    result = subprocess.run([sdk, *args, f"--project={PROJECT}", "--quiet"],
                            capture_output=True, encoding="utf-8", errors="replace", timeout=45,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Cloud Run query failed")
    return result.stdout


def collect_cloud(previous):
    executions = json.loads(gcloud("run", "jobs", "executions", "list", f"--job={JOB}",
                                   f"--region={REGION}", "--limit=15", "--format=json"))
    runs, history, details = cloud_runs(executions, _fetch_remote_history(True))
    commits = {}
    try:
        entries = json.loads(gcloud(
            "logging", "read", f"resource.labels.job_name={JOB} AND (logName:stdout OR logName:stderr) "
            "AND (textPayload:HEAD OR textPayload:Publishing OR textPayload:invalid_reports OR severity=ERROR)",
            "--freshness=30d", "--limit=150", "--format=json"))
        for entry in reversed(entries):
            rid = entry.get("labels", {}).get("run.googleapis.com/execution_name")
            line = entry.get("textPayload", "").strip()
            if rid not in details or not line:
                continue
            details[rid]["detail"] += "\n" + line
            commit = re.search(r"\.\.([0-9a-f]{7,40})\s+HEAD -> main", line)
            if commit:
                commits[rid] = commit.group(1)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        for extra in details.values():
            extra["detail"] += f"\nCloud Logging unavailable: {exc}"
    deploys = {}
    if commits:
        try:
            ci = json.loads(gh("run", "list", "--repo", REPO, "--workflow", CI_WORKFLOW,
                               "--branch", "main", "--event", "push", "--limit", "60", "--json", FIELDS + ",headSha"))
            for rid, sha in commits.items():
                deploys[rid] = next((r for r in ci if r["headSha"].startswith(sha)), None)
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
            pass
    merged = merge_run_records(runs, history, [], details, deploys_by_id=deploys)
    for item in merged:
        run = item["run"]
        if run["updatedAt"]:
            item["duration_s"] = (parse_iso(run["updatedAt"]) - parse_iso(run["createdAt"])).total_seconds()
    return {"runs": runs, "merged": merged, "checked": datetime.now(VN).isoformat(),
            "notify_enabled": (previous or {}).get("notify_enabled", True)}


def collect(previous):
    args = ["run", "list", "--repo", REPO, "--workflow", WORKFLOW, "--branch", "main", "--json", FIELDS]
    runs = json.loads(gh(*args, "--limit", "15"))
    try:
        ci_runs = json.loads(
            gh("run", "list", "--repo", REPO, "--workflow", CI_WORKFLOW, "--branch", "main", "--json", FIELDS, "--limit", "20")
        )
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired):
        ci_runs = (previous or {}).get("ci_runs", [])

    scheduled = next((r for r in runs if r.get("event") == "schedule"), None)
    if scheduled is None:
        scheduled = next(iter(json.loads(gh(*args, "--event", "schedule", "--limit", "1"))), None)
    state = gh("api", f"repos/{REPO}/actions/workflows/{WORKFLOW}", "--jq", ".state").strip()
    history_by_id = _fetch_remote_history()

    prev_extra = dict((previous or {}).get("extra_by_id") or {})
    active_ids = {str(r["databaseId"]) for r in runs}
    extra_by_id = {k: v for k, v in prev_extra.items() if k in active_ids}
    legacy_fetches = 0

    for run in runs:
        rid = str(run["databaseId"])
        if rid in history_by_id:
            continue
        cached = extra_by_id.get(rid, {})
        if run.get("status") != "completed":
            try:
                steps = _fetch_jobs(rid)
                extra_by_id[rid] = {"steps": steps, "detail": "Run in progress"}
            except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired):
                pass
        elif run.get("conclusion") != "success":
            if cached.get("completed_fetched"):
                continue
            entry = {"completed_fetched": True}
            try:
                steps = _fetch_jobs(rid)
                entry["steps"] = steps
                entry["failed_steps"] = [s["name"] for s in steps if s.get("conclusion") == "failure"]
            except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired):
                entry["failed_steps"] = []
            try:
                failed_log = gh("run", "view", rid, "--repo", REPO, "--log-failed")
                lines = [ln for ln in failed_log.splitlines() if ln.strip()]
                entry["log_tail"] = "\n".join(lines[-40:])
            except (RuntimeError, OSError, subprocess.TimeoutExpired):
                entry["log_tail"] = ""
            extra_by_id[rid] = entry
        else:
            if cached.get("detail_ok") or legacy_fetches >= 3:
                continue
            legacy_fetches += 1
            try:
                log = gh("run", "view", rid, "--repo", REPO, "--log")
                extra_by_id[rid] = {"detail": parse_results(log), "detail_ok": True}
            except (RuntimeError, OSError, subprocess.TimeoutExpired):
                extra_by_id[rid] = {"detail": "Run logs unavailable.", "detail_ok": False}

    merged = merge_run_records(runs, history_by_id, ci_runs, extra_by_id)
    return {
        "runs": runs,
        "ci_runs": ci_runs,
        "scheduled": scheduled,
        "state": state,
        "history_by_id": history_by_id,
        "extra_by_id": extra_by_id,
        "merged": merged,
        "notify_enabled": (previous or {}).get("notify_enabled", True),
        "checked": datetime.now(VN).isoformat(),
    }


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
            window.geometry("1040x740")
            window.minsize(880, 620)

            style = ttk.Style()
            try:
                style.theme_use("vista")
            except tk.TclError:
                pass
            style.configure("Treeview", rowheight=24, font=("Segoe UI", 9))
            style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))

            root_frame = tk.Frame(window, bg=BG, padx=18, pady=14)
            root_frame.pack(fill="both", expand=True)

            # Header bar
            header = tk.Frame(root_frame, bg=BG)
            header.pack(fill="x", pady=(0, 8))
            left = tk.Frame(header, bg=BG)
            left.pack(side="left", fill="x", expand=True)
            tk.Label(left, text="Finnhub collection", bg=BG, fg=INK, anchor="w",
                     font=("Segoe UI", 18, "bold")).pack(fill="x")
            self.health = tk.Label(left, text="Checking Cloud Run…", bg=BG, fg=INK, anchor="w",
                                   font=("Segoe UI", 12, "bold"))
            self.health.pack(fill="x")
            self.schedule_lbl = tk.Label(left, text="", bg=BG, fg=DIM, anchor="w", font=("Segoe UI", 9))
            self.schedule_lbl.pack(fill="x")

            actions = tk.Frame(header, bg=BG)
            actions.pack(side="right", anchor="ne")
            btn_row = tk.Frame(actions, bg=BG)
            btn_row.pack(anchor="e")
            self.refresh_btn = ttk.Button(btn_row, text="Refresh now", command=self.refresh)
            self.refresh_btn.pack(side="left", padx=(0, 6))
            self.run_btn = ttk.Button(btn_row, text="Run GitHub workflow", command=self.trigger_run)
            self.open_source_btn = ttk.Button(btn_row, text="Open Cloud Run", command=self.open_source)
            self.open_source_btn.pack(side="left")
            ttk.Checkbutton(
                actions, text="Notify on completion", variable=self.notify_var, command=self._save_cache
            ).pack(anchor="e", pady=(6, 0))

            # Master-detail paned window
            paned = ttk.PanedWindow(root_frame, orient="vertical")
            paned.pack(fill="both", expand=True)

            # Top pane: Recent runs table
            top_pane = tk.Frame(paned, bg=BG)
            paned.add(top_pane, weight=2)
            sources = ttk.Frame(top_pane)
            sources.pack(anchor="w", pady=(0, 5))
            for name in (CLOUD, GITHUB):
                ttk.Radiobutton(sources, text=name, value=name, variable=self.source,
                                command=self.switch_source).pack(side="left", padx=(0, 12))
            tk.Label(top_pane, text="Recent runs · Vietnam time", bg=BG, fg=INK, anchor="w",
                     font=("Segoe UI", 10, "bold")).pack(fill="x", pady=(0, 4))

            run_cols = ("Started", "Trigger", "Status", "+New", "Linked", "Classified", "Capped", "Alerts", "Duration", "Deploy")
            run_table_wrap = tk.Frame(top_pane, bg=BG)
            run_table_wrap.pack(fill="both", expand=True)
            self.runs_tree = ttk.Treeview(run_table_wrap, columns=run_cols, show="headings", height=8, selectmode="browse")
            col_widths = {
                "Started": 108, "Trigger": 82, "Status": 86, "+New": 62, "Linked": 60,
                "Classified": 72, "Capped": 60, "Alerts": 66, "Duration": 76, "Deploy": 96,
            }
            for col in run_cols:
                anchor = "e" if col in {"+New", "Linked", "Classified", "Capped", "Duration"} else "w"
                self.runs_tree.heading(col, text=col, anchor=anchor)
                self.runs_tree.column(col, width=col_widths[col], minwidth=50, anchor=anchor)
            runs_scroll = ttk.Scrollbar(run_table_wrap, orient="vertical", command=self.runs_tree.yview)
            self.runs_tree.configure(yscrollcommand=runs_scroll.set)
            self.runs_tree.pack(side="left", fill="both", expand=True)
            runs_scroll.pack(side="right", fill="y")
            self.runs_tree.tag_configure("ok", background="#edf7f2")
            self.runs_tree.tag_configure("warn", background="#fdf5e6")
            self.runs_tree.tag_configure("failed", background="#fbeaea")
            self.runs_tree.tag_configure("running", background="#ebf3fc")
            self.runs_tree.bind("<<TreeviewSelect>>", self.on_run_select)

            # Bottom pane: Selected run inspector
            bottom_pane = tk.Frame(paned, bg=BG, pady=6)
            paned.add(bottom_pane, weight=3)

            overview = tk.Frame(bottom_pane, bg=CARD, padx=12, pady=8, highlightbackground="#d4deda", highlightthickness=1)
            overview.pack(fill="x", pady=(0, 6))
            ov_top = tk.Frame(overview, bg=CARD)
            ov_top.pack(fill="x")
            self.ov_title = tk.Label(ov_top, text="Select a run to inspect", bg=CARD, fg=INK, anchor="w",
                                     font=("Segoe UI", 11, "bold"))
            self.ov_title.pack(side="left", fill="x", expand=True)
            self.open_deploy_btn = ttk.Button(ov_top, text="Open deploy", command=self.open_selected_deploy)
            self.open_deploy_btn.pack(side="right", padx=(6, 0))
            self.open_run_btn = ttk.Button(ov_top, text="Open run", command=self.open_selected_run)
            self.open_run_btn.pack(side="right")

            self.ov_meta = tk.Label(overview, text="", bg=CARD, fg=DIM, anchor="w", justify="left", font=("Segoe UI", 9))
            self.ov_meta.pack(fill="x", pady=(3, 0))
            self.alert_banner = tk.Label(overview, text="", bg="#fdf5e6", fg=AMBER, anchor="w", justify="left",
                                         padx=8, pady=4, font=("Segoe UI", 9, "bold"), wraplength=920)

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
                self.ticker_tree.column(col, width=t_widths[col], anchor=anchor)
            t_scroll = ttk.Scrollbar(tab_ticker, orient="vertical", command=self.ticker_tree.yview)
            self.ticker_tree.configure(yscrollcommand=t_scroll.set)
            self.ticker_tree.pack(side="left", fill="both", expand=True)
            t_scroll.pack(side="right", fill="y")
            self.ticker_tree.tag_configure("warn", background="#fdf5e6", foreground=AMBER)
            self.ticker_tree.tag_configure("info", background="#f4f6f5", foreground=DIM)

            # Tab 2: Sentiment & Dates
            tab_sent = tk.Frame(self.notebook, bg=CARD, padx=12, pady=10)
            self.notebook.add(tab_sent, text="Sentiment & Dates")
            sent_left = tk.Frame(tab_sent, bg=CARD)
            sent_left.pack(side="left", fill="both", expand=True, padx=(0, 12))
            tk.Label(sent_left, text="New batch sentiment", bg=CARD, fg=INK, anchor="w",
                     font=("Segoe UI", 10, "bold")).pack(fill="x")
            self.sent_canvas = tk.Canvas(sent_left, height=28, bg=CARD, highlightthickness=0)
            self.sent_canvas.pack(fill="x", pady=8)
            self.sent_summary = tk.Label(sent_left, text="", bg=CARD, fg=DIM, anchor="w", justify="left", font=("Segoe UI", 9))
            self.sent_summary.pack(fill="x")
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
                self.date_tree.column(col, width=w, anchor=anc)
            self.date_tree.pack(fill="both", expand=True)

            # Tab 3: Headlines
            tab_head = tk.Frame(self.notebook, bg=CARD, padx=6, pady=6)
            self.notebook.add(tab_head, text="Headlines")
            h_cols = ("Sentiment", "Score", "Tickers", "Publisher", "Headline (double-click to open)")
            self.head_tree = ttk.Treeview(tab_head, columns=h_cols, show="headings", height=8)
            h_widths = {"Sentiment": 82, "Score": 58, "Tickers": 115, "Publisher": 125, "Headline (double-click to open)": 520}
            for col in h_cols:
                anchor = "e" if col == "Score" else "w"
                self.head_tree.heading(col, text=col, anchor=anchor)
                self.head_tree.column(col, width=h_widths[col], anchor=anchor)
            h_scroll = ttk.Scrollbar(tab_head, orient="vertical", command=self.head_tree.yview)
            self.head_tree.configure(yscrollcommand=h_scroll.set)
            self.head_tree.pack(side="left", fill="both", expand=True)
            h_scroll.pack(side="right", fill="y")
            self.head_tree.bind("<Double-1>", self.on_headline_open)

            # Tab 4: Steps / Logs
            tab_logs = tk.Frame(self.notebook, bg=CARD, padx=6, pady=6)
            self.notebook.add(tab_logs, text="Steps / Logs")
            self.logs_text = tk.Text(tab_logs, bg=CARD, fg=INK, wrap="word", font=("Consolas", 9), relief="flat")
            l_scroll = ttk.Scrollbar(tab_logs, orient="vertical", command=self.logs_text.yview)
            self.logs_text.configure(yscrollcommand=l_scroll.set, state="disabled")
            self.logs_text.pack(side="left", fill="both", expand=True)
            l_scroll.pack(side="right", fill="y")

            # Footer
            self.notice = tk.Label(root_frame, text="", bg=BG, fg=DIM, anchor="w", font=("Segoe UI", 9))
            self.notice.pack(fill="x", pady=(6, 0))

            self.draw_cached()
            self.refresh()
            window.after(250, self.poll)

        def draw_cached(self):
            if "merged" not in self.data and self.data.get("runs"):
                self.data["merged"] = merge_run_records(
                    self.data["runs"],
                    self.data.get("history_by_id", {}),
                    self.data.get("ci_runs", []),
                    self.data.get("extra_by_id", {}),
                )
            self.draw()

        def switch_source(self):
            self.selected_run_id = None
            self.initial_refresh_done = False
            self.data = load_cache(self.source.get())
            self.notify_var.set(self.data.get("notify_enabled", True))
            self.open_source_btn.config(text=f"Open {self.source.get()}")
            if self.source.get() == GITHUB:
                self.run_btn.pack(side="left", before=self.open_source_btn, padx=(0, 6))
            else:
                self.run_btn.pack_forget()
            self.draw_cached()
            self.refresh()

        def _save_cache(self):
            if not self.data:
                return
            self.data["notify_enabled"] = bool(self.notify_var.get())
            try:
                CACHE.parent.mkdir(exist_ok=True)
                path = cache_path(self.source.get())
                temp = path.with_suffix(".tmp")
                temp.write_text(json.dumps(self.data), encoding="utf-8")
                temp.replace(path)
            except OSError:
                pass

        def draw(self):
            data = self.data
            merged = data.get("merged") or []
            self.merged_by_id = {item["run_id"]: item for item in merged}

            latest = merged[0] if merged else None
            enabled = self.source.get() == CLOUD or data.get("state") == "active"
            if latest:
                h = latest["health"]
                color = {"ok": GREEN, "warn": AMBER, "failed": RED, "running": BLUE}[h]
                label = f"Latest run · {status(latest['run'])}"
                if latest["telemetry"]:
                    t = latest["telemetry"].get("totals", {})
                    label += f" · +{t.get('new_ids', 0):,} new · {t.get('archive_ids', 0):,} total"
                if latest["warn_count"]:
                    label += f" · {latest['warn_count']} alert(s)"
                self.health.config(text=label, fg=color if enabled or h != "ok" else AMBER)
            else:
                self.health.config(text="No runs yet", fg=DIM)

            auto = data.get("scheduled")
            sched_txt = "Daily 18:30 New York time" if self.source.get() == CLOUD else "GitHub Actions · Manual recovery"
            if auto and self.source.get() == GITHUB:
                sched_txt += f" · Last scheduled: {stamp(auto.get('createdAt'))} ({status(auto)})"
            self.schedule_lbl.config(text=sched_txt)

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
                    trigger(r),
                    status(r),
                    f"+{item['new_count']:,}" if item["new_count"] is not None else "—",
                    f"{item['linked_count']:,}" if item["linked_count"] is not None else "—",
                    f"{item['classified_count']:,}" if item["classified_count"] is not None else "—",
                    str(item["capped_count"]) if item["capped_count"] is not None else "—",
                    alerts_str,
                    format_duration(item["duration_s"]),
                    item["deploy_label"],
                )
                self.runs_tree.insert("", "end", iid=rid, values=vals, tags=(item["health"],))

            target_id = self.selected_run_id if self.selected_run_id in self.merged_by_id else (
                merged[0]["run_id"] if merged else None
            )
            if target_id:
                self.runs_tree.selection_set(target_id)
                self.runs_tree.focus(target_id)
                self.show_run(target_id)
            else:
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

            self.notice.config(text=f"Last checked {stamp(data.get('checked'))} · Auto-refreshes (1m active / 5m idle)")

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
            self.ov_title.config(
                text=f"Run #{run_id} · {trigger(r)} · {status(r)} ({stamp(r.get('createdAt'))} -> {stamp(r.get('updatedAt'))})"
            )
            self.open_deploy_btn.state(["!disabled"] if item.get("deploy_run") else ["disabled"])

            if tel:
                win = tel.get("window", {})
                totals = tel.get("totals", {})
                dur = tel.get("durations_s", {})
                api = tel.get("api", {})
                self.ov_meta.config(
                    text=(
                        f"Window: {win.get('from', '?')} -> {win.get('to', '?')}  |  "
                        f"Archive: {totals.get('archive_ids', 0):,} IDs  |  "
                        f"+{totals.get('new_ids', 0):,} new, {totals.get('linked_existing', 0):,} linked, "
                        f"{totals.get('classified', 0):,} classified  |  "
                        f"Time: collect {format_duration(dur.get('collect'))}, FinBERT {format_duration(dur.get('inference'))}  |  "
                        f"API: {api.get('requests', 0)} req ({api.get('retries', 0)} retries)  |  "
                        f"Deploy: {item['deploy_label']}"
                    )
                )
            else:
                self.ov_meta.config(
                    text=f"No collection record available  |  Duration: {format_duration(item['duration_s'])}  |  Deploy: {item['deploy_label']}"
                )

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
            if tel and tel.get("by_ticker"):
                anom_by_ticker = {}
                for a in item["anomalies"]:
                    if a.get("ticker"):
                        anom_by_ticker.setdefault(a["ticker"], []).append(a)
                rows = list(tel["by_ticker"].items())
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
                    status_txt = "; ".join(a.get("detail", "") for a in anoms) or "OK"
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
            self.sent_canvas.delete("all")
            self.date_tree.delete(*self.date_tree.get_children())
            if tel:
                sent = tel.get("sentiment_new", {})
                pos, neu, neg = sent.get("Positive", 0), sent.get("Neutral", 0), sent.get("Negative", 0)
                total_s = pos + neu + neg
                width = max(self.sent_canvas.winfo_width(), 340)
                if total_s > 0:
                    x0 = 0
                    for count, col in ((pos, GREEN), (neu, "#8aa098"), (neg, RED)):
                        seg = int(round((count / total_s) * width))
                        if seg > 0:
                            self.sent_canvas.create_rectangle(x0, 4, x0 + seg, 22, fill=col, outline="")
                            x0 += seg
                else:
                    self.sent_canvas.create_rectangle(0, 4, width, 22, fill="#dfe6e3", outline="")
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

            # Tab 4: Steps / Logs
            lines = []
            if tel:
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
                if extra.get("steps"):
                    lines.append("\nSteps:")
                    for st in extra["steps"]:
                        st_label = st.get("conclusion") or st.get("status")
                        lines.append(f"  - {st.get('name')}: {st_label}")
                if extra.get("log_tail"):
                    lines.append("\nFailed log tail:\n" + extra["log_tail"])
                if not lines:
                    lines.append("No detailed logs cached for this run.")

            self.logs_text.configure(state="normal")
            self.logs_text.delete("1.0", "end")
            self.logs_text.insert("1.0", "\n".join(lines))
            self.logs_text.configure(state="disabled")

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
            previous = self.data
            source = self.source.get()

            def worker():
                try:
                    data = collect_cloud(previous) if source == CLOUD else collect(previous)
                    self.messages.put(("data", (source, data)))
                except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
                    self.messages.put(("error", (source, str(exc))))

            threading.Thread(target=worker, daemon=True).start()

        def _maybe_notify(self, prev_data, new_data):
            if not self.initial_refresh_done or not self.notify_var.get():
                return
            prev_completed = {
                str(r["databaseId"])
                for r in (prev_data or {}).get("runs", [])
                if r.get("status") == "completed"
            }
            for item in new_data.get("merged", []):
                r = item["run"]
                rid = item["run_id"]
                if r.get("status") == "completed" and rid not in prev_completed:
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
                        send_windows_toast("Finnhub collection succeeded", msg)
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
                    if kind == "dispatched":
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
                        self._save_cache()
                        self._maybe_notify(prev, payload)
                        self.initial_refresh_done = True
                        self.draw()
                        active = any(r.get("status") != "completed" for r in self.data.get("runs", []))
                        self.timer = self.window.after(60000 if active else 300000, self.refresh)
                    elif kind == "error":
                        self.busy = False
                        self.refresh_btn.state(["!disabled"])
                        self.initial_refresh_done = True
                        last = f"Last checked {stamp(self.data.get('checked'))}. " if self.data else ""
                        if not self.data:
                            self.health.config(text="Status unavailable", fg=RED)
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
