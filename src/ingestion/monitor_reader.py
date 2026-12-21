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


def _diagnostics(snapshot):
    """Summarize the validated public sections at the same instant as the web view."""
    if "incidents" in snapshot:
        rows = snapshot["incidents"]
        active = [row for row in rows if not row["recovered_at"]]
        resolved = [(parse_iso(row["recovered_at"]) - parse_iso(row["detected_at"])).total_seconds()
                    for row in rows if row["recovered_at"]]
        yield f"Incidents at last check · {len(active)} open · {len(resolved)} resolved"
        for row in active:
            age = parse_iso(snapshot["observed_at"]) - parse_iso(row["detected_at"])
            yield f"{row['stage'].capitalize()} · {row['reason'].replace('_', ' ')} · open for {age.total_seconds() / 60:.1f} min"
        if resolved:
            yield f"Mean time to recovery · {sum(resolved) / len(resolved) / 60:.1f} min"
    model = snapshot.get("model")
    if model:
        labels = {"review": "Review shift", "building_baseline": "Building baseline", "stable": "Within threshold"}
        for row in model["revisions"]:
            yield (f"FinBERT {row['revision'][:8]} · {model['day']} New York · {labels[row['state']]} · "
                   f"{row['scored']:,} new scores · {row['missing_scores']:,} missing")
    resources = snapshot.get("resources")
    if resources:
        latest = resources["attempts"][0]
        requests = latest["requests"]
        usage = f"{requests:,} HTTP requests" if requests is not None else "Request count unavailable"
        yield f"Resource usage · Attempt #{latest['sequence']} · {usage}"
        estimate = resources["estimate"]
        if estimate:
            yield (f"30-day estimate · {estimate['per_1000_new_articles']:.6g} {estimate['currency']} "
                   f"per 1,000 new articles · rates dated {estimate['rate_date']}")
        else:
            yield "Cost estimate unavailable"


def status_text(payload, now, failed=False):
    snapshot = read_snapshot(payload, now)
    if not snapshot["observed_at"]:
        return "Unknown · No valid observation available"
    state = "Unknown · Request failed · Cached" if failed else snapshot["health"].capitalize()
    if "snapshot_expired" in snapshot["reasons"]:
        state += " · Expired"
    lines = [f"{state} · Checked {_stamp(snapshot['observed_at'])}",
             f"Last verified publication · {_stamp(snapshot['last_verified']['published_at'])}",
             f"Next scheduled run · {_stamp(snapshot['next_due_at'])}",
             *_diagnostics(snapshot)]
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
