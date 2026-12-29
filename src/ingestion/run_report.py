"""Structured per-run telemetry, anomaly detection, and summaries for Finnhub collection."""
import json
from bisect import bisect_right
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from math import fsum
from pathlib import Path
from statistics import median

from .snapshot import atomic_text_writer

SCHEMA_VERSION = 2
VN = timezone(timedelta(hours=7))
SENTIMENT_LABELS = ("Positive", "Neutral", "Negative")
PUBLISHED_MODEL = "PhongTuThe/finbert-financial-sentiment"
SCORE_CUTS = tuple(step / 10 for step in range(1, 10))
API_RETRY_WARN_THRESHOLD = 5
ZERO_NEW_WARN_MIN_TICKERS = 3


def _parse_run_id(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return text


def execution_identity(env):
    """Read the provider identity and normalize attempt numbers to start at one."""
    source = env.get("MONITOR_SOURCE")
    if not source:
        if env.get("CLOUD_RUN_EXECUTION"):
            source = "cloud_run"
        elif env.get("GITHUB_RUN_ID"):
            source = "github"
        else:
            source = "local"
    execution_id = env.get("MONITOR_EXECUTION_ID")
    attempt = env.get("MONITOR_ATTEMPT")
    first_attempt = 1
    trigger = env.get("MONITOR_TRIGGER")
    if source == "cloud_run":
        execution_id = execution_id or env.get("CLOUD_RUN_EXECUTION")
        if attempt is None:
            attempt = env.get("CLOUD_RUN_TASK_ATTEMPT")
            if attempt is None or attempt == "":
                attempt = "0"
            first_attempt = 0
    elif source == "github":
        execution_id = execution_id or env.get("GITHUB_RUN_ID")
        if attempt is None:
            attempt = env.get("GITHUB_RUN_ATTEMPT") or 1
        if not trigger:
            trigger = {"schedule": "scheduled", "workflow_dispatch": "manual"}.get(
                env.get("GITHUB_EVENT_NAME")
            )
    elif source == "local":
        trigger = trigger or "local"

    try:
        number = int(attempt)
        attempt = number - first_attempt + 1 if number >= first_attempt else None
    except (TypeError, ValueError):
        attempt = None
    scheduled_at = env.get("MONITOR_SCHEDULED_AT")
    if scheduled_at:
        try:
            if scheduled_at.endswith("Z"):
                scheduled_at = scheduled_at[:-1] + "+00:00"
            instant = datetime.fromisoformat(scheduled_at)
            scheduled_at = instant.isoformat() if instant.utcoffset() is not None else None
        except ValueError:
            scheduled_at = None
    return {
        "source": source,
        "execution_id": execution_id or None,
        "attempt": attempt,
        "trigger": trigger if trigger in {"scheduled", "manual", "local"} else None,
        "scheduled_at": scheduled_at or None,
    }


def _history_key(report):
    if report.get("schema_version") == SCHEMA_VERSION:
        source, execution_id, attempt = (
            report.get(field) for field in ("source", "execution_id", "attempt")
        )
        if source and execution_id and type(attempt) is int and attempt > 0:
            return source, str(execution_id), attempt
    elif report.get("schema_version") in (None, 1) and report.get("run_id") is not None:
        return "legacy", str(report["run_id"])
    return None


def valid_prediction(row):
    score = row.get("sentiment_score")
    return (
        row.get("sentiment") in SENTIMENT_LABELS
        and type(score) in (int, float)
        and 0 <= score <= 1
    )


def _is_weekend(day_str):
    try:
        return date.fromisoformat(str(day_str)[:10]).weekday() >= 5
    except ValueError:
        return False


def _is_market_holiday(day_str):
    try:
        from src.app.dashboard_market import is_us_market_holiday

        return is_us_market_holiday(date.fromisoformat(str(day_str)[:10]))
    except ValueError:
        return False


def _new_york_start(report):
    """Use the execution clock so 18:30 ET runs are not shifted to tomorrow."""
    stamp = report.get("started_at") or report.get("collection_finished_at") or report.get("finished_at")
    if isinstance(stamp, str) and stamp.strip():
        text = stamp.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
            if dt.utcoffset() is not None:
                from src.app.dashboard_market import get_ny_timezone

                return dt.astimezone(get_ny_timezone())
        except ValueError:
            pass
    return None


def _volume_period(report):
    start = _new_york_start(report)
    if start is None:
        return report.get("window", {}).get("to", ""), True
    # A recovery before the daily collection contributes IDs to today's
    # total, but cannot yet be compared with a completed collection day.
    partial = report.get("trigger") == "manual" and start.time() < time(18, 30)
    return start.date().isoformat(), not partial


def snapshot_baseline(articles):
    """Capture article IDs and ticker memberships prior to a collection run."""
    before_ids = set(articles.keys())
    before_links = {key: set(row.get("affected_tickers", ())) for key, row in articles.items()}
    return before_ids, before_links


def build_collection_report(
    before_ids,
    before_links,
    articles,
    *,
    tickers,
    window_from,
    window_to,
    day_stats,
    api_stats,
    started_at,
    duration_s,
    run_id=None,
    event=None,
    identity=None,
    collection_finished_at=None,
):
    """Build a structured collection report from pre/post archive state and day stats."""
    new_ids = sorted(set(articles.keys()) - before_ids)
    new_id_set = set(new_ids)

    pub_dates = Counter()
    for key in new_ids:
        pub = str(articles[key].get("pubDate") or "")
        day_key = pub[:10] if len(pub) >= 10 else "unknown"
        pub_dates[day_key] += 1
    by_pub_date = dict(sorted(pub_dates.items()))

    latest = max((row.get("pubDate") or "" for row in articles.values()), default="")
    try:
        latest_article_at = datetime.strptime(latest, "%Y-%m-%d %H:%M:%S").replace(tzinfo=VN).isoformat()
    except ValueError:
        latest_article_at = None

    existing_added_links = 0
    linked_articles = 0
    existing_links_by_ticker = Counter()
    for key in before_ids:
        row = articles.get(key)
        if not row:
            continue
        prev = before_links.get(key, set())
        if set(row.get("affected_tickers", ())) - prev:
            linked_articles += 1
        for sym in row.get("affected_tickers", ()):
            if sym not in prev:
                existing_added_links += 1
                existing_links_by_ticker[sym] += 1

    new_by_ticker = Counter()
    for key in new_id_set:
        for sym in articles[key].get("affected_tickers", ()):
            new_by_ticker[sym] += 1

    by_ticker = {}
    for sym in tickers:
        fetched_rows = sum(day.get("fetched", {}).get(sym, 0) for day in day_stats)
        capped_days = sorted({day["day"] for day in day_stats if sym in day.get("capped", ())})
        recovered_new = sum(day.get("recovered", {}).get(sym, {}).get("new", 0) for day in day_stats)
        recovered_linked = sum(day.get("recovered", {}).get(sym, {}).get("linked", 0) for day in day_stats)
        by_ticker[sym] = {
            "queried": any(sym in day.get("fetched", {}) for day in day_stats),
            "fetched_rows": fetched_rows,
            "new_articles": new_by_ticker[sym],
            "linked_existing": existing_links_by_ticker[sym],
            "capped_days": capped_days,
            "recovered_new": recovered_new,
            "recovered_linked": recovered_linked,
        }

    totals = {
        "archive_ids": len(articles),
        "new_ids": len(new_ids),
        "linked_existing": existing_added_links,
        "linked_articles": linked_articles,
        "classified": 0,
        "classified_new": 0,
        "edited_ids": 0,
        "reclassified_edited": 0,
        "capped_ticker_days": sum(len(info["capped_days"]) for info in by_ticker.values()),
        "recovered_new": sum(info["recovered_new"] for info in by_ticker.values()),
        "recovered_linked": sum(info["recovered_linked"] for info in by_ticker.values()),
    }

    collect_s = round(float(duration_s), 2)
    if identity is None:
        env = {"GITHUB_EVENT_NAME": event}
        if run_id is not None:
            env["GITHUB_RUN_ID"] = str(run_id)
        identity = execution_identity(env)
    return {
        "schema_version": SCHEMA_VERSION,
        **identity,
        "run_id": _parse_run_id(run_id),
        "event": event or None,
        "started_at": started_at,
        "collection_finished_at": collection_finished_at,
        "latest_article_at": latest_article_at,
        "finished_at": None,
        "durations_s": {"collect": collect_s, "inference": 0.0, "total": collect_s},
        "window": {"from": str(window_from), "to": str(window_to)},
        "totals": totals,
        "by_pub_date": by_pub_date,
        "by_ticker": by_ticker,
        "sentiment_new": {"Positive": 0, "Neutral": 0, "Negative": 0, "avg_score": None},
        "top_publishers": [],
        "notable_headlines": [],
        "api": dict(api_stats or {}),
        "anomalies": [],
        "_new_ids": new_ids,
    }


def _select_notable_headlines(articles, batch_ids):
    rows = []
    for key in batch_ids:
        row = articles.get(key)
        if not row:
            continue
        score = row.get("sentiment_score")
        numeric_score = float(score) if isinstance(score, (int, float)) else 0.0
        rows.append((key, row, numeric_score))

    selected_ids = []
    seen = set()

    def take(candidates, limit):
        count = 0
        for key, _row, _score in candidates:
            if key in seen:
                continue
            seen.add(key)
            selected_ids.append(key)
            count += 1
            if count >= limit or len(selected_ids) >= 8:
                break

    positives = sorted(
        (item for item in rows if item[1].get("sentiment") == "Positive"),
        key=lambda item: (-item[2], item[0]),
    )
    negatives = sorted(
        (item for item in rows if item[1].get("sentiment") == "Negative"),
        key=lambda item: (-item[2], item[0]),
    )
    multi_ticker = sorted(
        (item for item in rows if len(item[1].get("affected_tickers", ())) >= 2),
        key=lambda item: (-len(item[1].get("affected_tickers", ())), -item[2], item[0]),
    )

    take(positives, 3)
    if len(selected_ids) < 8:
        take(negatives, 3)
    if len(selected_ids) < 8:
        take(multi_ticker, 2)

    result = []
    for key in selected_ids[:8]:
        row = articles[key]
        title = str(row.get("title") or "").strip()
        if len(title) > 180:
            title = title[:177].rstrip() + "..."
        score = row.get("sentiment_score")
        result.append({
            "id": key,
            "title": title,
            "tickers": list(row.get("affected_tickers", ())),
            "sentiment": row.get("sentiment"),
            "score": round(float(score), 4) if isinstance(score, (int, float)) else None,
            "publisher": row.get("publisher") or "",
            "pubDate": row.get("pubDate") or "",
            "link": row.get("link") or "",
        })
    return result


def _has_verified_classification(report):
    check = report.get("classification") or {}
    return check.get("state") in ("passed", "skipped") and check.get("ids_match") is True


def detect_anomalies(report, history=()):
    """Identify capped feeds, zero-volume tickers, rolling volume drops, and API retries."""
    anomalies = []
    current_day, compare_volume = _volume_period(report)
    is_weekend = _is_weekend(current_day)
    is_holiday = _is_market_holiday(current_day)
    is_quiet_day = is_weekend or is_holiday
    by_ticker = report.get("by_ticker", {})
    current_verified = _has_verified_classification(report)
    is_manual = report.get("trigger") == "manual"
    start = _new_york_start(report)

    current_key = _history_key(report)
    # Each committed run counts only new IDs. A manual recovery and a
    # scheduled collection can split one New York day's additions.
    daily = {}
    completed_days = set()
    earlier_verified_added = set()
    for prior in history:
        if current_key is not None and _history_key(prior) == current_key:
            continue
        prior_day, complete = _volume_period(prior)
        if not prior_day or not current_day or prior_day > current_day or _is_weekend(prior_day) != is_weekend:
            continue
        if not is_weekend and _is_market_holiday(prior_day):
            continue
        if prior_day == current_day and _has_verified_classification(prior):
            prior_start = _new_york_start(prior)
            if start is not None and prior_start is not None and prior_start < start:
                earlier_verified_added.update(
                    s for s, row in prior.get("by_ticker", {}).items()
                    if row.get("queried") is True and (row.get("new_articles") or 0) > 0
                )
        counts = daily.setdefault(prior_day, Counter())
        if complete and prior_day != current_day:
            completed_days.add(prior_day)
        for ticker, previous in prior.get("by_ticker", {}).items():
            count = previous.get("new_articles")
            if isinstance(count, (int, float)):
                counts[ticker] += count
    earlier_today = daily.get(current_day, Counter())
    recent_history = [daily[d] for d in sorted(completed_days)[-14:]]

    zero_new_state = {}
    for sym, info in by_ticker.items():
        if info.get("fetched_rows", 0) > 0 and info.get("new_articles", 0) == 0:
            prior_added_today = (
                is_manual
                and current_verified
                and info.get("queried") is True
                and sym in earlier_verified_added
            )
            expected = is_quiet_day or not compare_volume or prior_added_today
            zero_new_state[sym] = (expected, prior_added_today)
    unexplained_zero_new = sum(1 for expected, _ in zero_new_state.values() if not expected)
    widespread_zero_new = unexplained_zero_new >= ZERO_NEW_WARN_MIN_TICKERS

    for sym, info in by_ticker.items():
        capped_days = info.get("capped_days") or []
        if capped_days:
            anomalies.append({
                "kind": "capped",
                "severity": "warn",
                "ticker": sym,
                "detail": (
                    f"{', '.join(capped_days)} hit 250-row cap "
                    f"(+{info.get('recovered_new', 0)} new, +{info.get('recovered_linked', 0)} linked)"
                ),
            })

        fetched = info.get("fetched_rows", 0)
        new_articles = info.get("new_articles", 0)
        if fetched == 0:
            anomalies.append({
                "kind": "zero_fetched",
                "severity": "info" if is_weekend else "warn",
                "ticker": sym,
                "detail": "0 rows fetched from Finnhub",
            })
        elif new_articles == 0:
            expected, prior_added_today = zero_new_state[sym]
            anomalies.append({
                "kind": "zero_new",
                "severity": "info" if (expected or not widespread_zero_new) else "warn",
                "ticker": sym,
                "detail": f"0 new articles ({fetched} rows fetched)"
                          + (" on a follow-up manual run" if prior_added_today else ""),
            })
        elif compare_volume and not is_holiday and len(recent_history) >= 5:
            prior_counts = [counts[sym] for counts in recent_history if sym in counts]
            if len(prior_counts) >= 5:
                med = median(prior_counts)
                daily_count = earlier_today[sym] + new_articles
                if med >= 8 and 0 < daily_count < 0.25 * med:
                    anomalies.append({
                        "kind": "low_volume",
                        "severity": "warn",
                        "ticker": sym,
                        "detail": f"{daily_count} new today vs daily median {med:.0f}",
                    })

    retries = (report.get("api") or {}).get("retries", 0)
    if retries > 0:
        anomalies.append({
            "kind": "api_retries",
            "severity": "warn" if retries >= API_RETRY_WARN_THRESHOLD else "info",
            "ticker": None,
            "detail": f"{retries} Finnhub API retries",
        })

    return anomalies


def _model_output(checkpoint, articles, new_ids, edits, pending, tickers, state):
    """Measure only new work for this checkpoint and record missing scores explicitly."""
    new_pending = pending & new_ids
    edited_pending = pending & edits
    if not checkpoint or not (new_pending or edited_pending):
        return None
    if state not in ("passed", "failed"):
        return None
    if state == "failed" and not new_pending:
        return None

    label_counts = dict.fromkeys(SENTIMENT_LABELS, 0)
    buckets = [0] * 10
    ticker_counts = Counter()
    scores = []
    edited_scored = 0
    if state == "passed":
        for key in new_pending | edited_pending:
            row = articles.get(key, {})
            if row.get("sentiment_model") != checkpoint or not valid_prediction(row):
                continue
            if key in edited_pending:
                edited_scored += 1
                continue
            score = row["sentiment_score"]
            scores.append(score)
            label_counts[row["sentiment"]] += 1
            buckets[bisect_right(SCORE_CUTS, score)] += 1
            ticker_counts.update(tickers.intersection(row.get("affected_tickers", ())))
    missing_scores = len(new_pending) - len(scores)
    if not (scores or missing_scores or edited_scored):
        return None
    return {
        "checkpoint": checkpoint, "scored": len(scores),
        "missing_scores": missing_scores, "edited_scored": edited_scored,
        "classes": label_counts, "score_sum": fsum(scores), "score_buckets": buckets,
        "below_060": sum(buckets[:6]), "ticker_counts": dict(sorted(ticker_counts.items())),
    }


def finalize_report(
    report, articles, pending_ids, *, inference_duration_s, finished_at=None, history=(),
    raw_ids=None, processed_ids=None, edited_ids=None, inference_started_at=None, failure_reason=None,
    model_checkpoint=None, inference_cpu_s=None,
):
    """Finalize a collection report after sentiment inference and run anomaly checks."""
    finalized = json.loads(json.dumps(report))
    raw_new_ids = finalized.pop("_new_ids", None)
    finalized.pop("model_output", None)

    current_schema = finalized.get("schema_version") == SCHEMA_VERSION
    pending_set = set(pending_ids)
    if raw_new_ids is not None:
        new_ids = set(raw_new_ids)
    else:
        new_ids = set() if current_schema else pending_set
    edits = pending_set - new_ids if edited_ids is None else set(edited_ids) - new_ids
    expected_ids = new_ids | edits | pending_set
    valid_ids = {key for key in expected_ids if key in articles and valid_prediction(articles[key])}

    totals = dict(finalized.get("totals", {}))
    totals.setdefault("archive_ids", len(articles))
    totals["classified"] = len(pending_set & valid_ids)
    totals["reclassified_edited"] = len(edits & valid_ids)
    if current_schema:
        totals["classified_new"] = len(new_ids & valid_ids)
        totals["edited_ids"] = len(edits)
    finalized["totals"] = totals

    if finished_at is None:
        finished_at = datetime.now(VN).isoformat()
    finalized["finished_at"] = finished_at
    if current_schema:
        ids_match = raw_ids == processed_ids if raw_ids is not None and processed_ids is not None else None
        invalid = len(expected_ids - valid_ids)
        if failure_reason:
            state, reason = "failed", failure_reason
        elif ids_match is False:
            state, reason = "failed", "snapshot_id_mismatch"
        elif invalid:
            state, reason = "failed", "invalid_predictions"
        elif ids_match is None or (raw_new_ids is None and totals.get("new_ids", 0)):
            state, reason = "unknown", "missing_snapshot_evidence"
        elif not expected_ids:
            state, reason = "skipped", "no_text_to_score"
        else:
            state, reason = "passed", "classification_complete"
        finalized["classification"] = {
            "state": state,
            "reason": reason,
            "observed_at": finished_at,
            "started_at": inference_started_at,
            "finished_at": finished_at,
            "new_scored": len(new_ids & valid_ids),
            "edited_scored": len(edits & valid_ids),
            "invalid_predictions": invalid,
            "ids_match": ids_match,
        }
        # Snapshot integrity errors do not establish missing model predictions.
        if state == "passed" or reason in ("invalid_predictions", "inference_failed"):
            model_output = _model_output(
                model_checkpoint, articles, new_ids, edits, pending_set,
                set(finalized.get("by_ticker", {})), state,
            )
            if model_output is not None:
                finalized["model_output"] = model_output

    durations = dict(finalized.get("durations_s", {}))
    collect_s = float(durations.get("collect", 0.0))
    infer_s = round(float(inference_duration_s), 2)
    durations["inference"] = infer_s
    if inference_cpu_s is not None:
        durations["inference_cpu"] = round(inference_cpu_s, 4)
    total_s = round(collect_s + infer_s, 2)
    started_str = finalized.get("started_at")
    if started_str and finished_at:
        try:
            wall = (datetime.fromisoformat(finished_at) - datetime.fromisoformat(started_str)).total_seconds()
            if wall >= 0:
                total_s = round(wall, 2)
        except (TypeError, ValueError):
            pass
    durations["total"] = total_s
    finalized["durations_s"] = durations

    batch_ids = sorted(new_ids & articles.keys())

    sent_counts = Counter()
    scores = []
    publishers = Counter()
    for key in batch_ids:
        row = articles[key]
        label = row.get("sentiment")
        if key in valid_ids:
            sent_counts[label] += 1
            scores.append(float(row["sentiment_score"]))
        pub = str(row.get("publisher") or "").strip()
        if pub:
            publishers[pub] += 1

    finalized["sentiment_new"] = {
        "Positive": sent_counts["Positive"],
        "Neutral": sent_counts["Neutral"],
        "Negative": sent_counts["Negative"],
        "avg_score": round(sum(scores) / len(scores), 4) if scores else None,
    }
    finalized["top_publishers"] = [
        [pub, count] for pub, count in sorted(publishers.items(), key=lambda item: (-item[1], item[0]))[:6]
    ]
    finalized["notable_headlines"] = _select_notable_headlines(
        articles, [key for key in batch_ids if key in valid_ids]
    )
    finalized["anomalies"] = detect_anomalies(finalized, history)
    return finalized


def iter_history_records(lines):
    """Read usable run records from a file or a remote JSONL response."""
    for line in lines:
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            yield item


def read_history(path):
    """Read newline-delimited run summaries, skipping blank or invalid lines."""
    path = Path(path)
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as lines:
        return list(iter_history_records(lines))


def append_history(path, report):
    """Atomically append a report, replacing a prior record for the exact same attempt."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {k: v for k, v in report.items() if k != "_new_ids"}
    records = read_history(path)
    key = _history_key(clean)
    if key is not None:
        records = [record for record in records if _history_key(record) != key]
    records.append(clean)
    payload = "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in records) + "\n"
    with atomic_text_writer(path) as handle:
        handle.write(payload)


def format_markdown_summary(report):
    """Format a finalized run report as GitHub-flavored Markdown for $GITHUB_STEP_SUMMARY."""
    totals = report.get("totals", {})
    window = report.get("window", {})
    durations = report.get("durations_s", {})
    api = report.get("api", {})
    sentiment = report.get("sentiment_new", {})

    lines = ["## Finnhub Collection Summary", ""]
    lines.append(
        f"- **Window:** `{window.get('from', '?')}` -> `{window.get('to', '?')}` "
        f"| **Event:** `{report.get('event') or 'local'}`"
    )
    lines.append(
        f"- **Articles:** **+{totals.get('new_ids', 0):,}** new, "
        f"**{totals.get('linked_existing', 0):,}** existing linked, "
        f"**{totals.get('classified', 0):,}** classified "
        f"(edited: {totals.get('reclassified_edited', 0):,}), "
        f"**{totals.get('archive_ids', 0):,}** total in archive"
    )
    classification = report.get("classification")
    if classification:
        added = totals.get("new_ids", 0)
        coverage = f"{classification['new_scored']:,}/{added:,}" if added else "No new articles"
        lines.append(f"- **New articles with valid predictions:** {coverage}")
    lines.append(
        f"- **Cap recovery:** {totals.get('capped_ticker_days', 0)} capped ticker-days "
        f"(+{totals.get('recovered_new', 0):,} new, +{totals.get('recovered_linked', 0):,} linked)"
    )
    lines.append(
        f"- **Timing & API:** collect `{durations.get('collect', 0)}s`, "
        f"FinBERT `{durations.get('inference', 0)}s`, total `{durations.get('total', 0)}s` "
        f"| requests `{api.get('requests', 0)}` (peers `{api.get('peer_requests', 0)}`, "
        f"cache `{api.get('cache_hits', 0)}`, retries `{api.get('retries', 0)}`)"
    )

    anomalies = report.get("anomalies") or []
    if anomalies:
        lines.extend(["", "### Alerts", ""])
        for item in anomalies:
            badge = "WARN" if item.get("severity") == "warn" else "INFO"
            ticker = item.get("ticker") or "API"
            lines.append(f"- **[{badge}] {ticker}:** {item.get('detail', '')}")

    by_ticker = report.get("by_ticker") or {}
    if by_ticker:
        lines.extend([
            "",
            "### By Ticker",
            "",
            "| Ticker | Fetched | +New | Linked | Capped | Recovered |",
            "| --- | ---: | ---: | ---: | --- | --- |",
        ])
        for sym, info in by_ticker.items():
            capped = ", ".join(info.get("capped_days") or []) or "-"
            rec = f"+{info.get('recovered_new', 0)} / {info.get('recovered_linked', 0)} link"
            lines.append(
                f"| `{sym}` | {info.get('fetched_rows', 0)} | {info.get('new_articles', 0)} | "
                f"{info.get('linked_existing', 0)} | {capped} | {rec} |"
            )

    pos = sentiment.get("Positive", 0)
    neu = sentiment.get("Neutral", 0)
    neg = sentiment.get("Negative", 0)
    avg = sentiment.get("avg_score")
    avg_text = f"{avg:.3f}" if isinstance(avg, (int, float)) else "-"
    lines.extend([
        "",
        "### New Batch Sentiment & Dates",
        "",
        f"- **Sentiment:** Positive `{pos}` | Neutral `{neu}` | Negative `{neg}` | Avg confidence `{avg_text}`",
    ])
    by_pub_date = report.get("by_pub_date") or {}
    if by_pub_date:
        date_parts = ", ".join(f"`{d}`: {c}" for d, c in by_pub_date.items())
        lines.append(f"- **By publication date:** {date_parts}")
    top_pubs = report.get("top_publishers") or []
    if top_pubs:
        pub_parts = ", ".join(f"{name} ({count})" for name, count in top_pubs)
        lines.append(f"- **Top publishers:** {pub_parts}")

    headlines = report.get("notable_headlines") or []
    if headlines:
        lines.extend(["", "### Notable Headlines", ""])
        for item in headlines:
            tickers_str = ", ".join(item.get("tickers") or [])
            score = item.get("score")
            score_str = f"{score:.2f}" if isinstance(score, (int, float)) else "-"
            title = item.get("title") or ""
            link = item.get("link") or ""
            headline_md = f"[{title}]({link})" if link.startswith(("http://", "https://")) else title
            lines.append(f"- **[{item.get('sentiment') or '?'} {score_str}]** (`{tickers_str}`) {headline_md}")

    return "\n".join(lines)
