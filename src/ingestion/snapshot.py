"""Read the original news archive and its monthly JSON files."""
import json
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data/raw/bert_news_db.json"
SNAPSHOT_PATH = ROOT / "data/processed/news_with_sentiment.json"
COLLECTION_RUNS_PATH = ROOT / "data/raw/collection_runs.jsonl"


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


@contextmanager
def atomic_text_writer(path):
    """Replace a file only after a successful write and close, including on Windows."""
    handle = NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8",
                                newline="\n", prefix=f".{path.name}.", suffix=".tmp")
    temporary = Path(handle.name)
    try:
        with handle:
            yield handle
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def write_json(path, data, indent=None):
    with atomic_text_writer(path) as handle:
        json.dump(data, handle, ensure_ascii=False, indent=indent)


def write_snapshot(path, rows):
    # Keep publications through May 2026 in the original file.
    parts = {path: {}}
    for key, row in rows.items():
        month = row["pubDate"][:7]
        file = path.with_name(f"{path.stem}.{month}.json") if month >= "2026-06" else path
        parts.setdefault(file, {})[key] = row
    for file, records in parts.items():
        encoded = json.dumps(records, ensure_ascii=False, indent=4)
        if file.exists():
            try:
                if file.read_text(encoding="utf-8") == encoded:
                    continue
            except OSError:
                pass
        with atomic_text_writer(file) as handle:
            handle.write(encoded)
