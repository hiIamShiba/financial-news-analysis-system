"""Desktop view of the same public observation consumed by the status page."""
from urllib.request import Request, urlopen

from src.ingestion.monitor_evidence import VN, parse_iso
from src.ingestion.monitor_export import read_snapshot


STATUS_HOST = "financial-news-status.tuthephong4629.workers.dev"
STATUS_URL = f"https://{STATUS_HOST}/status.json"


def fetch_status():
    """Fetch only the public object, independently of private provider reads."""
    try:
        request = Request(STATUS_URL, headers={"User-Agent": "NewsStatusDesktop/1"})
        with urlopen(request, timeout=10) as response:
            return response.read()
    except (OSError, ValueError):
        return None


def _stamp(value):
    instant = parse_iso(value)
    return instant.astimezone(VN).strftime("%d %b %Y %H:%M ICT") if instant else "unavailable"


def _fraction(part, total):
    if part is None or total is None:
        return "unavailable"
    return f"{part}/{total}" if total else "no eligible observations"


def status_text(payload, now, failed=False):
    snapshot = read_snapshot(payload, now)
    if not snapshot["observed_at"]:
        return "Unknown · No valid observation available"
    state = "Unknown · Request failed · Cached" if failed else snapshot["health"].capitalize()
    if "snapshot_expired" in snapshot["reasons"]:
        state += " · Expired"
    lines = [f"{state} · Checked {_stamp(snapshot['observed_at'])}",
             f"Last verified publication · {_stamp(snapshot['last_verified']['published_at'])}",
             f"Next scheduled run · {_stamp(snapshot['next_due_at'])}"]
    for days in ("30", "7", "90"):
        window = snapshot["ranges"][days]
        slots = window["scheduled"]
        pub = window["publication"]
        classification = window["classification"]
        latency = window["durations"]["end_to_end"]
        ticker = window["ticker"]
        lines.extend([
            "", f"{days} New York dates · {window['start_date']} to {window['end_date']}",
            f"Scheduled success {_fraction(slots['passed'], slots['known'])} · "
            f"Observed {_fraction(slots['known'], slots['elapsed'])} · "
            f"{slots['unknown']} unknown · {slots['pending']} pending · {slots['missed']} missed",
            f"Published {_fraction(pub['passed'], pub['terminal'])} · "
            f"{pub['unknown']} unknown · {pub['pending']} pending · {pub['skipped']} skipped",
            "Classification " + ("No new articles" if classification["new_articles"] == 0 else
                                 _fraction(classification["scored_articles"], classification["new_articles"])),
            f"Ticker queries {_fraction(ticker['queried'], ticker['configured'])}",
            (f"End to end · median {latency['median_s']:.1f}s · p95 {latency['p95_s']:.1f}s · "
             f"{latency['samples']} samples" if latency["samples"] else "End to end · no eligible observations"),
        ])
    return "\n".join(lines)
