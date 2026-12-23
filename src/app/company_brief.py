"""Build a point-in-time company news brief from the processed snapshot."""

from __future__ import annotations

import re
import sys
from datetime import date, datetime, time, timedelta
from difflib import SequenceMatcher
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.app.dashboard_market import us_session_close
from src.app.news_store import (
    COLLECTION_RUNS_PATH, NY_TZ, VN_TZ, load_articles, parse_snapshot_timestamp, read_collection_runs,
)
from src.ingestion.capped_news import PROFILES, matches_company, normalized, similar

METHOD_VERSION = "capped_news.v1"
DEFAULT_COLLECTION_RUNS_PATH = COLLECTION_RUNS_PATH
DEFAULT_MAX_COLLECTION_AGE_HOURS = 36
_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from",
    "has", "have", "in", "into", "is", "it", "its", "more", "new", "of",
    "on", "or", "over", "says", "stock", "stocks", "that", "the", "their",
    "this", "to", "up", "was", "what", "while", "with", "why",
})
_UPDATE_CUES = re.compile(
    r"\b(?:update[sd]?|follow[- ]?up|revises?|revised|now|escalates?|widens?|expands?|delays?|cuts?|raises?)\b",
    re.I,
)


def _coerce_session_date(value: date | str | datetime) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip())


def _company_matches(symbol: str, text: str) -> bool:
    if not text:
        return False
    if symbol in PROFILES:
        return matches_company(symbol, text)
    pattern = rf"(?<!\w)(?:\$|(?:NYSE|NASDAQ):\s*)?{re.escape(symbol)}(?!\w)"
    return bool(re.search(pattern, text, re.I))


def _resolve_article_at_cutoff(row: dict, cutoff: datetime) -> dict:
    """Apply only revisions/corrections observed on or before cutoff."""
    resolved = dict(row)
    revisions = row.get("revisions")
    eligible_revs = []
    if isinstance(revisions, list) and revisions:
        for idx, rev in enumerate(revisions):
            if not isinstance(rev, dict):
                continue
            ts_raw = (
                rev.get("effective_at")
                or rev.get("revised_at")
                or rev.get("updated_at")
                or rev.get("observed_at")
            )
            if not ts_raw:
                continue
            ts = parse_snapshot_timestamp(ts_raw, default_tz=VN_TZ)
            if ts <= cutoff:
                eligible_revs.append((ts, idx, rev))
    if eligible_revs:
        eligible_revs.sort(key=lambda item: (item[0], item[1]))
        latest_rev = eligible_revs[-1][2]
        for field in (
            "title",
            "summary",
            "publisher",
            "link",
            "pubDate",
            "affected_tickers",
            "sentiment",
            "sentiment_score",
            "sentiment_model",
            "is_update",
            "update_of",
        ):
            if field in latest_rev:
                resolved[field] = latest_rev[field]
    else:
        # Base row might carry an updated_at/revised_at after cutoff with an original snapshot.
        original = row.get("original")
        rev_ts_raw = row.get("revised_at") or row.get("updated_at") or row.get("corrected_at")
        if isinstance(original, dict) and rev_ts_raw:
            if parse_snapshot_timestamp(rev_ts_raw, default_tz=VN_TZ) > cutoff:
                for field, val in original.items():
                    resolved[field] = val

    correction = row.get("correction")
    if isinstance(correction, dict):
        corr_ts_raw = (
            correction.get("effective_at")
            or correction.get("corrected_at")
            or correction.get("updated_at")
        )
        if corr_ts_raw and parse_snapshot_timestamp(corr_ts_raw, default_tz=VN_TZ) <= cutoff:
            for field in (
                "title",
                "summary",
                "publisher",
                "link",
                "affected_tickers",
                "sentiment",
                "sentiment_score",
                "sentiment_model",
                "is_update",
            ):
                if field in correction:
                    resolved[field] = correction[field]

    return resolved


