"""Idempotent publication, rollback, lockfile protection, and telemetry for research bundles."""

from __future__ import annotations

import argparse
import copy
import inspect
import json
import os
import sys
import time
import uuid
from datetime import date, datetime, time as dt_time, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

if __package__:
    from .assessment_pipeline import (
        DEFAULT_GROQ_MODEL,
        SCHEMA_VERSION,
        build_bundle,
        find_shadow_leakage,
        generate_shadow_assessment,
        to_public_bundle,
        validate_assessment,
    )
    from .dashboard_market import is_us_trading_day, us_session_close
    from .company_brief import build_company_brief
    from .news_store import (
        COLLECTION_RUNS_PATH,
        NY_TZ,
        SNAPSHOT_PATH,
        VN_TZ,
        load_articles,
        parse_snapshot_timestamp,
    )
else:
    _APP_ROOT = Path(__file__).resolve().parent
    if str(_APP_ROOT) not in sys.path:
        sys.path.insert(0, str(_APP_ROOT))
    from assessment_pipeline import (
        DEFAULT_GROQ_MODEL,
        SCHEMA_VERSION,
        build_bundle,
        find_shadow_leakage,
        generate_shadow_assessment,
        to_public_bundle,
        validate_assessment,
    )
    from dashboard_market import is_us_trading_day, us_session_close
    from company_brief import build_company_brief
    from news_store import (
        COLLECTION_RUNS_PATH,
        NY_TZ,
        SNAPSHOT_PATH,
        VN_TZ,
        load_articles,
        parse_snapshot_timestamp,
    )

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PUBLISH_DIR = REPO_ROOT / "data" / "published"
DEFAULT_SHADOW_DIR = REPO_ROOT / "data" / "shadow"
DEFAULT_TICKERS = (
    "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA", "BRK-B",
    "LLY", "V", "JPM", "WMT", "JNJ", "MA", "PG",
)


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
        encoding="utf-8",
        newline="\n",
    ) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        tmp_path = Path(handle.name)
    tmp_path.replace(path)


def _append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _load_tracked_tickers() -> tuple[str, ...]:
    try:
        if __package__:
            from .securities import load_securities
        else:
            from securities import load_securities
        catalog = load_securities()
        if isinstance(catalog, dict) and catalog:
            return tuple(catalog.keys())
        if isinstance(catalog, list) and catalog:
            return tuple(item["ticker"] for item in catalog if isinstance(item, dict) and "ticker" in item)
    except Exception:
        pass
    return DEFAULT_TICKERS


def _default_cutoff(session_date_str: str) -> str:
    sess = date.fromisoformat(session_date_str)
    return datetime.combine(sess, dt_time(18, 30), tzinfo=NY_TZ).astimezone(VN_TZ).isoformat()


def _unavailable_market_record(ticker: str, session_date_str: str, as_of_str: str, reason: str) -> dict:
    return {
        "ticker": ticker,
        "session_date": session_date_str,
        "as_of": as_of_str,
        "status": "unavailable",
        "observations": [],
        "returns": {
            "5": {"pct": None, "start_id": None, "end_id": None},
            "20": {"pct": None, "start_id": None, "end_id": None},
        },
        "gaps": [{"code": "market_provider_error", "reason": reason}],
        "revision": "unavailable",
    }


