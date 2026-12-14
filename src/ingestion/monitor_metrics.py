"""Historical collector metrics shared by public and desktop status views."""

import re
from datetime import datetime, time, timedelta, timezone
from statistics import median

from src.app.dashboard_market import get_ny_timezone
from src.ingestion.monitor_evidence import is_preview, last_verified, parse_iso
from src.ingestion.monitor_health import _clock, _instant

WINDOWS = (7, 30, 90)
SLOT_OUTCOMES = ("passed", "failed", "missed", "overdue", "pending", "unknown")
PUBLICATION_OUTCOMES = ("passed", "failed", "pending", "unknown", "skipped")
DURATIONS = ("collection", "inference", "research", "execution", "end_to_end")
VOLUME_FIELDS = ("new_articles", "linked_articles", "edited_articles", "scored_articles")
TICKER_FIELDS = ("configured", "queried", "zero_fetched", "zero_new", "capped", "recovered_articles")


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _sum_measured(values):
    values = list(values)
    return sum(values) if values and None not in values else None


def _rate(numerator, denominator):
    return numerator / denominator if numerator is not None and denominator else None


def _duration_summary(samples):
    ordered = sorted(samples)
    if not ordered:
        return {"samples": 0, "median_s": None, "p95_s": None}
    rank = (95 * len(ordered) + 99) // 100
    return {"samples": len(ordered), "median_s": median(ordered), "p95_s": ordered[rank - 1]}


def _seconds(start, finish, now):
    if start is not None and finish is not None and start <= finish <= now:
        return (finish - start).total_seconds()
    return None


def _publication(item, now):
    stages = item["stages"]
    snapshot = stages.get("snapshot", {})
    if snapshot.get("state") == "skipped" and snapshot.get("reason") == "snapshot_unchanged":
        return "skipped", None
    revision = snapshot.get("revision")
    if snapshot.get("state") != "passed" or not isinstance(revision, str):
        return None, None
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        return None, None
    publication = stages.get("publication", {})
    state = publication.get("state")
    verified_at = _instant(publication.get("finished_at"))
    if state == "passed" and verified_at is not None and verified_at <= now:
        return "passed", revision
    if state == "failed" or stages.get("checks", {}).get("state") == "failed":
        return "failed", revision
    if state in ("pending", "running"):
        return "pending", revision
    return "unknown", revision


def _collection_times(telemetry, collection, now):
    start = parse_iso(telemetry.get("started_at")) or _instant(collection.get("started_at"))
    finish = parse_iso(telemetry.get("collection_finished_at")) or _instant(collection.get("finished_at"))
    # Schema v1 records collection elapsed time but lacks a separate finish timestamp.
    if finish is None and start is not None and telemetry.get("schema_version", 1) == 1:
        elapsed = telemetry.get("durations_s", {}).get("collect")
        report_finish = parse_iso(telemetry.get("finished_at"))
        limit = _seconds(start, report_finish, now)
        if limit is not None and type(elapsed) in (int, float) and 0 <= elapsed <= limit:
            finish = start + timedelta(seconds=elapsed)
    return start, finish


def _volume(telemetry, stages, unchanged):
    totals = telemetry.get("totals", {})
    collected = stages.get("collection", {}).get("counts", {})
    classification = stages.get("classification", {}).get("counts", {})
    new = _count(totals.get("new_ids", collected.get("new_ids")))
    linked = _count(totals.get("linked_articles", collected.get("linked_articles")))
    if linked is None and totals.get("linked_existing", collected.get("linked_existing")) == 0:
        linked = 0
    edited = _count(totals.get("edited_ids"))
    scored = _count(totals.get("classified_new", classification.get("new_scored")))
    if unchanged and stages.get("collection", {}).get("state") == "passed":
        # A successful no-change check confirms there were no archive modifications.
        new = linked = edited = 0
    if new == 0:
        scored = 0
    elif new is None or (scored is not None and scored > new):
        scored = None
    return dict(zip(VOLUME_FIELDS, (new, linked, edited, scored)))


