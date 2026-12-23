"""Security catalog, alias resolution and data provider symbols."""

from __future__ import annotations

import copy
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

SECURITIES_PATH = Path(__file__).resolve().parents[2] / "data" / "reference" / "securities.json"


def _normalize_symbol_token(value: str) -> str:
    """Normalize symbol punctuation variants such as BRK.B and BRK/B to BRK-B."""
    token = value.strip().upper()
    for prefix in ("NASDAQ:", "NYSE:", "$"):
        if token.startswith(prefix):
            token = token[len(prefix) :].strip()
    return token.replace(".", "-").replace("/", "-")


@lru_cache(maxsize=4)
def _load_raw_catalog(resolved_path: str) -> tuple[dict[str, Any], ...]:
    payload = json.loads(Path(resolved_path).read_text(encoding="utf-8"))
    if payload.get("schema_version") != 1:
        raise ValueError(f"Unsupported securities schema_version: {payload.get('schema_version')!r}")
    securities = payload.get("securities")
    if not isinstance(securities, list) or not securities:
        raise ValueError("Securities catalog must contain a non-empty 'securities' list.")
    return tuple(securities)


def load_securities(path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load the tracked security catalog as a list of fresh dictionaries."""
    target = Path(path).resolve() if path is not None else SECURITIES_PATH.resolve()
    return [copy.deepcopy(entry) for entry in _load_raw_catalog(str(target))]


@lru_cache(maxsize=4)
def _load_catalog_index(resolved_path: str) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    securities = _load_raw_catalog(resolved_path)
    by_ticker: dict[str, dict[str, Any]] = {}
    lookup: dict[str, str] = {}
    for entry in securities:
        ticker = entry["ticker"]
        by_ticker[ticker] = entry
        candidates = [
            ticker,
            _normalize_symbol_token(ticker),
            entry["name"],
            *entry.get("aliases", ()),
            *entry.get("provider_symbols", {}).values(),
        ]
        for candidate in candidates:
            key = str(candidate).strip().casefold()
            if key and key not in lookup:
                lookup[key] = ticker
            sym_key = _normalize_symbol_token(str(candidate)).casefold()
            if sym_key and sym_key not in lookup:
                lookup[sym_key] = ticker
    return by_ticker, lookup


def resolve_ticker(query: str | None, *, path: str | Path | None = None) -> str | None:
    """Resolve a canonical ticker, alias, provider symbol, or company name to a canonical ticker."""
    if not isinstance(query, str):
        return None
    cleaned = query.strip()
    if not cleaned:
        return None
    target = Path(path).resolve() if path is not None else SECURITIES_PATH.resolve()
    _, lookup = _load_catalog_index(str(target))
    direct = lookup.get(cleaned.casefold())
    if direct is not None:
        return direct
    return lookup.get(_normalize_symbol_token(cleaned).casefold())


def get_security(ticker: str | None, *, path: str | Path | None = None) -> dict[str, Any] | None:
    """Return the full catalog entry for a canonical ticker or alias, or None if unsupported."""
    if not isinstance(ticker, str):
        return None
    cleaned = ticker.strip()
    if not cleaned:
        return None
    target = Path(path).resolve() if path is not None else SECURITIES_PATH.resolve()
    by_ticker, lookup = _load_catalog_index(str(target))
    canonical = lookup.get(cleaned.casefold()) or lookup.get(_normalize_symbol_token(cleaned).casefold())
    if canonical is None:
        return None
    return copy.deepcopy(by_ticker[canonical])


_DEFAULT_SECURITIES = load_securities()
TICKERS_LIST: list[str] = [entry["ticker"] for entry in _DEFAULT_SECURITIES]
_FINNHUB_SYMBOLS = {entry["ticker"]: entry["provider_symbols"]["finnhub"] for entry in _DEFAULT_SECURITIES}


def finnhub_symbol(ticker: str) -> str:
    """Translate a tracked ticker, leaving external peer feed symbols intact."""
    return _FINNHUB_SYMBOLS.get(ticker, ticker)
