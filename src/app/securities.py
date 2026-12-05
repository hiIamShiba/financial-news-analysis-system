"""Canonical 15-security catalog loader, alias resolver, and search helpers."""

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


def _build_lookup(securities: list[dict[str, Any]]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for entry in securities:
        ticker = entry["ticker"]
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
    return lookup


def resolve_ticker(query: str | None, *, path: str | Path | None = None) -> str | None:
    """Resolve a canonical ticker, alias, provider symbol, or company name to a canonical ticker."""
    if not isinstance(query, str):
        return None
    cleaned = query.strip()
    if not cleaned:
        return None
    securities = load_securities(path)
    lookup = _build_lookup(securities)
    direct = lookup.get(cleaned.casefold())
    if direct is not None:
        return direct
    return lookup.get(_normalize_symbol_token(cleaned).casefold())


def get_security(ticker: str | None, *, path: str | Path | None = None) -> dict[str, Any] | None:
    """Return the full catalog entry for a canonical ticker or alias, or None if unsupported."""
    canonical = resolve_ticker(ticker, path=path)
    if canonical is None:
        return None
    for entry in load_securities(path):
        if entry["ticker"] == canonical:
            return entry
    return None


def search_securities(query: str | None = None, *, path: str | Path | None = None) -> list[dict[str, Any]]:
    """Search covered securities by ticker, alias, company name, or exchange."""
    securities = load_securities(path)
    if not isinstance(query, str) or not query.strip():
        return securities

    needle = query.strip().casefold()
    norm_needle = _normalize_symbol_token(query).casefold()
    exact_matches: list[dict[str, Any]] = []
    prefix_matches: list[dict[str, Any]] = []
    substring_matches: list[dict[str, Any]] = []

    for entry in securities:
        ticker = entry["ticker"]
        aliases = [str(item) for item in entry.get("aliases", ())]
        provider_syms = [str(item) for item in entry.get("provider_symbols", {}).values()]
        fields = [ticker, entry["name"], entry["exchange"], *aliases, *provider_syms]
        lower_fields = [f.casefold() for f in fields]
        norm_fields = [_normalize_symbol_token(f).casefold() for f in (ticker, *aliases, *provider_syms)]

        if needle in lower_fields or norm_needle in norm_fields:
            exact_matches.append(entry)
        elif any(f.startswith(needle) for f in lower_fields) or any(f.startswith(norm_needle) for f in norm_fields):
            prefix_matches.append(entry)
        elif any(needle in f for f in lower_fields) or any(norm_needle in f for f in norm_fields):
            substring_matches.append(entry)

    return exact_matches + prefix_matches + substring_matches


_DEFAULT_SECURITIES = load_securities()
TICKERS_LIST: list[str] = [entry["ticker"] for entry in _DEFAULT_SECURITIES]
COMPANY_NAMES: dict[str, str] = {entry["ticker"]: entry["name"] for entry in _DEFAULT_SECURITIES}
