"""Idempotent publication, rollback, lockfile protection, and telemetry for research bundles."""

from __future__ import annotations

import argparse
import copy
import hashlib
import inspect
import json
import os
import re
import sys
import tempfile
import time
import uuid
from datetime import date, datetime, time as dt_time, timedelta
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.app.assessment_pipeline import (
    DEFAULT_GROQ_MODEL, PROVIDER_DIAGNOSTIC_KEYS, SCHEMA_VERSION, build_bundle, finalize_assessment, find_shadow_leakage,
    generate_shadow_assessment, missing_market_returns, validate_assessment,
)
from src.app.research_brief import build_research_brief
from src.app.dashboard_market import get_session_market, is_us_trading_day, unavailable_market, us_session_close
from src.app.news_store import NY_TZ, VN_TZ, load_articles, parse_snapshot_timestamp
from src.app.securities import TICKERS_LIST
from src.ingestion.snapshot import COLLECTION_RUNS_PATH, ROOT as REPO_ROOT, SNAPSHOT_PATH, atomic_text_writer

DEFAULT_PUBLISH_DIR = REPO_ROOT / "data" / "published"
DEFAULT_SHADOW_DIR = REPO_ROOT / "data" / "shadow"
DEFAULT_TICKERS = tuple(TICKERS_LIST)


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_text_writer(path) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def _append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


_ALLOWED_PROVIDER_DIAGNOSTIC_KEYS = (
    "event",
    "ticker",
    "session_date",
    "provider",
    "error_type",
    *PROVIDER_DIAGNOSTIC_KEYS,
    "circuit_breaker",
)


def _emit_provider_diagnostic(ticker: str, session_date: str, diagnostic: dict) -> None:
    """Emit sanitized provider error metadata to private job logs when monitoring is active."""
    if not os.environ.get("MONITOR_RESEARCH_SUMMARY") or not isinstance(diagnostic, dict):
        return
    record = {
        "event": "provider_error",
        "ticker": ticker,
        "session_date": session_date,
        **diagnostic,
    }
    clean = {k: record[k] for k in _ALLOWED_PROVIDER_DIAGNOSTIC_KEYS if record.get(k) is not None}
    print(json.dumps(clean, separators=(",", ":")), flush=True)


def _default_cutoff(session_date_str: str) -> str:
    sess = date.fromisoformat(session_date_str)
    return datetime.combine(sess, dt_time(18, 30), tzinfo=NY_TZ).astimezone(VN_TZ).isoformat()


def _fetch_market_snapshot(
    ticker: str,
    session_date_str: str,
    as_of_str: str,
    *,
    market_provider: str,
    prior_market: dict | None = None,
    market_fn=None,
    market_fixtures_dir: Path | str | None = None,
) -> tuple[dict, float, str | None]:
    started = time.perf_counter()
    try:
        if market_fn is not None:
            sig = inspect.signature(market_fn)
            if "provider" in sig.parameters:
                record = market_fn(ticker, session_date_str, as_of_str, provider=market_provider)
            else:
                record = market_fn(ticker, session_date_str, as_of_str)
            return record, round((time.perf_counter() - started) * 1000.0, 2), None

        if market_provider == "fixture" and market_fixtures_dir is not None:
            fdir = Path(market_fixtures_dir)
            for candidate in (
                fdir / f"{ticker}_{session_date_str}.json",
                fdir / ticker / f"{session_date_str}.json",
                fdir / f"{ticker}.json",
            ):
                if candidate.is_file():
                    payload = json.loads(candidate.read_text(encoding="utf-8"))
                    if isinstance(payload, dict) and payload.get("session_date") == session_date_str:
                        return payload, round((time.perf_counter() - started) * 1000.0, 2), None
                    if isinstance(payload, dict) and session_date_str in payload:
                        return payload[session_date_str], round((time.perf_counter() - started) * 1000.0, 2), None

        record = get_session_market(ticker, session_date_str, as_of_str, provider=market_provider,
                                    prior_market=prior_market)
        return record, round((time.perf_counter() - started) * 1000.0, 2), None
    except Exception as exc:
        latency = round((time.perf_counter() - started) * 1000.0, 2)
        reason = "Market provider request timed out." if isinstance(exc, TimeoutError) else "Market provider request failed."
        record = unavailable_market(
            ticker, session_date_str, as_of_str, code="market_provider_error", reason=reason,
        )
        return record, latency, reason


def verify_public_bundle(public_bundle: dict) -> None:
    """Verify zero shadow leakage and 100% citation resolution before public commit."""
    leaks = find_shadow_leakage(public_bundle)
    if leaks:
        raise ValueError(f"Shadow or credential leakage detected in public bundle: {leaks}")

    article_ids = {str(a["id"]) for a in (public_bundle.get("articles") or [])}
    for evt in public_bundle.get("events") or []:
        for aid in evt.get("article_ids") or []:
            if str(aid) not in article_ids:
                raise ValueError(f"Unresolved event article citation {aid} in {public_bundle.get('bundle_id')}")

    assessment = public_bundle.get("assessment")
    if public_bundle.get("assessment_status") == "published":
        if not isinstance(assessment, dict):
            raise ValueError("Published bundle requires a structured assessment object.")
        validation = validate_assessment(public_bundle, assessment)
        if not validation["valid"]:
            raise ValueError(f"Public assessment failed validation: {validation['errors']}")