def _evaluate_collection_freshness(
    session_date: date,
    cutoff: datetime,
    *,
    collection_runs_path: Path | str | None,
    collection_status: dict | None,
    use_default_runs: bool,
) -> tuple[str | None, list[dict]]:
    """Return (collection_at_iso, gaps) evaluating collection health against cutoff."""
    session_close_dt = us_session_close(session_date)

    if collection_status is not None:
        status_val = str(collection_status.get("status") or "ok").strip().lower()
        ts_raw = collection_status.get("collection_at") or collection_status.get("finished_at")
        col_dt = parse_snapshot_timestamp(ts_raw, default_tz=VN_TZ) if ts_raw else None
        col_iso = col_dt.isoformat() if col_dt else None
        if status_val in ("failed", "error", "stale", "unavailable"):
            reason = collection_status.get("reason") or f"News collection status is {status_val}."
            return col_iso, [{"code": "stale_collection", "reason": reason}]
        if col_dt is None:
            return None, [{
                "code": "stale_collection",
                "reason": "Missing collection timestamp relative to cutoff.",
            }]
        if col_dt > cutoff:
            return None, [{
                "code": "stale_collection",
                "reason": "No completed news collection recorded on or before cutoff.",
            }]
        if cutoff >= session_close_dt and col_dt < session_close_dt:
            return col_iso, [{
                "code": "stale_collection",
                "reason": "Latest news collection completed before session close.",
            }]
        if (cutoff - col_dt) > timedelta(hours=DEFAULT_MAX_COLLECTION_AGE_HOURS):
            return col_iso, [{
                "code": "stale_collection",
                "reason": "Latest news collection is stale relative to cutoff.",
            }]
        return col_iso, []

    if collection_runs_path is None and not use_default_runs:
        return cutoff.isoformat(), []

    runs_path = Path(collection_runs_path) if collection_runs_path is not None else COLLECTION_RUNS_PATH
    runs = read_collection_runs(runs_path)
    eligible_runs = []
    for run in runs:
        ts_raw = run.get("finished_at") or run.get("started_at")
        if not ts_raw:
            continue
        run_dt = parse_snapshot_timestamp(ts_raw, default_tz=VN_TZ)
        if run_dt <= cutoff:
            eligible_runs.append((run_dt, run))

    if not eligible_runs:
        return None, [{
            "code": "stale_collection",
            "reason": "No recorded collection run on or before cutoff.",
        }]

    eligible_runs.sort(key=lambda item: item[0])
    latest_dt, latest_run = eligible_runs[-1]
    latest_iso = latest_dt.isoformat()
    run_status = str(latest_run.get("status") or "ok").strip().lower()
    anomalies = [str(a).lower() for a in (latest_run.get("anomalies") or [])]

    if run_status in ("failed", "error", "stale") or any(
        flag in anomaly for anomaly in anomalies for flag in ("fail", "error", "stale", "outage")
    ):
        return latest_iso, [{
            "code": "stale_collection",
            "reason": f"Collection run {latest_run.get('run_id', 'unknown')} reported a failure or anomaly.",
        }]

    if cutoff >= session_close_dt and latest_dt < session_close_dt:
        return latest_iso, [{
            "code": "stale_collection",
            "reason": "Latest recorded collection run predates the US session close.",
        }]

    if (cutoff - latest_dt) > timedelta(hours=DEFAULT_MAX_COLLECTION_AGE_HOURS):
        return latest_iso, [{
            "code": "stale_collection",
            "reason": "Latest recorded collection run is stale relative to cutoff.",
        }]

    return latest_iso, []


def _is_duplicate_story(candidate: dict, event_articles: list[dict]) -> bool:
    cand_url = (candidate.get("url") or "").strip()
    cand_head = candidate["_norm_title"]
    cand_sum = candidate["_norm_summary"]
    cand_head_tokens = candidate.get("_head_tokens") or set()
    cand_sum_tokens = candidate.get("_sum_tokens") or set()
    for existing in event_articles:
        if cand_url and cand_url == (existing.get("url") or "").strip():
            return True
        if cand_head and cand_head == existing["_norm_title"]:
            return True
        ex_head_tokens = existing.get("_head_tokens") or set()
        if (not cand_head_tokens or not ex_head_tokens or (cand_head_tokens & ex_head_tokens)) and similar(
            cand_head, cand_sum, existing["_norm_title"], existing["_norm_summary"]
        ):
            return True
        if len(cand_sum) >= 80 and len(existing["_norm_summary"]) >= 80:
            ex_sum = existing["_norm_summary"]
            shorter, longer = sorted((len(cand_sum), len(ex_sum)))
            if shorter / longer >= 0.80:
                ex_sum_tokens = existing.get("_sum_tokens") or set()
                if not cand_sum_tokens or not ex_sum_tokens or (cand_sum_tokens & ex_sum_tokens):
                    if SequenceMatcher(None, cand_sum, ex_sum).ratio() >= 0.90:
                        return True
    return False


