"""Independent observer. Only this entry point can write monitoring objects."""
import argparse
from datetime import datetime, timezone
import json
import os

from src.ingestion.monitor_export import build_snapshot, encode_snapshot
from src.ingestion.monitor_health import _clock
from src.ingestion.monitor_history import reconcile
from src.ingestion.monitor_metrics import metrics
from src.ingestion.monitor_summary import history_summary


class StatusObject:
    """Read one generation and replace only that generation, including first creation."""

    def __init__(self, bucket, name):
        self.bucket = bucket
        self.name = name

    def read(self):
        blob = self.bucket.get_blob(self.name)
        if blob is None:
            return None, 0
        payload = blob.download_as_bytes(if_generation_match=blob.generation)
        return json.loads(payload), blob.generation

    def replace(self, payload, generation):
        blob = self.bucket.blob(self.name)
        blob.cache_control = "no-store"
        blob.upload_from_string(payload, content_type="application/json", if_generation_match=generation)


def run_check(private, public, observe, clock, *, publish=False):
    """On a generation conflict stop. A retry must start with fresh reads."""
    previous, generation = private.read() if private is not None else (None, 0)
    reading = observe(previous or {})
    now = _clock(clock())
    history = reconcile(previous, reading, now)
    if history is previous:
        raise ValueError("Observer clock did not advance")
    summary, scheduler, verified = history_summary(history, now)
    snapshot = build_snapshot(history, now, summary, scheduler, verified, metrics(history, now))
    payload = encode_snapshot(snapshot)
    if publish:
        private.replace(json.dumps(history, allow_nan=False, separators=(",", ":")).encode(), generation)
        # A public outage must not lose the private observation. Never stamp an
        # earlier observation with the generation of a newer public object.
        existing, public_generation = public.read()
        if existing is not None and _clock(existing["observed_at"]) >= now:
            raise ValueError("Public observation is already newer")
        public.replace(payload, public_generation)
    return snapshot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--publish", action="store_true", help="Persist history and replace status.json")
    modes.add_argument("--check-sources", action="store_true", help="Validate live evidence without storage")
    args = parser.parse_args()
    from src.ingestion.monitor_sources import observe

    history = status = None
    if not args.check_sources:
        private = os.getenv("MONITOR_HISTORY_BUCKET")
        public = os.getenv("MONITOR_STATUS_BUCKET")
        if not private or not public or private == public:
            parser.error("Configure separate private history and status buckets")
        from google.cloud import storage

        client = storage.Client()
        history = StatusObject(client.bucket(private), "history-v1.json")
        status = StatusObject(client.bucket(public), "status.json")
    snapshot = run_check(history, status, observe, lambda: datetime.now(timezone.utc), publish=args.publish)
    print("Published" if args.publish else "Dry run", snapshot["observed_at"], snapshot["health"],
          "expires", snapshot["expires_at"], "attempts", len(snapshot["history"]["attempts"]))
    if "monitor_source_unavailable" in snapshot["reasons"]:
        raise SystemExit("Incomplete provider access. Check observer permissions and source availability.")


if __name__ == "__main__":
    main()