def _acquire_lock(lock_path: Path, stale_seconds: int = 3600) -> None:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = time.time() - lock_path.stat().st_mtime
            except FileNotFoundError:
                continue
            if age <= stale_seconds:
                raise RuntimeError(f"Concurrent publication lock already held: {lock_path}")
            # Atomically move the stale lock aside before unlinking so we cannot delete a fresh lock.
            reaped = lock_path.with_name(f"{lock_path.name}.stale.{os.getpid()}.{uuid.uuid4().hex[:8]}")
            try:
                os.replace(lock_path, reaped)
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise RuntimeError(f"Concurrent publication lock already held: {lock_path}") from exc
            else:
                reaped.unlink(missing_ok=True)
                continue
        try:
            os.write(fd, f"pid={os.getpid()} started={datetime.now(VN_TZ).isoformat()}\n".encode("utf-8"))
        finally:
            os.close(fd)
        return
    raise RuntimeError(f"Concurrent publication lock already held: {lock_path}")


def _ticker_lock_path(ticker_pub_dir: Path, canonical_ticker: str, shadow_dir: Path | str | None) -> Path:
    if shadow_dir is not None:
        return Path(shadow_dir) / "locks" / f"{canonical_ticker}.lock"
    scope = hashlib.sha256(str(ticker_pub_dir.resolve()).encode("utf-8")).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / f"fnas_publish_{scope}_{canonical_ticker}.lock"


def _read_index(index_path: Path, ticker: str) -> dict:
    if not index_path.is_file():
        return {"schema_version": SCHEMA_VERSION, "ticker": ticker, "sessions": []}
    return json.loads(index_path.read_text(encoding="utf-8"))


def _read_history(history_path: Path, ticker: str) -> dict:
    if not history_path.is_file():
        return {"schema_version": SCHEMA_VERSION, "ticker": ticker, "revisions": []}
    return json.loads(history_path.read_text(encoding="utf-8"))


def _build_next_sessions(existing_sessions: list[dict], session_date_str: str, bundle_id: str, rel_path: str) -> list[dict]:
    filtered = [s for s in existing_sessions if s.get("session_date") != session_date_str]
    filtered.append({
        "session_date": session_date_str,
        "bundle_id": bundle_id,
        "path": rel_path,
    })
    filtered.sort(key=lambda s: (s["session_date"], s["bundle_id"]), reverse=True)
    return filtered


def _load_complete_market(directory: Path, bundle_id: str, expected_day: str) -> dict | None:
    if not _BUNDLE_ID_PATTERN.fullmatch(bundle_id):
        return None
    try:
        bundle = json.loads((directory / "bundles" / f"{bundle_id}.json").read_text(encoding="utf-8"))
        market = bundle["market"]
        if (bundle["bundle_id"] == bundle_id and bundle["ticker"] == directory.name
                and bundle["session_date"] == market["session_date"] == expected_day
                and market["status"] == "ok" and not missing_market_returns(market)
                and not bundle.get("is_demo_sample")):
            return market
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def _prior_market(directory: Path, sessions: list[dict], session_date: str) -> dict | None:
    """Prefer a complete same-session bundle (indexed or historical), else latest complete earlier release."""
    seen_same: set[str] = set()
    for entry in sessions:
        if entry.get("session_date") == session_date:
            bundle_id = entry.get("bundle_id", "")
            if bundle_id and bundle_id not in seen_same:
                seen_same.add(bundle_id)
                if (market := _load_complete_market(directory, bundle_id, session_date)) is not None:
                    return market

    history = _read_history(directory / ".history.json", directory.name)
    for rev in reversed(history.get("revisions", [])):
        for candidate in (rev, *(rev.get("sessions") or [])):
            if isinstance(candidate, dict) and candidate.get("session_date") == session_date:
                bundle_id = candidate.get("bundle_id", "")
                if bundle_id and bundle_id not in seen_same:
                    seen_same.add(bundle_id)
                    if (market := _load_complete_market(directory, bundle_id, session_date)) is not None:
                        return market

    earliest = (date.fromisoformat(session_date) - timedelta(days=49)).isoformat()
    for entry in sessions:
        day = entry["session_date"]
        if not earliest <= day < session_date:
            continue
        bundle_id = entry.get("bundle_id", "")
        if (market := _load_complete_market(directory, bundle_id, day)) is not None:
            return market
    return None


