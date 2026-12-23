"""Independent observer. Only this entry point can write monitoring objects."""
import argparse
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
import json
import os
import time

from src.ingestion.monitor_export import build_snapshot, encode_snapshot
from src.ingestion.monitor_health import _clock
from src.ingestion.monitor_history import reconcile
from src.ingestion.monitor_incidents import update_incidents
from src.ingestion.monitor_metrics import metrics
from src.ingestion.monitor_model import build_model
from src.ingestion.monitor_resources import build_resources
from src.ingestion.monitor_summary import history_summary
from src.ingestion.monitor_reader import STATUS_HOST


class StatusObject:
    """Use the Worker to access exactly one R2 object with conditional writes."""

    def __init__(self, name, token):
        self.path = "/" + name
        self.token = token

    def _request(self, method, body=None, **conditions):
        # Never follow redirects or pass the observer credential to another host.
        for attempt in range(3):
            connection = HTTPSConnection(STATUS_HOST, timeout=30)
            try:
                connection.request(method, self.path, body=body, headers={
                    "Authorization": "Bearer " + self.token, "Content-Type": "application/json",
                    "User-Agent": "NewsStatusObserver/1", **conditions,
                })
                response = connection.getresponse()
                status = response.status
                etag = response.getheader("ETag")
                data = response.read()
                if status >= 500 and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                return status, etag, data
            except (OSError, HTTPException):
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)
            finally:
                connection.close()

    def read(self, *, tolerate_corrupt=False):
        status, etag, data = self._request("GET")
        if status == 404:
            return None, None
        if status != 200 or not etag:
            raise RuntimeError(f"R2 read failed for {self.path} (HTTP {status})")
        try:
            parsed = json.loads(data)
        except ValueError:
            if tolerate_corrupt:
                return None, etag
            raise
        if tolerate_corrupt and (not isinstance(parsed, dict) or not parsed.get("observed_at")):
            return None, etag
        return parsed, etag

    def replace(self, payload, etag):
        condition = {"If-None-Match": "*"} if etag is None else {"If-Match": etag}
        status, _, _ = self._request("PUT", payload, **condition)
        if status == 412:
            raise RuntimeError("R2 object changed during observation. Retry with a fresh read.")
        if status != 204:
            raise RuntimeError(f"R2 write failed for {self.path} (HTTP {status})")


def run_check(private, public, observe, clock, *, publish=False, core_only=False, resource_rates=None):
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
    # Keep recording transitions in private history during a public reader rollout.
    incidents = update_incidents(history, snapshot)
    if not core_only:
        sections = {
            "incidents": incidents,
            "model": build_model(history, now),
            "resources": build_resources(history, now, rates=resource_rates),
        }
        snapshot.update({name: value for name, value in sections.items() if value is not None})
    payload = encode_snapshot(snapshot)
    if publish:
        private.replace(json.dumps(history, allow_nan=False, separators=(",", ":")).encode(), etag)
        # A public outage must not lose the private observation. Never stamp an
        # earlier observation with the ETag of a newer public object.
        try:
            existing, public_etag = public.read(tolerate_corrupt=True)
        except TypeError:
            # Support test doubles whose read() takes no keyword arguments.
            existing, public_etag = public.read()
        if isinstance(existing, dict) and existing.get("observed_at"):
            try:
                existing_at = _clock(existing["observed_at"])
            except ValueError:
                existing_at = None
            if existing_at is not None and existing_at >= now:
                raise ValueError("Public observation is already newer")
        public.replace(payload, public_etag)
    return snapshot


def review_incidents(private):
    """List persisted observations for manual review without polling providers or writing."""
    history, _ = private.read()
    monitor = (history or {}).get("incident_monitor", {})
    slots = monitor.get("review", {})
    print("Recorded daily slots", len(slots), "· Review at least 14 before enabling alerts")
    print("Slot (UTC)             Checks  Incomplete  Gaps  Opened  Recovered")
    for slot, row in sorted(slots.items()):
        stamp = _clock(slot).strftime("%Y-%m-%d %H:%M")
        print(f"{stamp} {row['checks']:12d} {row['incomplete_checks']:11d} {row['observation_gaps']:5d} "
              f"{row['opened']:7d} {row['recovered']:10d}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--publish", action="store_true", help="Persist history and replace status.json")
    modes.add_argument("--check-sources", action="store_true", help="Validate live evidence without storage")
    modes.add_argument("--review-incidents", action="store_true", help="Read private per-slot observation counts only")
    parser.add_argument("--core-only", action="store_true", help="Omit optional sections for older readers")
    args = parser.parse_args()
    from src.ingestion.monitor_sources import observe

    history = status = None
    if not args.check_sources:
        token = os.getenv("MONITOR_R2_TOKEN")
        if not token:
            parser.error("Set MONITOR_R2_TOKEN or use --check-sources")
        history = StatusObject("history-v1.json", token)
        if args.review_incidents:
            review_incidents(history)
            return
        status = StatusObject("status.json", token)
    rates = None
    if not args.core_only and os.getenv("MONITOR_RESOURCE_RATES"):
        try:
            rates = json.loads(os.environ["MONITOR_RESOURCE_RATES"])
        except ValueError:
            print("Ignoring malformed resource rates. No cost estimate will be published.")
    snapshot = run_check(history, status, observe, lambda: datetime.now(timezone.utc),
                         publish=args.publish, core_only=args.core_only, resource_rates=rates)
    print("Published" if args.publish else "Dry run", snapshot["observed_at"], snapshot["health"],
          "expires", snapshot["expires_at"], "attempts", len(snapshot["history"]["attempts"]))
    if "monitor_source_unavailable" in snapshot["reasons"]:
        raise SystemExit("Incomplete provider access. Check observer permissions and source availability.")


if __name__ == "__main__":
    main()