def _fetch_market_snapshot(
    ticker: str,
    session_date_str: str,
    as_of_str: str,
    *,
    market_provider: str,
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

        if __package__:
            from .dashboard_market import get_session_market
        else:
            from dashboard_market import get_session_market

        sig = inspect.signature(get_session_market)
        if "provider" in sig.parameters:
            record = get_session_market(ticker, session_date_str, as_of_str, provider=market_provider)
        else:
            record = get_session_market(ticker, session_date_str, as_of_str)
        return record, round((time.perf_counter() - started) * 1000.0, 2), None
    except Exception as exc:
        latency = round((time.perf_counter() - started) * 1000.0, 2)
        return _unavailable_market_record(ticker, session_date_str, as_of_str, str(exc)), latency, str(exc)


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
    if lock_path.exists():
        age = time.time() - lock_path.stat().st_mtime
        if age > stale_seconds:
            lock_path.unlink(missing_ok=True)
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise RuntimeError(f"Concurrent publication lock already held: {lock_path}") from exc
    try:
        os.write(fd, f"pid={os.getpid()} started={datetime.now(VN_TZ).isoformat()}\n".encode("utf-8"))
    finally:
        os.close(fd)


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
        market_snapshot, market_latency_ms, market_error = _fetch_market_snapshot(
            canonical_ticker,
            session_date_str,
            cutoff_str,
            market_provider=market_provider,
            market_fn=market_fn,
            market_fixtures_dir=market_fixtures_dir,
        )

        effective_runs_path = collection_runs_path
        if effective_runs_path is None and collection_status is None and snapshot is None and snapshot_path is None:
            effective_runs_path = COLLECTION_RUNS_PATH

        brief = build_company_brief(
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

        ticker_pub_dir = pub_root / "research" / "v1" / canonical_ticker
        public_bundle_path = ticker_pub_dir / rel_bundle_path
        index_path = ticker_pub_dir / "index.json"
        history_path = ticker_pub_dir / ".history.json"
        shadow_bundle_path = shad_root / "research" / "v1" / canonical_ticker / rel_bundle_path
        shadow_release_path = shad_root / "releases" / f"{canonical_ticker}.json"

        current_index = _read_index(index_path, canonical_ticker)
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
                    or (existing_status == "unavailable" and skip_llm_reason is not None)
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
                    "market_latency_ms": market_latency_ms,
                    "market_error": market_error,
                    "llm_calls": 0,
                    "llm_latency_ms": 0.0,
                    "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                    "estimated_cost_usd": 0.0,
                    "valid_report": existing_status != "unavailable",
                    "abstention_reasons": [g["code"] for g in existing_public.get("gaps", [])],
                }

        if skip_llm_reason:
            shadow_result = {
                "status": "rate_limited",
                "error": skip_llm_reason,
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
            )
        bundle["shadow"] = shadow_result

        if shadow_result["status"] == "rate_limited":
            bundle["gaps"].append({
                "code": "provider_rate_limited",
                "reason": (
                    "Assessment provider rate limit reached; showing market data and cited news "
                    "brief while quota resets."
                ),
            })
            bundle["assessment_status"] = "unavailable"
            bundle["assessment"] = None
        elif shadow_result["status"] == "outage":
            bundle["gaps"].append({
                "code": "model_outage",
                "reason": "Assessment model provider is currently unavailable.",
            })
            bundle["assessment_status"] = "unavailable"
            bundle["assessment"] = None
        else:
            bundle["assessment"] = shadow_result["validated"]
            bundle["assessment_status"] = "published" if allow_public_stance else "withheld"

        public_bundle = to_public_bundle(
            bundle,
            allow_public_stance=allow_public_stance,
            gate_verified=gate_verified,
        )
        verify_public_bundle(public_bundle)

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

        # Persist shadow record and immutable public bundle before advancing index.json.
        _atomic_write_json(shadow_bundle_path, bundle)
        _atomic_write_json(public_bundle_path, public_bundle)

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
            "shadow_stance": validated.get("stance"),
            "market_latency_ms": market_latency_ms,
            "market_error": market_error,
            "llm_calls": 0 if skip_llm_reason else 1,
            "llm_latency_ms": float(prov.get("latency_ms") or 0.0),
            "token_usage": prov.get("token_usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "estimated_cost_usd": float(prov.get("estimated_cost_usd") or 0.0),
            "valid_report": bool(shadow_result.get("valid")),
            "llm_outage": shadow_result["status"] == "outage",
            "llm_rate_limited": shadow_result["status"] == "rate_limited",
            "abstention_reasons": sorted(set(abstention_reasons)),
        }
    finally:
        lock_path.unlink(missing_ok=True)


def rollback_ticker(
    publish_dir: Path | str,
    ticker: str,
    target_bundle_id: str | None = None,
    *,
    shadow_dir: Path | str | None = None,
) -> dict:
    """Atomically restore a previous index.json version while keeping immutable bundles intact."""
    canonical_ticker = ticker.strip().upper()
    pub_root = Path(publish_dir)
    ticker_pub_dir = pub_root / "research" / "v1" / canonical_ticker
    index_path = ticker_pub_dir / "index.json"
    history_path = ticker_pub_dir / ".history.json"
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

    next_index = {
        "schema_version": SCHEMA_VERSION,
        "ticker": canonical_ticker,
        "sessions": restored_sessions,
    }
    if find_shadow_leakage(next_index):
        raise ValueError("Shadow leakage detected during rollback.")

    if history_path.is_file() or history["revisions"]:
        _atomic_write_json(history_path, history)
    _atomic_write_json(index_path, next_index)

    return {
        "status": "rolled_back",
        "ticker": canonical_ticker,
        "target_bundle_id": target_bundle_id,
        "sessions": restored_sessions,
        "index_path": str(index_path),
    }


def _read_existing_daily_cost(telemetry_path: Path, run_date_str: str) -> float:
    if not telemetry_path.is_file():
        return 0.0
    total = 0.0
    for line in telemetry_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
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
        row = json.loads(line)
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
    target_tickers = tuple(t.strip().upper() for t in (tickers or _load_tracked_tickers()))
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
            raw_snap = load_articles(target_snap, through_month=max_date[:7])
            preloaded_snapshot = {
                k: v
                for k, v in raw_snap.items()
                if v.get("revisions") or v.get("correction") or str(v.get("pubDate") or "")[:10] >= min_window_date
            }

    llm_circuit_open_reason: str | None = None
    first_live_llm_done = False

    for session_date_str in target_dates:
        for ticker in target_tickers:
            try:
                if (
                    first_live_llm_done
                    and llm_circuit_open_reason is None
                    and llm_client is None
                    and llm_delay_seconds > 0
                ):
                    sleep_fn(llm_delay_seconds)
                if market_provider == "yfinance" and market_fn is None and market_delay_seconds > 0 and results:
                    sleep_fn(market_delay_seconds)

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
                )
                results.append(res)
                covered_tickers.add(ticker)
                if res.get("llm_calls") and not res.get("cache_hit"):
                    first_live_llm_done = True
                if res.get("llm_rate_limited") and llm_circuit_open_reason is None:
                    llm_circuit_open_reason = (
                        "Skipped after upstream assessment provider rate limit tripped batch circuit breaker."
                    )
                market_latencies.append(float(res.get("market_latency_ms") or 0.0))
                if res.get("market_error"):
                    provider_failures.append({
                        "ticker": ticker,
                        "session_date": session_date_str,
                        "provider": "market",
                        "error": res["market_error"],
                    })
                if res.get("llm_rate_limited"):
                    provider_failures.append({
                        "ticker": ticker,
                        "session_date": session_date_str,
                        "provider": "groq",
                        "error": "provider_rate_limited",
                    })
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
                if not res.get("valid_report", True):
                    invalid_reports += 1
                run_cost_usd += float(res.get("estimated_cost_usd") or 0.0)
                usage = res.get("token_usage") or {}
                for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    total_tokens[k] += int(usage.get(k) or 0)
                for reason in res.get("abstention_reasons") or []:
                    abstention_counts[reason] = abstention_counts.get(reason, 0) + 1
            except Exception as exc:
                missing_sessions.append({
                    "ticker": ticker,
                    "session_date": session_date_str,
                    "error": str(exc),
                })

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


def session_for_collection(report: dict) -> date | None:
    """Select the latest close reached by this finalized, post-close news query."""
    started = datetime.fromisoformat(report["started_at"])
    finished = datetime.fromisoformat(report["finished_at"])
    if started.utcoffset() is None or finished.utcoffset() is None or finished < started:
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
                and datetime.fromisoformat(collected) >= us_session_close(day)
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
        requested_tickers = args.tickers or _load_tracked_tickers()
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