def publish_ticker_session(
    ticker: str,
    session_date: date | str,
    cutoff: datetime | str | None = None,
    *,
    publish_dir: Path | str = DEFAULT_PUBLISH_DIR,
    shadow_dir: Path | str = DEFAULT_SHADOW_DIR,
    market_provider: str = "fixture",
    market_fn=None,
    snapshot: dict | None = None,
    snapshot_path: Path | str | None = None,
    collection_runs_path: Path | str | None = None,
    collection_status: dict | None = None,
    llm_client=None,
    model_id: str = DEFAULT_GROQ_MODEL,
    api_key: str | None = None,
    allow_public_stance: bool = False,
    gate_verified: bool = False,
    market_fixtures_dir: Path | str | None = None,
    skip_llm_reason: str | None = None,
    llm_delay_seconds: float = 0,
    sleep_fn=time.sleep,
) -> dict:
    """Publish one immutable ticker/session bundle atomically with idempotency and lockfile guard."""
    canonical_ticker = ticker.strip().upper()
    session_date_str = session_date.isoformat() if isinstance(session_date, date) else str(session_date).strip()
    cutoff_str = (
        parse_snapshot_timestamp(cutoff, default_tz=VN_TZ).isoformat()
        if cutoff is not None
        else _default_cutoff(session_date_str)
    )

    pub_root = Path(publish_dir)
    shad_root = Path(shadow_dir)
    lock_path = shad_root / "locks" / f"{canonical_ticker}_{session_date_str}.lock"
    _acquire_lock(lock_path)

    try:
        ticker_pub_dir = pub_root / "research" / "v1" / canonical_ticker
        index_path = ticker_pub_dir / "index.json"
        current_index = _read_index(index_path, canonical_ticker)
        prior_market = None
        if market_provider == "yfinance" and market_fn is None:
            prior_market = _prior_market(ticker_pub_dir, current_index["sessions"], session_date_str)
        market_snapshot, market_latency_ms, market_error = _fetch_market_snapshot(
            canonical_ticker,
            session_date_str,
            cutoff_str,
            market_provider=market_provider,
            prior_market=prior_market,
            market_fn=market_fn,
            market_fixtures_dir=market_fixtures_dir,
        )
        missing_returns = missing_market_returns(market_snapshot)
        if missing_returns and not market_error:
            market_error = ", ".join(missing_returns)
        # A market-data abstention needs no model, even when the batch circuit is open.
        rate_limit_applies = bool(skip_llm_reason) and not missing_returns

        effective_runs_path = collection_runs_path
        if effective_runs_path is None and collection_status is None and snapshot is None and snapshot_path is None:
            effective_runs_path = COLLECTION_RUNS_PATH

        brief = build_research_brief(
            canonical_ticker,
            session_date_str,
            cutoff_str,
            snapshot=snapshot,
            snapshot_path=snapshot_path,
            collection_runs_path=effective_runs_path,
            collection_status=collection_status,
        )
        bundle = build_bundle(market_snapshot, brief)
        bundle_id = bundle["bundle_id"]
        rel_bundle_path = f"bundles/{bundle_id}.json"

        public_bundle_path = ticker_pub_dir / rel_bundle_path
        history_path = ticker_pub_dir / ".history.json"
        shadow_bundle_path = shad_root / "research" / "v1" / canonical_ticker / rel_bundle_path
        shadow_release_path = shad_root / "releases" / f"{canonical_ticker}.json"

        matching_entry = next(
            (
                s
                for s in current_index.get("sessions", [])
                if s.get("session_date") == session_date_str and s.get("bundle_id") == bundle_id
            ),
            None,
        )

        expected_gate_status = "verified" if gate_verified else "pending"
        if matching_entry is not None and public_bundle_path.is_file():
            existing_public = json.loads(public_bundle_path.read_text(encoding="utf-8"))
            existing_status = existing_public.get("assessment_status")
            existing_gate = existing_public.get("gate_status", "pending")
            policy_matches = (
                existing_gate == expected_gate_status
                and (
                    (allow_public_stance and existing_status == "published")
                    or (not allow_public_stance and existing_status == "withheld")
                    or (existing_status == "unavailable" and rate_limit_applies)
                )
            )
            if policy_matches:
                return {
                    "status": "cached",
                    "cache_hit": True,
                    "ticker": canonical_ticker,
                    "session_date": session_date_str,
                    "bundle_id": bundle_id,
                    "public_bundle_path": str(public_bundle_path),
                    "index_path": str(index_path),
                    "assessment_status": existing_status,
                    "gate_status": existing_gate,
                    "stance": (existing_public.get("assessment") or {}).get("stance"),
                    "shadow_stance": (existing_public.get("assessment") or {}).get("stance"),
                    "market_latency_ms": market_latency_ms,
                    "market_error": market_error,
                    "llm_calls": 0,
                    "llm_latency_ms": 0.0,
                    "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                    "estimated_cost_usd": 0.0,
                    "valid_report": existing_status != "unavailable",
                    "llm_outage": False,
                    "llm_rate_limited": False,
                    "abstention_reasons": [g["code"] for g in existing_public.get("gaps", [])],
                }

        if rate_limit_applies:
            shadow_result = {
                "status": "rate_limited",
                "error": skip_llm_reason,
                "limit_scope": "rate_limit",
                "daily_exhausted": False,
                "provider_diagnostic": {
                    "provider": "groq",
                    "error_type": "rate_limited",
                    "circuit_breaker": True,
                },
                "valid": False,
                "candidate": None,
                "validated": None,
                "validation_errors": ["provider_rate_limited"],
                "provenance": {
                    "model_provider": "groq",
                    "model_id": model_id,
                    "latency_ms": 0.0,
                    "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                    "estimated_cost_usd": 0.0,
                },
            }
        else:
            shadow_result = generate_shadow_assessment(
                bundle,
                llm_client=llm_client,
                model_id=model_id,
                api_key=api_key,
                correction_delay_seconds=llm_delay_seconds,
                sleep_fn=sleep_fn,
            )
        public_bundle = finalize_assessment(
            bundle, shadow_result, allow_public_stance=allow_public_stance, gate_verified=gate_verified,
        )
        verify_public_bundle(public_bundle)

        # Persist shadow record and immutable public bundle before advancing index.json.
        _atomic_write_json(shadow_bundle_path, bundle)
        _atomic_write_json(public_bundle_path, public_bundle)

        ticker_lock = _ticker_lock_path(ticker_pub_dir, canonical_ticker, shad_root)
        _acquire_lock(ticker_lock)
        try:
            current_index = _read_index(index_path, canonical_ticker)
            next_sessions = _build_next_sessions(
                current_index.get("sessions", []),
                session_date_str,
                bundle_id,
                rel_bundle_path,
            )
            next_index = {
                "schema_version": SCHEMA_VERSION,
                "ticker": canonical_ticker,
                "sessions": next_sessions,
            }
            if find_shadow_leakage(next_index):
                raise ValueError("Shadow leakage detected in public index payload.")

            history = _read_history(history_path, canonical_ticker)
            history["revisions"].append({
                "recorded_at": datetime.now(VN_TZ).isoformat(),
                "bundle_id": bundle_id,
                "session_date": session_date_str,
                "sessions": copy.deepcopy(current_index.get("sessions", [])),
            })
            if find_shadow_leakage(history):
                raise ValueError("Shadow leakage detected in release history payload.")
            _atomic_write_json(history_path, history)
            _atomic_write_json(shadow_release_path, history)

            _atomic_write_json(index_path, next_index)
        finally:
            ticker_lock.unlink(missing_ok=True)

        validated = shadow_result.get("validated") or {}
        abstention_reasons: list[str] = []
        if validated.get("stance") == "Insufficient evidence":
            abstention_reasons.extend(g["code"] for g in public_bundle.get("gaps", []))
            abstention_reasons.extend(shadow_result.get("validation_errors") or [])
        elif shadow_result["status"] == "rate_limited":
            abstention_reasons.append("provider_rate_limited")
        elif shadow_result["status"] == "outage":
            abstention_reasons.append("model_outage")

        prov = shadow_result.get("provenance") or {}
        correction = shadow_result.get("correction")
        # The scheduled job discards the shadow directory. Keep only bounded
        # numeric diagnostics in its private logs, never the candidate or prompt.
        if correction and os.environ.get("MONITOR_RESEARCH_SUMMARY"):
            print(json.dumps({
                "bundle_id": bundle_id,
                "percentage_errors": correction["rejected"],
                "correction_accepted": correction["accepted"],
            }))
        provider_status = correction["status"] if correction else shadow_result["status"]
        provider_source = (
            correction if correction and correction.get("status") in ("rate_limited", "outage") else shadow_result
        )
        raw_diag = provider_source.get("provider_diagnostic")
        provider_diagnostic = dict(raw_diag) if isinstance(raw_diag, dict) else None
        if market_error:
            _emit_provider_diagnostic(canonical_ticker, session_date_str, {
                "provider": "market",
                "error_type": "missing_returns" if missing_returns else "market_error",
            })
        if provider_status in ("rate_limited", "outage"):
            diag_to_log = dict(provider_diagnostic or {"provider": "groq", "error_type": provider_status})
            diag_to_log["circuit_breaker"] = bool(rate_limit_applies)
            _emit_provider_diagnostic(canonical_ticker, session_date_str, diag_to_log)
            provider_diagnostic = diag_to_log
        return {
            "status": "published",
            "cache_hit": False,
            "ticker": canonical_ticker,
            "session_date": session_date_str,
            "bundle_id": bundle_id,
            "public_bundle_path": str(public_bundle_path),
            "index_path": str(index_path),
            "assessment_status": public_bundle["assessment_status"],
            "gate_status": public_bundle["gate_status"],
            "stance": (public_bundle.get("assessment") or {}).get("stance"),
            "shadow_stance": validated.get("stance"),
            "market_latency_ms": market_latency_ms,
            "market_error": market_error,
            "llm_calls": 0 if rate_limit_applies or missing_returns else 1 + int(bool(correction)),
            "llm_latency_ms": float(prov.get("latency_ms") or 0.0),
            "token_usage": prov.get("token_usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "estimated_cost_usd": float(prov.get("estimated_cost_usd") or 0.0),
            "valid_report": bool(shadow_result.get("valid")),
            "llm_outage": provider_status == "outage",
            "llm_rate_limited": provider_status == "rate_limited",
            "llm_daily_exhausted": bool(provider_source.get("daily_exhausted")),
            "llm_limit_scope": provider_source.get("limit_scope"),
            "llm_retry_after_seconds": provider_source.get("retry_after_seconds"),
            "provider_diagnostic": provider_diagnostic,
            "abstention_reasons": sorted(set(abstention_reasons)),
        }
    finally:
        lock_path.unlink(missing_ok=True)


_BUNDLE_ID_PATTERN = re.compile(r"^[A-Z0-9-]+-\d{4}-\d{2}-\d{2}-[0-9a-f]{12}$")


def rollback_ticker(
    publish_dir: Path | str,
    ticker: str,
    target_bundle_id: str | None = None,
    *,
    shadow_dir: Path | str | None = None,
) -> dict:
    """Atomically restore a previous index.json version while keeping immutable bundles intact."""
    canonical_ticker = ticker.strip().upper()
    if target_bundle_id is not None and not _BUNDLE_ID_PATTERN.fullmatch(target_bundle_id):
        raise ValueError(f"Invalid target_bundle_id format: {target_bundle_id!r}")

    pub_root = Path(publish_dir)
    ticker_pub_dir = pub_root / "research" / "v1" / canonical_ticker
    index_path = ticker_pub_dir / "index.json"
    history_path = ticker_pub_dir / ".history.json"
    lock_path = _ticker_lock_path(ticker_pub_dir, canonical_ticker, shadow_dir)
    _acquire_lock(lock_path)
    try:
        current_index = _read_index(index_path, canonical_ticker)

        history = _read_history(history_path, canonical_ticker)
        if not history["revisions"] and shadow_dir is not None:
            shadow_release = Path(shadow_dir) / "releases" / f"{canonical_ticker}.json"
            if shadow_release.is_file():
                history = json.loads(shadow_release.read_text(encoding="utf-8"))

        restored_sessions: list[dict] | None = None
        if target_bundle_id is None:
            if not history["revisions"]:
                raise ValueError(f"No prior release history available to roll back for {canonical_ticker}.")
            prior_revision = history["revisions"].pop()
            restored_sessions = prior_revision["sessions"]
        else:
            bundle_file = ticker_pub_dir / "bundles" / f"{target_bundle_id}.json"
            if not bundle_file.is_file():
                raise FileNotFoundError(f"Target bundle {target_bundle_id} not found in {bundle_file.parent}.")
            target_bundle = json.loads(bundle_file.read_text(encoding="utf-8"))
            verify_public_bundle(target_bundle)
            restored_sessions = _build_next_sessions(
                current_index.get("sessions", []),
                target_bundle["session_date"],
                target_bundle_id,
                f"bundles/{target_bundle_id}.json",
            )

        for session_entry in restored_sessions:
            rel = session_entry.get("path")
            if not rel or not (ticker_pub_dir / rel).is_file():
                raise FileNotFoundError(
                    f"Rollback target bundle missing on disk for {canonical_ticker}: {rel!r}"
                )

        next_index = {
            "schema_version": SCHEMA_VERSION,
            "ticker": canonical_ticker,
            "sessions": restored_sessions,
        }
        if find_shadow_leakage(next_index):
            raise ValueError("Shadow leakage detected during rollback.")

        if history_path.is_file() or history["revisions"]:
            _atomic_write_json(history_path, history)
        if shadow_dir is not None:
            shadow_release = Path(shadow_dir) / "releases" / f"{canonical_ticker}.json"
            if shadow_release.is_file():
                _atomic_write_json(shadow_release, history)
        _atomic_write_json(index_path, next_index)

        return {
            "status": "rolled_back",
            "ticker": canonical_ticker,
            "target_bundle_id": target_bundle_id,
            "sessions": restored_sessions,
            "index_path": str(index_path),
        }
    finally:
        lock_path.unlink(missing_ok=True)


def prune_superseded_bundles(
    publish_dir: Path | str,
    ticker: str,
    *,
    keep_per_session: int = 1,
) -> dict:
    """Keep all indexed bundles plus up to keep_per_session newest superseded bundles per session."""
    canonical_ticker = ticker.strip().upper()
    ticker_pub_dir = Path(publish_dir) / "research" / "v1" / canonical_ticker
    bundles_dir = ticker_pub_dir / "bundles"
    index_path = ticker_pub_dir / "index.json"
    history_path = ticker_pub_dir / ".history.json"
    if not index_path.is_file() or not bundles_dir.is_dir():
        return {"ticker": canonical_ticker, "removed": [], "kept": 0}

    index = _read_index(index_path, canonical_ticker)
    existing_ids = {f.stem for f in bundles_dir.glob("*.json")}
    indexed_ids = {s["bundle_id"] for s in index.get("sessions", []) if s.get("bundle_id")}
    history = _read_history(history_path, canonical_ticker)

    # Order superseded bundles by most recent appearance in .history.json (newest first).
    superseded_by_session: dict[str, list[str]] = {}
    for rev in reversed(history.get("revisions", [])):
        for candidate in [rev, *(rev.get("sessions") or [])]:
            bid = candidate.get("bundle_id")
            sdate = candidate.get("session_date")
            if not bid or not sdate or bid in indexed_ids or bid not in existing_ids:
                continue
            bucket = superseded_by_session.setdefault(sdate, [])
            if bid not in bucket:
                bucket.append(bid)

    keep_ids = set(indexed_ids) & existing_ids
    for bids in superseded_by_session.values():
        keep_ids.update(bids[: max(0, keep_per_session)])

    removed: list[str] = []
    for bundle_file in sorted(bundles_dir.glob("*.json")):
        bid = bundle_file.stem
        if bid not in keep_ids:
            bundle_file.unlink(missing_ok=True)
            removed.append(bid)

    if history_path.is_file():
        cleaned_revisions = []
        for rev in history.get("revisions", []):
            if rev.get("bundle_id") and rev["bundle_id"] not in keep_ids:
                continue
            kept_sessions = [s for s in (rev.get("sessions") or []) if s.get("bundle_id") in keep_ids]
            cleaned_revisions.append({**rev, "sessions": kept_sessions})
        _atomic_write_json(history_path, {
            "schema_version": history.get("schema_version", SCHEMA_VERSION),
            "ticker": canonical_ticker,
            "revisions": cleaned_revisions,
        })

    return {"ticker": canonical_ticker, "removed": removed, "kept": len(keep_ids)}


def _read_existing_daily_cost(telemetry_path: Path, run_date_str: str) -> float:
    if not telemetry_path.is_file():
        return 0.0
    total = 0.0
    for line in telemetry_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        finished = str(row.get("finished_at") or "")
        if finished[:10] == run_date_str:
            total += float(row.get("daily_cost_usd") or 0.0)
    return total


def _has_missed_scheduled_run(telemetry_path: Path, current_dt: datetime, max_gap_hours: int = 36) -> bool:
    if not telemetry_path.is_file():
        return False
    timestamps: list[datetime] = []
    for line in telemetry_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        ts = row.get("finished_at") or row.get("started_at")
        if ts:
            timestamps.append(parse_snapshot_timestamp(ts, default_tz=VN_TZ))
    if not timestamps:
        return False
    last_run = max(timestamps)
    return (current_dt - last_run) > timedelta(hours=max_gap_hours)


def publish_batch(
    tickers: list[str] | tuple[str, ...] | None = None,
    session_dates: list[str] | tuple[str, ...] = (),
    *,
    cutoff: datetime | str | None = None,
    publish_dir: Path | str = DEFAULT_PUBLISH_DIR,
    shadow_dir: Path | str = DEFAULT_SHADOW_DIR,
    market_provider: str = "fixture",
    market_fn=None,
    snapshot: dict | None = None,
    snapshot_path: Path | str | None = None,
    collection_runs_path: Path | str | None = None,
    collection_status: dict | None = None,
    llm_client=None,
    model_id: str = DEFAULT_GROQ_MODEL,
    api_key: str | None = None,
    allow_public_stance: bool = False,
    gate_verified: bool = False,
    daily_budget_usd: float = 5.0,
    market_fixtures_dir: Path | str | None = None,
    llm_delay_seconds: float = 2.5,
    market_delay_seconds: float = 0.3,
    sleep_fn=time.sleep,
) -> dict:
    """Publish a batch of ticker/session bundles and record run telemetry."""
    target_tickers = tuple(t.strip().upper() for t in (tickers or DEFAULT_TICKERS))
    target_dates = [d.isoformat() if isinstance(d, date) else str(d).strip() for d in session_dates]

    started_dt = datetime.now(VN_TZ)
    run_id = uuid.uuid4().hex[:12]
    shad_root = Path(shadow_dir)
    telemetry_path = shad_root / "telemetry" / "pipeline_runs.jsonl"

    prior_daily_cost = _read_existing_daily_cost(telemetry_path, started_dt.date().isoformat())
    missed_scheduled = _has_missed_scheduled_run(telemetry_path, started_dt)

    results: list[dict] = []
    covered_tickers: set[str] = set()
    missing_sessions: list[dict] = []
    market_latencies: list[float] = []
    llm_latencies: list[float] = []
    provider_failures: list[dict] = []
    cache_hits = 0
    llm_calls = 0
    invalid_reports = 0
    run_cost_usd = 0.0
    total_tokens = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    abstention_counts: dict[str, int] = {}

    effective_collection_runs = collection_runs_path
    if effective_collection_runs is None and collection_status is None and snapshot is None and snapshot_path is None:
        effective_collection_runs = COLLECTION_RUNS_PATH

    preloaded_snapshot = snapshot
    if preloaded_snapshot is None and target_dates:
        target_snap = Path(snapshot_path) if snapshot_path is not None else SNAPSHOT_PATH
        if target_snap.is_file():
            min_window_date = (date.fromisoformat(min(target_dates)) - timedelta(days=8)).isoformat()
            max_date = max(target_dates)
            max_cutoff_dt = (
                parse_snapshot_timestamp(cutoff, default_tz=VN_TZ)
                if cutoff is not None
                else parse_snapshot_timestamp(_default_cutoff(max_date), default_tz=VN_TZ)
            )
            through_month = max(max_date[:7], max_cutoff_dt.astimezone(VN_TZ).strftime("%Y-%m"))
            raw_snap = load_articles(target_snap, through_month=through_month)
            preloaded_snapshot = {
                k: v
                for k, v in raw_snap.items()
                if v.get("revisions") or v.get("correction") or str(v.get("pubDate") or "")[:10] >= min_window_date
            }

    llm_circuit_open_reason: str | None = None
    consecutive_rate_limits = 0
    rate_limit_cooldown_s = 0
    prev_made_live_llm = False
    prev_hit_live_market = False

    pending = []
    recovery_errors = []
    recovery_attempts = recovered_reports = 0
    transient_circuit = False
    initial = [(ticker, day, None) for day in target_dates for ticker in target_tickers]
    for recovering, jobs in ((False, initial), (True, pending)):
        if recovering:
            if not jobs or (llm_circuit_open_reason and not transient_circuit):
                break  # Never reopen daily or unclassified limits.
            llm_circuit_open_reason = None
            # A previously open circuit gets one probe. Isolated failures
            # still get the usual two consecutive strikes during recovery.
            consecutive_rate_limits = int(transient_circuit)
            rate_limit_cooldown_s = max(65, llm_delay_seconds, rate_limit_cooldown_s)
        for ticker, session_date_str, result_index in jobs:
            if recovering and llm_circuit_open_reason:
                break
            try:
                if rate_limit_cooldown_s > 0 and llm_circuit_open_reason is None and llm_client is None:
                    sleep_fn(rate_limit_cooldown_s)
                    rate_limit_cooldown_s = 0
                elif (
                    prev_made_live_llm
                    and llm_circuit_open_reason is None
                    and llm_client is None
                    and llm_delay_seconds > 0
                ):
                    sleep_fn(llm_delay_seconds)
                if market_provider == "yfinance" and market_fn is None and market_delay_seconds > 0 and prev_hit_live_market:
                    sleep_fn(market_delay_seconds)

                if recovering:
                    recovery_attempts += 1
                res = publish_ticker_session(
                    ticker,
                    session_date_str,
                    cutoff=cutoff,
                    publish_dir=publish_dir,
                    shadow_dir=shadow_dir,
                    market_provider=market_provider,
                    market_fn=market_fn,
                    snapshot=preloaded_snapshot,
                    snapshot_path=snapshot_path,
                    collection_runs_path=effective_collection_runs,
                    collection_status=collection_status,
                    llm_client=llm_client,
                    model_id=model_id,
                    api_key=api_key,
                    allow_public_stance=allow_public_stance,
                    gate_verified=gate_verified,
                    market_fixtures_dir=market_fixtures_dir,
                    skip_llm_reason=llm_circuit_open_reason,
                    llm_delay_seconds=llm_delay_seconds,
                    sleep_fn=sleep_fn,
                )
                if recovering:
                    results[result_index] = res
                    provider_failures = [
                        failure for failure in provider_failures
                        if (failure["ticker"], failure["session_date"]) != (ticker, session_date_str)
                    ]
                    if res.get("valid_report"):
                        recovered_reports += 1
                else:
                    results.append(res)
                covered_tickers.add(ticker)
                prev_made_live_llm = bool(res.get("llm_calls") and not res.get("cache_hit"))
                prev_hit_live_market = bool(not res.get("cache_hit"))
                if res.get("llm_rate_limited") and llm_circuit_open_reason is None:
                    is_transient = (
                        res.get("llm_limit_scope") in ("tokens_per_minute", "requests_per_minute", "capacity")
                        and not res.get("llm_daily_exhausted")
                    )
                    if is_transient:
                        consecutive_rate_limits += 1
                        retry_hint = int(res.get("llm_retry_after_seconds") or 60)
                        rate_limit_cooldown_s = max(llm_delay_seconds, retry_hint)
                        if consecutive_rate_limits >= 2:
                            transient_circuit = True
                            llm_circuit_open_reason = (
                                "Skipped after repeated upstream assessment provider rate limits tripped batch circuit breaker."
                            )
                    else:
                        llm_circuit_open_reason = (
                            "Skipped after upstream assessment provider rate limit tripped batch circuit breaker."
                        )
                elif res.get("llm_calls") and not res.get("llm_rate_limited"):
                    consecutive_rate_limits = 0
                    rate_limit_cooldown_s = 0
                if not recovering and not res.get("valid_report") and not res.get("market_error"):
                    diag = res.get("provider_diagnostic") or {}
                    transient_outage = res.get("llm_outage") and (
                        (diag.get("http_status") or 0) >= 500
                        or diag.get("error_class") in ("TimeoutError", "URLError", "OSError")
                    )
                    if transient_outage or (res.get("llm_rate_limited") and consecutive_rate_limits):
                        pending.append((ticker, session_date_str, len(results) - 1))
                market_latencies.append(float(res.get("market_latency_ms") or 0.0))
                if res.get("market_error"):
                    provider_failures.append({
                        "ticker": ticker,
                        "session_date": session_date_str,
                        "provider": "market",
                        "error": res["market_error"],
                    })
                if res.get("llm_rate_limited"):
                    failure_entry = {
                        "ticker": ticker,
                        "session_date": session_date_str,
                        "provider": "groq",
                        "error": "provider_rate_limited",
                    }
                    diag = res.get("provider_diagnostic")
                    if isinstance(diag, dict):
                        for key in PROVIDER_DIAGNOSTIC_KEYS:
                            if diag.get(key) is not None:
                                failure_entry[key] = diag[key]
                    provider_failures.append(failure_entry)
                elif res.get("llm_outage"):
                    provider_failures.append({
                        "ticker": ticker,
                        "session_date": session_date_str,
                        "provider": "groq",
                        "error": "model_outage",
                    })
                if res.get("cache_hit"):
                    cache_hits += 1
                llm_calls += int(res.get("llm_calls") or 0)
                if res.get("llm_calls"):
                    llm_latencies.append(float(res.get("llm_latency_ms") or 0.0))
                run_cost_usd += float(res.get("estimated_cost_usd") or 0.0)
                usage = res.get("token_usage") or {}
                for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    total_tokens[k] += int(usage.get(k) or 0)
            except Exception as exc:
                if recovering:
                    recovery_errors.append({"ticker": ticker, "session_date": session_date_str,
                                            "error_class": type(exc).__name__})
                    continue
                missing_sessions.append({
                    "ticker": ticker,
                    "session_date": session_date_str,
                    "error": str(exc),
                })

    # Count usage across both passes, but only warn for outstanding failures.
    for res in results:
        if not res.get("valid_report", True):
            invalid_reports += 1
        for reason in res.get("abstention_reasons") or []:
            abstention_counts[reason] = abstention_counts.get(reason, 0) + 1

    finished_dt = datetime.now(VN_TZ)
    cumulative_daily_cost = round(prior_daily_cost + run_cost_usd, 8)
    telemetry_record = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "started_at": started_dt.isoformat(),
        "finished_at": finished_dt.isoformat(),
        "session_dates": target_dates,
        "expected_tickers": len(target_tickers),
        "expected_reports": len(target_dates) * len(target_tickers),
        "covered_tickers": sorted(covered_tickers),
        "missing_sessions": missing_sessions,
        "provider_latency_ms": {
            "market_avg": round(sum(market_latencies) / len(market_latencies), 2) if market_latencies else 0.0,
            "llm_avg": round(sum(llm_latencies) / len(llm_latencies), 2) if llm_latencies else 0.0,
        },
        "provider_failures": provider_failures,
        "recovery_attempts": recovery_attempts,
        "recovered_reports": recovered_reports,
        "recovery_errors": recovery_errors,
        "cache_hits": cache_hits,
        "llm_calls": llm_calls,
        "token_usage": total_tokens,
        "daily_cost_usd": round(run_cost_usd, 8),
        "cumulative_daily_cost_usd": cumulative_daily_cost,
        "invalid_reports": invalid_reports,
        "abstention_reasons": abstention_counts,
        "alerts": {
            "missed_scheduled_run": missed_scheduled,
            "daily_budget_breached": cumulative_daily_cost > daily_budget_usd,
        },
    }
    _append_jsonl(telemetry_path, telemetry_record)

    return {
        "telemetry": telemetry_record,
        "results": results,
    }