def _content_tokens(text: str) -> set[str]:
    return {
        tok
        for tok in text.split()
        if len(tok) >= 4 and tok not in _STOPWORDS and not tok.isdigit()
    }


def _shares_subject(newer: dict, older: dict) -> bool:
    tokens_a = _content_tokens(newer["_norm_title"])
    tokens_b = _content_tokens(older["_norm_title"])
    return len(tokens_a & tokens_b) >= 2


def build_company_brief(
    ticker: str,
    session_date: date | str,
    cutoff: datetime | str,
    *,
    snapshot: dict[str, dict] | None = None,
    snapshot_path: Path | str | None = None,
    collection_runs_path: Path | str | None = None,
    collection_status: dict | None = None,
    limit: int = 3,
) -> dict:
    """Select eligible articles, check company relevance, group events, and build the brief."""
    canonical_ticker = ticker.strip().upper()
    target_session = _coerce_session_date(session_date)
    cutoff_dt = parse_snapshot_timestamp(cutoff, default_tz=VN_TZ)
    cutoff_vn = cutoff_dt.astimezone(VN_TZ)

    use_default_runs = (
        collection_runs_path is None
        and collection_status is None
        and (
            (snapshot is None and snapshot_path is None)
            or COLLECTION_RUNS_PATH != DEFAULT_COLLECTION_RUNS_PATH
        )
    )
    collection_at, gaps = _evaluate_collection_freshness(
        target_session,
        cutoff_dt,
        collection_runs_path=collection_runs_path,
        collection_status=collection_status,
        use_default_runs=use_default_runs,
    )

    if snapshot is None:
        through_month = max(target_session.strftime("%Y-%m"), cutoff_vn.strftime("%Y-%m"))
        articles_map = load_articles(snapshot_path, through_month=through_month)
    else:
        articles_map = snapshot

    window_start = datetime.combine(target_session - timedelta(days=6), time.min, tzinfo=NY_TZ)
    session_window_end = datetime.combine(target_session, time(23, 59, 59, 999999), tzinfo=NY_TZ)
    effective_upper = min(cutoff_dt, session_window_end)

    eligible_articles: list[dict] = []
    excluded_counts = {"late_arrival": 0, "incidental": 0, "outside_window": 0}

    for raw_id, raw_row in articles_map.items():
        row = _resolve_article_at_cutoff(raw_row, cutoff_dt)
        affected_tickers = list(row.get("affected_tickers") or [])
        if canonical_ticker not in affected_tickers:
            continue

        pub_raw = row.get("pubDate")
        if not pub_raw:
            continue
        published_dt = parse_snapshot_timestamp(pub_raw, default_tz=VN_TZ)
        if published_dt > effective_upper or published_dt < window_start:
            excluded_counts["outside_window"] += 1
            continue

        first_obs_raw = row.get("first_observed_at")
        if first_obs_raw:
            first_obs_dt = parse_snapshot_timestamp(first_obs_raw, default_tz=VN_TZ)
            if first_obs_dt > cutoff_dt:
                excluded_counts["late_arrival"] += 1
                continue
            availability_mode = "recorded"
            first_observed_at = first_obs_dt.isoformat()
        else:
            availability_mode = "historical_reconstruction"
            first_observed_at = None

        title = str(row.get("title") or "").strip()
        summary = str(row.get("summary") or "").strip()
        title_match = _company_matches(canonical_ticker, title)
        summary_match = False if title_match else _company_matches(canonical_ticker, summary)
        if not title_match and not summary_match:
            excluded_counts["incidental"] += 1
            continue

        shared_article = len(affected_tickers) > 1
        sentiment_label = str(row.get("sentiment") or "Neutral")
        sentiment_score = float(row.get("sentiment_score") or 0.0)
        sentiment_model = str(row.get("sentiment_model") or "unknown")

        sentiment_obj = {
            "label": sentiment_label,
            "score": round(sentiment_score, 6),
            "model": sentiment_model,
            "scope": "whole_article",
        }
        if shared_article:
            sentiment_obj["company_implication"] = (
                f"Shared multi-company article ({', '.join(affected_tickers)}); "
                "stored sentiment reflects whole-article text rather than isolated company impact."
            )

        norm_title = normalized(title)
        norm_summary = normalized(summary)
        eligible_articles.append({
            "id": str(raw_id),
            "title": title,
            "summary": summary,
            "publisher": str(row.get("publisher") or ""),
            "url": str(row.get("link") or row.get("url") or ""),
            "published_at": published_dt.isoformat(),
            "first_observed_at": first_observed_at,
            "availability_mode": availability_mode,
            "affected_tickers": affected_tickers,
            "relevance": {
                "status": "explicit",
                "reason": "headline_match" if title_match else "summary_match",
                "method_version": METHOD_VERSION,
                "shared_article": shared_article,
            },
            "sentiment": sentiment_obj,
            "_published_dt": published_dt,
            "_norm_title": norm_title,
            "_norm_summary": norm_summary,
            "_head_tokens": _content_tokens(norm_title),
            "_sum_tokens": _content_tokens(norm_summary),
            "_explicit_update": bool(row.get("is_update") or row.get("update_of")),
        })

    # Newest first, deterministic ascending article ID on exact timestamp tie.
    eligible_articles.sort(key=lambda item: item["id"])
    eligible_articles.sort(key=lambda item: item["_published_dt"], reverse=True)

    # Group duplicate/syndicated coverage into distinct developments.
    grouped_events: list[dict] = []
    for article in eligible_articles:
        matched_group = None
        for group in grouped_events:
            if _is_duplicate_story(article, group["articles"]):
                matched_group = group
                break
        if matched_group is not None:
            matched_group["articles"].append(article)
            matched_group["is_update"] = matched_group["is_update"] or article["_explicit_update"]
        else:
            grouped_events.append({
                "articles": [article],
                "published_dt": article["_published_dt"],
                "is_update": article["_explicit_update"],
            })

    # Flag material updates where a newer event continues/updates an earlier development.
    for idx, group in enumerate(grouped_events):
        lead = group["articles"][0]
        if _UPDATE_CUES.search(lead["title"]):
            group["is_update"] = True
            continue
        for earlier in grouped_events[idx + 1:]:
            if _shares_subject(lead, earlier["articles"][0]):
                group["is_update"] = True
                break

    # Newest material update first (ordered by published_dt desc, is_update desc).
    grouped_events.sort(
        key=lambda g: (g["published_dt"], g["is_update"], g["articles"][0]["id"]),
        reverse=True,
    )

    selected_groups = grouped_events[: max(0, limit)]
    events: list[dict] = []
    selected_articles_map: dict[str, dict] = {}

    for idx, group in enumerate(selected_groups, start=1):
        lead = group["articles"][0]
        event_text = lead["title"] or lead["summary"]
        article_ids = [art["id"] for art in group["articles"]]
        events.append({
            "id": f"evt:{canonical_ticker}:{target_session.isoformat()}:{idx}",
            "text": event_text,
            "article_ids": article_ids,
            "published_at": group["published_dt"].isoformat(),
            "is_update": bool(group["is_update"]),
        })
        for art in group["articles"]:
            if art["id"] not in selected_articles_map:
                selected_articles_map[art["id"]] = {
                    k: v for k, v in art.items() if not k.startswith("_")
                }

    selected_articles = list(selected_articles_map.values())
    selected_articles.sort(key=lambda item: item["id"])
    selected_articles.sort(
        key=lambda item: parse_snapshot_timestamp(item["published_at"], default_tz=VN_TZ),
        reverse=True,
    )

    if not events:
        gaps.append({
            "code": "no_qualifying_events",
            "reason": (
                f"No qualifying company events for {canonical_ticker} in the 7-day window "
                f"ending {target_session.isoformat()}."
            ),
        })

    if selected_articles:
        overall_availability = (
            "recorded"
            if all(art["availability_mode"] == "recorded" for art in selected_articles)
            else "historical_reconstruction"
        )
    else:
        overall_availability = "recorded" if collection_at else "historical_reconstruction"

    return {
        "ticker": canonical_ticker,
        "session_date": target_session.isoformat(),
        "cutoff": cutoff_dt.isoformat(),
        "collection_at": collection_at,
        "availability_mode": overall_availability,
        "articles": selected_articles,
        "events": events,
        "gaps": gaps,
        "stats": {
            "eligible_articles": len(eligible_articles),
            "grouped_events": len(grouped_events),
            "excluded": excluded_counts,
        },
    }