def _ticker(telemetry):
    by_ticker = telemetry.get("by_ticker")
    if not by_ticker:
        return None
    queried, zero_fetched, zero_new, capped = [], [], [], []
    for stats in by_ticker.values():
        fetched = _count(stats.get("fetched_rows"))
        new = _count(stats.get("new_articles"))
        did_query = stats.get("queried")
        if did_query is None and fetched:
            did_query = True
        queried.append(int(did_query) if type(did_query) is bool else None)
        if did_query is False:
            zero_fetched.append(0)
            zero_new.append(0)
        else:
            zero_fetched.append(int(fetched == 0) if did_query and fetched is not None else None)
            zero_new.append(int(new == 0) if did_query and new is not None else None)
        capped_days = stats.get("capped_days")
        capped.append(int(bool(capped_days)) if isinstance(capped_days, list) else None)
    return {
        "configured": len(by_ticker), "queried": _sum_measured(queried),
        "zero_fetched": _sum_measured(zero_fetched), "zero_new": _sum_measured(zero_new),
        "capped": _sum_measured(capped),
        "recovered_articles": _count(telemetry.get("totals", {}).get("recovered_new")),
    }


def _stage_durations(item, collection_times, now):
    stages = item["stages"]
    telemetry = item.get("telemetry") or {}
    collection = stages.get("collection", {})
    classification = stages.get("classification", {})
    inference = telemetry.get("classification") or {}
    research = stages.get("research", {})
    run = item["run"]
    extra = item.get("extra") or {}
    durations = {}
    if collection.get("state") in ("passed", "failed"):
        durations["collection"] = _seconds(*collection_times, now)
    if classification.get("state") in ("passed", "failed"):
        start = _instant(inference.get("started_at") or classification.get("started_at"))
        finish = _instant(inference.get("finished_at") or classification.get("finished_at"))
        durations["inference"] = _seconds(start, finish, now)
    if research.get("state") in ("passed", "failed"):
        durations["research"] = _seconds(_instant(research.get("started_at")),
                                         _instant(research.get("finished_at")), now)
    if run.get("status") == "completed":
        durations["execution"] = _seconds(_instant(extra.get("started_at") or run.get("createdAt")),
                                          _instant(extra.get("finished_at") or run.get("updatedAt")), now)
    return {name: value for name, value in durations.items() if value is not None}


def _record_attempts(dates, attempts, now, zone):
    by_revision = {}
    for started, item in attempts:
        date = started.astimezone(zone).date()
        state, revision = _publication(item, now)
        if revision:
            # A revision belongs to its first committed attempt. Reconciled
            # terminal evidence for that revision supersedes incomplete evidence.
            rows = by_revision.setdefault(revision, [])
            rows.append((date, state, item))
        stages = item["stages"]
        telemetry = item.get("telemetry") or {}
        times = _collection_times(telemetry, stages.get("collection", {}), now)
        day = dates.get(date)
        if day is not None:
            day["observed"] = True
            if state == "skipped":
                day["publications"].append(state)
            for name, value in _stage_durations(item, times, now).items():
                day["durations"][name].append(value)
            if (ticker := _ticker(telemetry)) is not None:
                day["ticker"].append(ticker)
        if state == "skipped" and times[1] is not None and times[1] <= now:
            collected = dates.get(times[1].astimezone(zone).date())
            if collected is not None:
                collected["volume"].append(_volume(telemetry, stages, unchanged=True))

    for rows in by_revision.values():
        origin_date, _, origin = rows[0]
        origin_stages = origin["stages"]
        telemetry = origin.get("telemetry") or {}
        _, finished = _collection_times(telemetry, origin_stages.get("collection", {}), now)
        collection_known = finished is not None and finished <= now
        collection_date = finished.astimezone(zone).date() if collection_known else origin_date
        if (collected := dates.get(collection_date)) is not None:
            volume = (_volume(telemetry, origin_stages, unchanged=False) if collection_known
                      else dict.fromkeys(VOLUME_FIELDS))
            collected["volume"].append(volume)
        if origin_date not in dates:
            continue
        status = min((state for _, state, _ in rows), key=PUBLICATION_OUTCOMES.index)
        day = dates[origin_date]
        day["publications"].append(status)
        for _, state, item in rows:
            if state == "passed":
                verified = _instant(item["stages"]["publication"].get("finished_at"))
                if (elapsed := _seconds(_instant(item.get("invoked_at")), verified, now)) is not None:
                    day["durations"]["end_to_end"].append(elapsed)
                    break