def _parse_aware_timestamp(value: str) -> datetime:
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.utcoffset() is None:
        raise ValueError("Collection timestamps must be ordered and timezone-aware.")
    return parsed


def session_for_collection(report: dict) -> date | None:
    """Select the latest close reached by this finalized, post-close news query."""
    started = _parse_aware_timestamp(report["started_at"])
    finished = _parse_aware_timestamp(report["finished_at"])
    if finished < started:
        raise ValueError("Collection timestamps must be ordered and timezone-aware.")
    day = finished.astimezone(NY_TZ).date()
    while not is_us_trading_day(day) or us_session_close(day) > finished:
        day -= timedelta(days=1)
    window = report["window"]
    if started < us_session_close(day):
        return None
    if not date.fromisoformat(window["from"]) <= day <= date.fromisoformat(window["to"]):
        return None
    return day


def needs_post_close_report(directory: Path, day: date) -> bool:
    """Keep an already published, fresh assessment on a repeated or closed-day run."""
    index = _read_index(directory / "index.json", directory.name)
    for entry in index["sessions"]:
        if entry["session_date"] == day.isoformat():
            bundle = json.loads((directory / entry["path"]).read_text(encoding="utf-8"))
            collected = bundle.get("collection_at")
            return not (
                bundle.get("assessment_status") == "published"
                and collected
                and parse_snapshot_timestamp(collected, default_tz=VN_TZ) >= us_session_close(day)
                and not missing_market_returns(bundle.get("market") or {})
                and not any(g["code"] == "stale_collection" for g in bundle["gaps"])
            )
    return True


