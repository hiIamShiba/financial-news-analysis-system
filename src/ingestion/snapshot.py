"""Read the original news archive and its monthly JSON files."""
import json
from pathlib import Path
from tempfile import NamedTemporaryFile


def read_snapshot(path, through_month=None):
    path = Path(path)
    rows = {}
    months = sorted(path.parent.glob(f"{path.stem}.????-??.json"))
    for file in [path, *months]:
        if file != path and through_month and file.stem.rsplit(".", 1)[-1] > through_month:
            break
        month = json.loads(file.read_text(encoding="utf-8"))
        if rows.keys() & month.keys():
            raise ValueError(f"Duplicate article IDs across snapshot files: {file}")
        rows.update(month)
    return rows


def write_json(path, data, indent=None):
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8",
                            newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=indent)
    Path(handle.name).replace(path)


def write_snapshot(path, rows):
    # Keep publications through May 2026 in the original file.
    parts = {path: {}}
    for key, row in rows.items():
        month = row["pubDate"][:7]
        file = path.with_name(f"{path.stem}.{month}.json") if month >= "2026-06" else path
        parts.setdefault(file, {})[key] = row
    for file, records in parts.items():
        write_json(file, records, indent=4)
