"""Build production company news briefs with guarded duplicate grouping and headline prioritization.

`src/app/company_brief.py` is digest-pinned by the active Phase 5.3/5.4 relevance
evaluation freeze (`evaluation/data/news_2026-12-04/phase_5_3.json`). Production
research publication routes through this module so improved duplicate-story
grouping and `headline_match` lead selection take effect without modifying the
frozen matcher or evaluation protocol.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from difflib import SequenceMatcher
from pathlib import Path

from src.app import company_brief
from src.app.news_store import NY_TZ, VN_TZ, load_articles, parse_snapshot_timestamp
from src.ingestion.capped_news import normalized, similar


def _is_duplicate_story(candidate: dict, event_articles: list[dict]) -> bool:
    cand_url = (candidate.get("url") or "").strip()
    cand_head = candidate["_norm_title"]
    cand_sum = candidate["_norm_summary"]
    cand_head_tokens = candidate.get("_head_tokens") or set()
    cand_sum_tokens = candidate.get("_sum_tokens") or set()
    for existing in event_articles:
        if cand_url and cand_url == (existing.get("url") or "").strip():
            return True
        ex_head = existing["_norm_title"]
        if cand_head and cand_head == ex_head:
            return True
        ex_head_tokens = existing.get("_head_tokens") or set()
        if (not cand_head_tokens or not ex_head_tokens or (cand_head_tokens & ex_head_tokens)) and similar(
            cand_head, cand_sum, ex_head, existing["_norm_summary"]
        ):
            return True
        if len(cand_sum) >= 80 and len(existing["_norm_summary"]) >= 80:
            ex_sum = existing["_norm_summary"]
            shorter, longer = sorted((len(cand_sum), len(ex_sum)))
            if shorter / longer >= 0.80:
                ex_sum_tokens = existing.get("_sum_tokens") or set()
                if not cand_sum_tokens or not ex_sum_tokens or (cand_sum_tokens & ex_sum_tokens):
                    if SequenceMatcher(None, cand_sum, ex_sum).ratio() >= 0.90:
                        if not cand_head or not ex_head:
                            return True
                        cand_dt = candidate.get("_published_dt")
                        ex_dt = existing.get("_published_dt")
                        within_window = (
                            cand_dt is None
                            or ex_dt is None
                            or abs((cand_dt - ex_dt).total_seconds()) <= 72 * 3600
                        )
                        if (
                            within_window
                            and len(cand_head_tokens & ex_head_tokens) >= 2
                            and SequenceMatcher(None, cand_head, ex_head).ratio() >= 0.40
                        ):
                            return True
    return False


def build_research_brief(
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
    """Select eligible articles, guard summary-only merging, and prefer headline matches."""
    canonical_ticker = ticker.strip().upper()
    target_session = company_brief._coerce_session_date(session_date)
    cutoff_dt = parse_snapshot_timestamp(cutoff, default_tz=VN_TZ)
    cutoff_vn = cutoff_dt.astimezone(VN_TZ)

    use_default_runs = (
        collection_runs_path is None
        and collection_status is None
        and (
            (snapshot is None and snapshot_path is None)
            or company_brief.COLLECTION_RUNS_PATH != company_brief.DEFAULT_COLLECTION_RUNS_PATH
        )
    )
    collection_at, gaps = company_brief._evaluate_collection_freshness(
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
        row = company_brief._resolve_article_at_cutoff(raw_row, cutoff_dt)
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
        title_match = company_brief._company_matches(canonical_ticker, title)
        summary_match = False if title_match else company_brief._company_matches(canonical_ticker, summary)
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
                "method_version": company_brief.METHOD_VERSION,
                "shared_article": shared_article,
            },
            "sentiment": sentiment_obj,
            "_published_dt": published_dt,
            "_norm_title": norm_title,
            "_norm_summary": norm_summary,
            "_head_tokens": company_brief._content_tokens(norm_title),
            "_sum_tokens": company_brief._content_tokens(norm_summary),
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

    # Prefer headline_match articles as each group's representative lead before update checks.
    for group in grouped_events:
        group["articles"].sort(key=lambda item: item["id"])
        group["articles"].sort(
            key=lambda item: (
                item["relevance"]["reason"] == "headline_match",
                item["_published_dt"],
            ),
            reverse=True,
        )
        group["has_headline_match"] = (
            group["articles"][0]["relevance"]["reason"] == "headline_match"
        )

    # Flag material updates where a newer event continues/updates an earlier development.
    for idx, group in enumerate(grouped_events):
        lead = group["articles"][0]
        if company_brief._UPDATE_CUES.search(lead["title"]):
            group["is_update"] = True
            continue
        for earlier in grouped_events[idx + 1:]:
            if company_brief._shares_subject(lead, earlier["articles"][0]):
                group["is_update"] = True
                break

    # Prioritize headline_match events, then newest material update.
    grouped_events.sort(
        key=lambda g: (
            g["has_headline_match"],
            g["published_dt"],
            g["is_update"],
            g["articles"][0]["id"],
        ),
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