def _write_monitor_summary(reason: str, counts: dict) -> None:
    """Share aggregate evidence with the pipeline wrapper through its checkout."""
    if not (path := os.environ.get("MONITOR_RESEARCH_SUMMARY")):
        return
    try:
        _atomic_write_json(Path(path), {"reason": reason, "counts": counts})
    except OSError:
        print("Could not write the research monitoring summary.", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish ticker research bundles atomically.")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--collection-report", type=Path, help="Select the completed session from this finalized collection.")
    target.add_argument("--dates", nargs="+", help="Session dates (YYYY-MM-DD).")
    parser.add_argument("--tickers", nargs="*", help="Optional subset of tickers; defaults to catalog.")
    parser.add_argument("--cutoff", help="Optional ISO cutoff timestamp for manual dates (default: 18:30 New York time).")
    parser.add_argument("--refresh-session", action="store_true", help="Reassess all requested tickers for the session covered by the collection.")
    parser.add_argument("--market-provider", default="yfinance", help="Market provider (yfinance, fixture).")
    parser.add_argument("--market-fixtures-dir", help="Directory containing market fixtures.")
    parser.add_argument("--publish-dir", default=str(DEFAULT_PUBLISH_DIR), help="Public output directory.")
    parser.add_argument("--shadow-dir", default=str(DEFAULT_SHADOW_DIR), help="Private shadow directory.")
    parser.add_argument("--snapshot-path", default=str(SNAPSHOT_PATH), help="Processed news snapshot path.")
    parser.add_argument("--collection-runs", default=str(COLLECTION_RUNS_PATH), help="Collection telemetry path.")
    parser.add_argument("--model-id", default=DEFAULT_GROQ_MODEL, help="Groq model ID.")
    parser.add_argument("--allow-public-stance", action="store_true", help="Publish validated stances publicly.")
    parser.add_argument(
        "--gate-verified",
        action="store_true",
        help="Mark published assessments as verified after Gate A and Gate B pass.",
    )
    parser.add_argument("--daily-budget-usd", type=float, default=5.0, help="Daily LLM budget alert threshold.")
    parser.add_argument("--llm-delay-seconds", type=float, default=2.5, help="Delay between live Groq calls.")
    args = parser.parse_args(argv)

    reused_reports = 0
    if args.collection_report:
        if args.cutoff:
            parser.error("--collection-report uses the actual collection completion as its cutoff")
        report = json.loads(args.collection_report.read_text(encoding="utf-8"))
        day = session_for_collection(report)
        if day is None:
            _write_monitor_summary("no_session_due", {
                "expected_sessions": 0, "expected_tickers": 0, "expected_reports": 0,
                "valid_reports": 0, "reused_reports": 0, "missing_reports": 0,
                "invalid_reports": 0, "provider_failures": 0,
            })
            print("Skipping research: this collection did not cover the latest session after its close.")
            return 0
        args.dates = [day.isoformat()]
        args.cutoff = report["finished_at"]
        root = Path(args.publish_dir) / "research" / "v1"
        requested_tickers = [t.strip().upper() for t in (args.tickers or DEFAULT_TICKERS)]
        args.tickers = [t for t in requested_tickers
                        if args.refresh_session or needs_post_close_report(root / t, day)]
        reused_reports = len(requested_tickers) - len(args.tickers)
        if not args.tickers:
            _write_monitor_summary("research_current", {
                "expected_sessions": 1, "expected_tickers": reused_reports,
                "expected_reports": reused_reports, "valid_reports": reused_reports,
                "reused_reports": reused_reports, "missing_reports": 0,
                "invalid_reports": 0, "provider_failures": 0,
            })
            print(f"Skipping research: {day} already has published post-close assessments.")
            return 0
        print(f"Publishing {day} using news collected through {args.cutoff}.", flush=True)

    summary = publish_batch(
        tickers=args.tickers,
        session_dates=args.dates,
        cutoff=args.cutoff,
        publish_dir=args.publish_dir,
        shadow_dir=args.shadow_dir,
        market_provider=args.market_provider,
        market_fixtures_dir=args.market_fixtures_dir,
        snapshot_path=args.snapshot_path,
        collection_runs_path=args.collection_runs,
        model_id=args.model_id,
        allow_public_stance=args.allow_public_stance,
        gate_verified=args.gate_verified,
        daily_budget_usd=args.daily_budget_usd,
        llm_delay_seconds=args.llm_delay_seconds,
    )
    telemetry = summary["telemetry"]
    if os.environ.get("MONITOR_RESEARCH_SUMMARY") and "expected_reports" in telemetry:
        missing = len(telemetry["missing_sessions"])
        invalid = telemetry["invalid_reports"]
        providers = len(telemetry["provider_failures"])
        expected = telemetry["expected_reports"] + reused_reports
        cached = telemetry["cache_hits"] + reused_reports
        counts = {
            "expected_sessions": len(telemetry["session_dates"]),
            "expected_tickers": telemetry["expected_tickers"] + reused_reports,
            "expected_reports": expected,
            "valid_reports": expected - missing - invalid,
            "reused_reports": cached,
            "missing_reports": missing,
            "invalid_reports": invalid,
            "provider_failures": providers,
        }
        if missing:
            reason = "missing_research_coverage"
        elif providers:
            reason = "research_provider_warning"
        elif invalid:
            reason = "research_invalid_reports"
        elif cached == expected:
            reason = "research_current"
        else:
            reason = "research_complete"
        _write_monitor_summary(reason, counts)
        print(json.dumps(counts, indent=2))
    else:
        print(json.dumps(telemetry, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
