"""Independent observer. Only this entry point can write monitoring objects."""
import argparse
from datetime import datetime, timezone
from http.client import HTTPSConnection
import json
import os

from src.ingestion.monitor_export import build_snapshot, encode_snapshot
from src.ingestion.monitor_health import _clock
from src.ingestion.monitor_history import reconcile
from src.ingestion.monitor_metrics import metrics
from src.ingestion.monitor_summary import history_summary
from src.ingestion.monitor_reader import STATUS_HOST


class StatusObject:
    """Use the Worker to access exactly one R2 object with conditional writes."""

    def __init__(self, name, token):
        self.path = "/" + name
        self.token = token

    def _request(self, method, body=None, **conditions):
        # Never follow redirects or pass the observer credential to another host.
        connection = HTTPSConnection(STATUS_HOST, timeout=30)
        try:
            connection.request(method, self.path, body=body, headers={
                "Authorization": "Bearer " + self.token, "Content-Type": "application/json",
                "User-Agent": "NewsStatusObserver/1", **conditions,
            })
            response = connection.getresponse()
            return response.status, response.getheader("ETag"), response.read()
        finally:
            connection.close()

    def read(self):
        status, etag, data = self._request("GET")
        if status == 404:
            return None, None
        if status != 200 or not etag:
            raise RuntimeError(f"R2 read failed for {self.path} (HTTP {status})")
        return json.loads(data), etag

    def replace(self, payload, etag):
        condition = {"If-None-Match": "*"} if etag is None else {"If-Match": etag}
        status, _, _ = self._request("PUT", payload, **condition)
        if status == 412:
            raise RuntimeError("R2 object changed during observation. Retry with a fresh read.")
        if status != 204:
            raise RuntimeError(f"R2 write failed for {self.path} (HTTP {status})")


def run_check(private, public, observe, clock, *, publish=False):
    """On an ETag conflict stop. A retry must start with fresh reads."""
    previous, etag = private.read() if private is not None else (None, None)
    reading = observe(previous or {})
    now = _clock(clock())
    history = reconcile(previous, reading, now)
    if history is previous:
        raise ValueError("Observer clock did not advance")
    if history["unavailable"]:
        print("Unavailable sources", ", ".join(history["unavailable"]))
    summary, scheduler, verified = history_summary(history, now)
    snapshot = build_snapshot(history, now, summary, scheduler, verified, metrics(history, now))
    payload = encode_snapshot(snapshot)
    if publish:
        private.replace(json.dumps(history, allow_nan=False, separators=(",", ":")).encode(), etag)
        # A public outage must not lose the private observation. Never stamp an
        # earlier observation with the ETag of a newer public object.
        existing, public_etag = public.read()
        if existing is not None and _clock(existing["observed_at"]) >= now:
            raise ValueError("Public observation is already newer")
        public.replace(payload, public_etag)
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
        token = os.getenv("MONITOR_R2_TOKEN")
        if not token:
            parser.error("Set MONITOR_R2_TOKEN or use --check-sources")
        history = StatusObject("history-v1.json", token)
        status = StatusObject("status.json", token)
    snapshot = run_check(history, status, observe, lambda: datetime.now(timezone.utc), publish=args.publish)
    print("Published" if args.publish else "Dry run", snapshot["observed_at"], snapshot["health"],
          "expires", snapshot["expires_at"], "attempts", len(snapshot["history"]["attempts"]))
    if "monitor_source_unavailable" in snapshot["reasons"]:
        raise SystemExit("Incomplete provider access. Check observer permissions and source availability.")


if __name__ == "__main__":
    main()