def _freshness(history, attempts, now):
    verified = history.get("last_verified") or last_verified([item for _, item in attempts])
    collected = _instant(verified.get("collection_finished_at"))
    published = _instant(verified.get("published_at"))
    if collected is None or published is None or not collected <= published <= now:
        return {"age_s": None, "latest_article_at": None}
    checked = _instant(verified.get("unchanged_checked_at"))
    article = _instant(verified.get("latest_article_at"))
    anchor = checked if checked is not None and collected <= checked <= now else collected
    return {
        "age_s": _seconds(anchor, now, now),
        "latest_article_at": article.isoformat().replace("+00:00", "Z") if article is not None and article <= now else None,
    }


def _range(days, freshness):
    schedule = {state: sum(day["slot"] == state for day in days) for state in SLOT_OUTCOMES}
    known = sum(schedule[state] for state in SLOT_OUTCOMES[:4])
    schedule.update(elapsed=sum(schedule.values()), known=known, rate=_rate(schedule["passed"], known),
                    deadline_missed=sum(day["deadline_missed"] for day in days))
    publication = {state: sum(day["publications"].count(state) for day in days) for state in PUBLICATION_OUTCOMES}
    terminal = publication["passed"] + publication["failed"]
    publication.update(terminal=terminal, rate=_rate(publication["passed"], terminal))
    volumes = [row for day in days for row in day["volume"]]
    new = _sum_measured(row["new_articles"] for row in volumes)
    scored = _sum_measured(row["scored_articles"] for row in volumes)
    ticker = [row for day in days for row in day["ticker"]]
    observed = [day["date"] for day in days if day["observed"]]
    return {
        "start_date": days[0]["date"], "end_date": days[-1]["date"],
        "coverage_start_date": observed[0] if observed else None,
        "coverage_end_date": observed[-1] if observed else None,
        "scheduled": schedule, "publication": publication,
        "classification": {"new_articles": new, "scored_articles": scored, "rate": _rate(scored, new)},
        "ticker": {key: _sum_measured(row[key] for row in ticker) for key in TICKER_FIELDS},
        "durations": {key: _duration_summary(value for day in days for value in day["durations"][key])
                      for key in DURATIONS},
        "freshness": freshness,
    }


def metrics(history, now):
    """Summarize New York dates with evidence gaps, including today's partial day."""
    now = _clock(now)
    zone = get_ny_timezone()
    today = now.astimezone(zone).date()
    slots = {instant: slot for key, slot in history.get("slots", {}).items()
             if (instant := _instant(key)) is not None and instant <= now}
    attempts = []
    for item in history.get("attempts", {}).values():
        if is_preview(item):
            continue
        started = (_instant(item.get("invoked_at")) or _instant(item.get("extra", {}).get("started_at"))
                   or _instant(item["run"].get("createdAt")))
        if started is not None and started <= now:
            attempts.append((started, item))
    attempts.sort(key=lambda pair: pair[0])
    coverage = [date.astimezone(zone).date() for date in slots]
    if attempts:
        coverage.append(attempts[0][0].astimezone(zone).date())
    first_covered = min(coverage) if coverage else None

    dates = {}
    for offset in reversed(range(max(WINDOWS))):
        date = today - timedelta(days=offset)
        due = datetime.combine(date, time(18, 30, tzinfo=zone)).astimezone(timezone.utc)
        evidence = slots.get(due, {})
        state = evidence.get("state", "unknown")
        if state == "running":
            state = "pending"
        elif state not in SLOT_OUTCOMES:
            state = "unknown"
        elapsed = due <= now and first_covered is not None and date >= first_covered
        dates[date] = {
            "date": date.isoformat(), "slot": state if elapsed else None,
            "observed": elapsed and state != "unknown",
            "deadline_missed": elapsed and (state == "overdue" or evidence.get("overdue") is True),
            "publications": [], "volume": [], "ticker": [], "durations": {key: [] for key in DURATIONS},
        }

    _record_attempts(dates, attempts, now, zone)
    days = list(dates.values())
    freshness = _freshness(history, attempts, now)
    return {
        "daily": [{"date": day["date"], "latency": _duration_summary(day["durations"]["end_to_end"]),
                   **{key: _sum_measured(row[key] for row in day["volume"]) for key in VOLUME_FIELDS[:3]}}
                  for day in days],
        "ranges": {str(size): _range(days[-size:], freshness) for size in WINDOWS},
    }
