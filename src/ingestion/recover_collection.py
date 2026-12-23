"""Dispatch at most one recovery per elapsed tier, without a sleeping runner."""
from datetime import datetime, timedelta, timezone
import json
import subprocess

from .monitor_evidence import parse_iso
from .monitor_export import read_snapshot
from .monitor_health import expected_slots
from .monitor_reader import fetch_status
from .monitor_sources import REPO


DELAYS = (30, 120, 360)


def failure_time(snapshot, now):
    """Require a fresh snapshot and the current slot's failed collection stage."""
    if snapshot.get("health") != "failed" or "monitor_source_unavailable" in snapshot["reasons"]:
        return None
    slots = expected_slots(now)
    due = slots["latest_due_at"]
    if now >= slots["next_due_at"] - timedelta(hours=3):
        return None
    observed_slots = snapshot["history"]["slots"]
    if (not observed_slots or observed_slots[0]["state"] != "failed"
            or parse_iso(observed_slots[0]["due_at"]) != due):
        return None
    for row in snapshot["history"]["attempts"]:
        stage = row["stages"]["collection"]
        if (row["state"] != "failed" or stage["state"] != "failed"
                or stage["reason"] != "collection_failed"):
            return None
        if row["trigger"] == "scheduled":
            finished = parse_iso(row["finished_at"])
            if parse_iso(row["scheduled_at"]) == due and finished and due <= finished <= now:
                return finished
            return None
        if row["trigger"] != "manual":
            return None
    return None


def due_tier(failed, now, runs):
    """Use GitHub's immediate dispatch history to cover observer lag and retries."""
    elapsed = now - failed
    tier = max((m for m in DELAYS if elapsed >= timedelta(minutes=m)), default=None)
    if tier is None:
        return None
    previous = 0
    for run in runs:
        if run["status"] != "completed":
            return None
        created = parse_iso(run["createdAt"])
        if created < failed:
            continue
        previous += 1
        if (run["conclusion"] != "failure" or created >= failed + timedelta(minutes=tier)
                or now - created < timedelta(minutes=30)):
            return None
    return tier if previous < len(DELAYS) else None


def main():
    try:
        payload = fetch_status()
    except Exception as exc:
        print(f"Status feed unavailable; recovery suppressed ({type(exc).__name__}).")
        return
    now = datetime.now(timezone.utc)
    snapshot = read_snapshot(payload, now)
    if not snapshot.get("observed_at"):
        print("No valid status snapshot. Recovery suppressed.")
        return
    failed = failure_time(snapshot, now)
    if not failed or now - failed < timedelta(minutes=DELAYS[0]):
        return
    runs = json.loads(subprocess.check_output([
        "gh", "run", "list", "--repo", REPO, "--workflow", "collect-news.yml", "--branch", "main",
        "--limit", "30", "--json", "createdAt,status,conclusion",
    ], text=True, timeout=30))
    tier = due_tier(failed, now, runs)
    if tier:
        print(f"Dispatching recovery at the {tier}-minute threshold for {failed.isoformat()}")
        subprocess.run(
            ["gh", "workflow", "run", "collect-news.yml", "--repo", REPO, "--ref", "main"],
            check=True,
            timeout=30,
        )


if __name__ == "__main__":
    main()
