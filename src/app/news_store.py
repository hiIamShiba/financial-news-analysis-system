"""Read news and collection times for point-in-time company research."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.app.dashboard_market import get_ny_timezone
from src.ingestion.snapshot import COLLECTION_RUNS_PATH, SNAPSHOT_PATH, read_snapshot


def _load_timezone(iana_name: str, fallback_hours: int):
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(iana_name)
    except Exception:
        return timezone(timedelta(hours=fallback_hours))


VN_TZ = _load_timezone("Asia/Ho_Chi_Minh", 7)
NY_TZ = get_ny_timezone()


def parse_snapshot_timestamp(value: str | datetime, default_tz=VN_TZ) -> datetime:
    """Parse an ISO/space-separated timestamp, attaching default_tz when naive."""
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=default_tz)
    return dt


def load_articles(
    snapshot_path: Path | str | None = None,
    *,
    through_month: str | None = None,
) -> dict[str, dict]:
    """Load the base snapshot and monthly files through the requested month."""
    target = Path(snapshot_path) if snapshot_path is not None else SNAPSHOT_PATH
    return read_snapshot(target, through_month=through_month)


def read_collection_runs(path: Path | str | None = None) -> list[dict]:
    """Load recorded ingestion telemetry lines from collection_runs.jsonl."""
    target = Path(path) if path is not None else COLLECTION_RUNS_PATH
    if not target.is_file():
        return []
    runs = []
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            runs.append(row)
    return runs
