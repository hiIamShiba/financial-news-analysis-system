"""Point-in-time market sessions, closing prices and returns for research reports."""

from __future__ import annotations

import copy
import json
import math
from datetime import date, datetime, time as dt_time, timedelta, tzinfo
from pathlib import Path
from typing import Any

from .securities import get_security

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "data" / "fixtures" / "market"
DEFAULT_SESSIONS_FILE = "sessions.json"
PRICE_BASIS = "split_adjusted_close"

# Fixed special US equity market closures (YYYY-MM-DD) outside recurring rules.
SPECIAL_MARKET_CLOSURES: frozenset[str] = frozenset({
    "2025-01-09",  # National Day of Mourning for President Jimmy Carter
})


class _EasternFallbackTz(tzinfo):
    """US Eastern timezone fallback with DST rules when tzdata is absent."""

    @staticmethod
    def _dst_bounds_utc(year: int) -> tuple[datetime, datetime]:
        # Second Sunday in March at 02:00 EST (07:00 UTC) -> EDT
        march_first = datetime(year, 3, 1)
        days_to_sunday = (6 - march_first.weekday()) % 7
        spring_utc = march_first + timedelta(days=days_to_sunday + 7, hours=7)
        # First Sunday in November at 02:00 EDT (06:00 UTC) -> EST
        nov_first = datetime(year, 11, 1)
        days_to_nov_sunday = (6 - nov_first.weekday()) % 7
        fall_utc = nov_first + timedelta(days=days_to_nov_sunday, hours=6)
        return spring_utc, fall_utc

    @staticmethod
    def _dst_bounds_wall(year: int) -> tuple[datetime, datetime, datetime]:
        march_first = datetime(year, 3, 1)
        days_to_sunday = (6 - march_first.weekday()) % 7
        spring_start = march_first + timedelta(days=days_to_sunday + 7, hours=2)
        nov_first = datetime(year, 11, 1)
        days_to_nov_sunday = (6 - nov_first.weekday()) % 7
        fall_ambig_start = nov_first + timedelta(days=days_to_nov_sunday, hours=1)
        fall_ambig_end = fall_ambig_start + timedelta(hours=1)
        return spring_start, fall_ambig_start, fall_ambig_end

    def _is_dst(self, dt: datetime) -> bool:
        naive = dt.replace(tzinfo=None)
        spring_start, fall_ambig_start, fall_ambig_end = self._dst_bounds_wall(naive.year)
        if fall_ambig_start <= naive < fall_ambig_end:
            return getattr(dt, "fold", 0) == 0
        return spring_start <= naive < fall_ambig_start

    def fromutc(self, dt: datetime) -> datetime:
        naive_utc = dt.replace(tzinfo=None)
        spring_utc, fall_utc = self._dst_bounds_utc(naive_utc.year)
        if spring_utc <= naive_utc < fall_utc:
            return (naive_utc - timedelta(hours=4)).replace(tzinfo=self, fold=0)
        fold = 1 if fall_utc <= naive_utc < fall_utc + timedelta(hours=1) else 0
        return (naive_utc - timedelta(hours=5)).replace(tzinfo=self, fold=fold)

    def utcoffset(self, dt: datetime | None) -> timedelta:
        if dt is None:
            return timedelta(hours=-5)
        return timedelta(hours=-4 if self._is_dst(dt) else -5)

    def dst(self, dt: datetime | None) -> timedelta:
        if dt is None:
            return timedelta(0)
        return timedelta(hours=1 if self._is_dst(dt) else 0)

    def tzname(self, dt: datetime | None) -> str:
        if dt is None:
            return "EST"
        return "EDT" if self._is_dst(dt) else "EST"


_FALLBACK_NY_TZ = _EasternFallbackTz()


def get_ny_timezone() -> tzinfo:
    """Return America/New_York tzinfo, falling back safely if tzdata is missing."""
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo("America/New_York")
    except Exception:
        return _FALLBACK_NY_TZ


def _to_ny_datetime(value: datetime | str | None = None) -> datetime:
    ny_tz = get_ny_timezone()
    if value is None:
        return datetime.now(ny_tz)
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=ny_tz)
        return parsed.astimezone(ny_tz)
    if value.tzinfo is None:
        return value.replace(tzinfo=ny_tz)
    return value.astimezone(ny_tz)


def _observed_holiday(year: int, month: int, day: int) -> date:
    d = date(year, month, day)
    if d.weekday() == 5:  # Saturday -> Friday
        return d - timedelta(days=1)
    if d.weekday() == 6:  # Sunday -> Monday
        return d + timedelta(days=1)
    return d


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (n - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        last = date(year, 12, 31)
    else:
        last = date(year, month + 1, 1) - timedelta(days=1)
    offset = (last.weekday() - weekday) % 7
    return last - timedelta(days=offset)


def _easter_sunday(year: int) -> date:
    # Anonymous Gregorian Easter algorithm.
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def get_us_market_holidays(year: int) -> set[date]:
    """Return NYSE/NASDAQ full-day market holidays for a given calendar year."""
    holidays = {
        _nth_weekday(year, 1, 0, 3),            # MLK Day
        _nth_weekday(year, 2, 0, 3),            # Presidents' Day
        _easter_sunday(year) - timedelta(days=2),  # Good Friday
        _last_weekday(year, 5, 0),              # Memorial Day
        _observed_holiday(year, 7, 4),          # Independence Day
        _nth_weekday(year, 9, 0, 1),            # Labor Day
        _nth_weekday(year, 11, 3, 4),           # Thanksgiving
        _observed_holiday(year, 12, 25),        # Christmas Day
    }
    # Under NYSE Rule 7.2, when Jan 1 falls on Saturday the exchange stays open on Dec 31.
    new_years = date(year, 1, 1)
    if new_years.weekday() == 6:
        holidays.add(date(year, 1, 2))
    elif new_years.weekday() < 5:
        holidays.add(new_years)
    if year >= 2022:
        holidays.add(_observed_holiday(year, 6, 19))  # Juneteenth
    for iso_date in SPECIAL_MARKET_CLOSURES:
        parsed = date.fromisoformat(iso_date)
        if parsed.year == year:
            holidays.add(parsed)
    return holidays


def is_us_market_holiday(day: date) -> bool:
    """Return True if the date is a US equity market holiday (weekday closure)."""
    return day in get_us_market_holidays(day.year)


def is_us_trading_day(day: date) -> bool:
    """Return True if NYSE/NASDAQ are scheduled to hold a regular session."""
    return day.weekday() < 5 and not is_us_market_holiday(day)


def us_session_close(day: date) -> datetime:
    """Scheduled core close in New York for a U.S. equity session."""
    after_thanksgiving = _nth_weekday(day.year, 11, 3, 4) + timedelta(days=1)
    half_day = (day.month, day.day) in ((7, 3), (12, 24)) or day == after_thanksgiving
    return datetime.combine(day, dt_time(13 if half_day else 16), get_ny_timezone())


def trading_days_in_range(start_day: date, end_day: date) -> list[date]:
    """Return inclusive list of US trading days from start_day through end_day."""
    if end_day < start_day:
        return []
    days: list[date] = []
    cur = start_day
    while cur <= end_day:
        if is_us_trading_day(cur):
            days.append(cur)
        cur += timedelta(days=1)
    return days


def _is_finite_number(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    try:
        num = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(num)


def compute_daily_move(price: Any, previous_close: Any) -> dict[str, Any]:
    """Compute signed price change and percentage BEFORE rounding.

    Nonpositive, missing, or non-finite denominators return unavailable.
    """
    if not _is_finite_number(price) or not _is_finite_number(previous_close):
        return {
            "change": None,
            "change_pct": None,
            "direction": "unavailable",
            "status": "unavailable",
            "reason": "Missing or non-numeric price or previous close.",
        }

    price_f = float(price)
    prev_f = float(previous_close)
    if price_f < 0 or prev_f <= 0:
        return {
            "change": None,
            "change_pct": None,
            "direction": "unavailable",
            "status": "unavailable",
            "reason": "Previous close must be positive and price must be non-negative.",
        }

    raw_change = price_f - prev_f
    raw_pct = (100.0 * raw_change) / prev_f
    change = round(raw_change, 6)
    change_pct = round(raw_pct, 6)
    if change > 0:
        direction = "up"
    elif change < 0:
        direction = "down"
    else:
        direction = "flat"

    return {
        "change": change,
        "change_pct": change_pct,
        "direction": direction,
        "status": "ok",
        "reason": None,
    }


def _session_close_iso(session_date: str) -> str:
    return us_session_close(date.fromisoformat(session_date)).isoformat()


def _normalize_observation(
    raw: dict[str, Any],
    *,
    ticker: str,
    currency: str,
    default_provider: str,
    default_fetched_at: str,
) -> dict[str, Any]:
    obs_date = str(raw["session_date"])[:10]
    close_val = raw.get("close")
    close_num = round(float(close_val), 6) if _is_finite_number(close_val) else None
    obs = {
        "id": raw.get("id") or f"px:{ticker}:{obs_date}:close",
        "observed_at": raw.get("observed_at") or _session_close_iso(obs_date),
        "fetched_at": raw.get("fetched_at") or default_fetched_at,
        "session_date": obs_date,
        "close": close_num,
        "currency": raw.get("currency") or currency,
        "basis": raw.get("basis") or PRICE_BASIS,
        "provider": raw.get("provider") or default_provider,
    }
    if raw.get("corporate_action_unresolved"):
        obs["_corporate_action_unresolved"] = True
    return obs


def _load_fixture_series(ticker: str, fixture_dir: Path | None) -> tuple[list[dict[str, Any]], str]:
    base_dir = Path(fixture_dir) if fixture_dir is not None else FIXTURES_DIR
    sessions_path = base_dir / DEFAULT_SESSIONS_FILE
    payload = json.loads(sessions_path.read_text(encoding="utf-8"))
    revision = str(payload.get("revision") or "fixture-v1")
    series = payload.get("tickers", {}).get(ticker, [])
    if not isinstance(series, list):
        return [], revision
    return copy.deepcopy(series), revision


def _fetch_yfinance_series(
    yfinance_symbol: str,
    session_date: str,
    *,
    timeout: float = 5.0,
) -> tuple[list[dict[str, Any]], str]:
    """Lazily import yfinance and fetch split-adjusted daily closes."""
    import yfinance as yf  # Lazy import so offline CI runs without yfinance.

    end_day = date.fromisoformat(session_date) + timedelta(days=1)
    start_day = end_day - timedelta(days=50)
    stock = yf.Ticker(yfinance_symbol)
    try:
        df = stock.history(
            start=start_day.isoformat(),
            end=end_day.isoformat(),
            auto_adjust=False,
            actions=True,
            timeout=timeout,
        )
    except TypeError:
        df = stock.history(
            start=start_day.isoformat(),
            end=end_day.isoformat(),
            auto_adjust=False,
            actions=True,
        )

    if df is None or df.empty:
        return [], f"yfinance:{session_date}:empty"

    rows: list[dict[str, Any]] = []
    for idx, row in df.iterrows():
        obs_date = idx.strftime("%Y-%m-%d")
        close_val = row.get("Close")
        if not _is_finite_number(close_val):
            continue
        rows.append(
            {
                "session_date": obs_date,
                "close": float(close_val),
                "basis": PRICE_BASIS,
                "provider": "yfinance",
            }
        )
    return rows, f"yfinance:{session_date}"


def _empty_returns() -> dict[str, dict[str, Any]]:
    return {
        "5": {"pct": None, "start_id": None, "end_id": None},
        "20": {"pct": None, "start_id": None, "end_id": None},
    }


def _compute_window_return(
    observations: list[dict[str, Any]],
    horizon: int,
    *,
    gaps: list[dict[str, str]],
    target_date_str: str,
    target_is_trading_day: bool,
) -> dict[str, Any]:
    key = str(horizon)
    if not observations:
        gaps.append({
            "code": "missing_endpoint",
            "field": f"returns.{key}",
            "reason": f"No observations available to compute {horizon}-session return.",
        })
        return {"pct": None, "start_id": None, "end_id": None}

    if target_is_trading_day and observations[-1]["session_date"] != target_date_str:
        gaps.append({
            "code": "missing_session_bar",
            "field": f"returns.{key}",
            "reason": f"Missing closing observation for {target_date_str}; cannot compute {horizon}-session return.",
        })
        return {"pct": None, "start_id": None, "end_id": None}

    if len(observations) < horizon + 1:
        gaps.append({
            "code": "insufficient_history",
            "field": f"returns.{key}",
            "reason": f"Need at least {horizon + 1} sessions for a {horizon}-session return (found {len(observations)}).",
        })
        return {"pct": None, "start_id": None, "end_id": observations[-1]["id"]}

    window = observations[-(horizon + 1) :]
    start_obs = window[0]
    end_obs = window[-1]

    start_day = date.fromisoformat(start_obs["session_date"])
    end_day = date.fromisoformat(end_obs["session_date"])
    expected_days = {d.isoformat() for d in trading_days_in_range(start_day, end_day)}
    actual_days = {obs["session_date"] for obs in window}
    missing_days = sorted(expected_days - actual_days)
    if missing_days:
        gaps.append({
            "code": "missing_bar",
            "field": f"returns.{key}",
            "reason": f"Missing trading bar(s) {', '.join(missing_days)} in {horizon}-session window.",
        })
        return {"pct": None, "start_id": start_obs["id"], "end_id": end_obs["id"]}

    for obs in window:
        if obs.get("basis") != PRICE_BASIS or obs.get("_corporate_action_unresolved"):
            gaps.append({
                "code": "unresolved_corporate_action",
                "field": f"returns.{key}",
                "reason": (
                    f"Observation {obs['id']} has unadjusted basis ({obs.get('basis')!r}) "
                    "or unresolved corporate action."
                ),
            })
            return {"pct": None, "start_id": start_obs["id"], "end_id": end_obs["id"]}

    move = compute_daily_move(end_obs["close"], start_obs["close"])
    if move["status"] != "ok":
        gaps.append({
            "code": "invalid_price",
            "field": f"returns.{key}",
            "reason": move["reason"] or f"Invalid close price in {horizon}-session return.",
        })
        return {"pct": None, "start_id": start_obs["id"], "end_id": end_obs["id"]}

    return {
        "pct": move["change_pct"],
        "start_id": start_obs["id"],
        "end_id": end_obs["id"],
    }


def unavailable_market(
    ticker: str, session_date: str, as_of: str, *, code: str, reason: str,
    field: str | None = None, revision: str = "unavailable",
) -> dict[str, Any]:
    """Keep the market contract intact when a source cannot supply a series."""
    gap = {"code": code, "reason": reason}
    if field is not None:
        gap["field"] = field
    return {
        "ticker": ticker,
        "session_date": session_date,
        "as_of": as_of,
        "status": "unavailable",
        "observations": [],
        "returns": _empty_returns(),
        "gaps": [gap],
        "revision": revision,
    }


def _published_timestamp(value: object) -> datetime:
    # Stored timestamps must be explicit. _to_ny_datetime(None) uses the current time.
    if not isinstance(value, str):
        raise TypeError("Expected a published timestamp string.")
    return _to_ny_datetime(value)


def _restore_missing_closes(
    current: dict[str, dict], prior: dict, ticker: str, target: date, cutoff: datetime,
) -> list[str]:
    """Recover missing trading days from compatible, already published history."""
    if not current or not is_us_trading_day(target):
        return []
    target_iso = target.isoformat()
    days = trading_days_in_range(target - timedelta(days=49), target)[-21:]
    missing = {d.isoformat() for d in days} - current.keys()
    if not missing or min(missing) <= min(current):
        return []

    try:
        prior_cutoff = _published_timestamp(prior["as_of"])
        prior_session = prior["session_date"]
        same_session = prior_session == target_iso
        if prior["ticker"] != ticker or prior["status"] != "ok" or prior_cutoff > cutoff:
            return []
        if same_session:
            if prior_cutoff < us_session_close(target):
                return []
        elif target_iso not in current or not min(missing) <= prior_session < target_iso:
            return []
        previous = {row["session_date"]: row for row in prior["observations"]}
        # A split or revision may have changed the basis of the earlier series.
        overlap = previous.keys() & current.keys()
        if not missing <= previous.keys() or not overlap:
            return []
        if not same_session and min(overlap) >= min(missing):
            return []
        for day in overlap:
            if previous[day]["close"] != current[day]["close"]:
                return []
        expected_currency = (
            current[target_iso]["currency"] if target_iso in current
            else next(iter(current.values()))["currency"]
        )
        for day in overlap | missing:
            row = previous[day]
            observed = _published_timestamp(row["observed_at"])
            if (row["id"] != f"px:{ticker}:{day}:close" or row["provider"] != "yfinance"
                    or row["currency"] != expected_currency
                    or row["basis"] != PRICE_BASIS or row.get("corporate_action_unresolved")
                    or not _is_finite_number(row["close"]) or row["close"] <= 0
                    or observed != us_session_close(date.fromisoformat(day))
                    or not observed <= _published_timestamp(row["fetched_at"]) <= prior_cutoff):
                return []
    except (KeyError, TypeError, ValueError, OverflowError):
        return []

    current.update({day: previous[day] for day in missing})
    return sorted(missing)


def get_session_market(
    ticker: str,
    session_date: str | date,
    as_of: str | datetime,
    *,
    provider: str = "fixture",
    fixture_dir: str | Path | None = None,
    observations_override: list[dict[str, Any]] | None = None,
    prior_market: dict | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Return point-in-time session closes, 5/20-session returns, and quality gaps."""
    session_date_str = session_date.isoformat() if isinstance(session_date, date) else str(session_date)[:10]
    as_of_iso = _to_ny_datetime(as_of).isoformat()

    security = get_security(ticker)
    if security is None:
        return unavailable_market(
            str(ticker).strip().upper(), session_date_str, as_of_iso,
            code="unsupported_ticker", field="ticker", revision=f"{provider}:unavailable",
            reason=f"Ticker {ticker!r} is not in the covered security catalog.",
        )

    canonical = security["ticker"]
    currency = security["currency"]
    gaps: list[dict[str, str]] = []

    if observations_override is not None:
        raw_series = copy.deepcopy(observations_override)
        revision = f"{provider}:override"
    elif provider == "fixture":
        try:
            raw_series, revision = _load_fixture_series(
                canonical,
                Path(fixture_dir) if fixture_dir is not None else None,
            )
        except Exception:
            return unavailable_market(
                canonical, session_date_str, as_of_iso, code="fixture_error",
                field="observations", reason="Market fixture unavailable.", revision="fixture:unavailable",
            )
    elif provider == "yfinance":
        yf_symbol = security["provider_symbols"]["yfinance"]
        try:
            raw_series, revision = _fetch_yfinance_series(yf_symbol, session_date_str, timeout=timeout)
        except Exception as exc:
            failure = "timeout" if isinstance(exc, TimeoutError) else "error"
            reason = "Market provider request timed out." if failure == "timeout" else "Market provider request failed."
            return unavailable_market(
                canonical, session_date_str, as_of_iso, code=f"provider_{failure}",
                field="observations", reason=reason, revision=f"yfinance:{session_date_str}:{failure}",
            )
    else:
        return unavailable_market(
            canonical, session_date_str, as_of_iso, code="unsupported_provider",
            field="provider", reason=f"Unsupported market history provider: {provider!r}.",
            revision=f"{provider}:unsupported",
        )

    as_of_dt = _to_ny_datetime(as_of_iso)
    normalized_by_date: dict[str, dict[str, Any]] = {}
    for item in raw_series:
        obs = _normalize_observation(
            item,
            ticker=canonical,
            currency=currency,
            default_provider=provider,
            default_fetched_at=as_of_iso,
        )
        if obs["session_date"] <= session_date_str and obs["close"] is not None:
            if _to_ny_datetime(obs["observed_at"]) <= as_of_dt:
                normalized_by_date[obs["session_date"]] = obs

    target_day = date.fromisoformat(session_date_str)
    if provider == "yfinance" and observations_override is None and prior_market:
        restored = _restore_missing_closes(normalized_by_date, prior_market, canonical, target_day, as_of_dt)
        if restored:
            revision += f":restored:{','.join(restored)}"
    observations = [normalized_by_date[d] for d in sorted(normalized_by_date)]

    target_is_trading_day = is_us_trading_day(target_day)
    if target_day.weekday() >= 5:
        gaps.append({
            "code": "weekend",
            "field": "session_date",
            "reason": f"{session_date_str} falls on a weekend when US markets are closed.",
        })
    elif is_us_market_holiday(target_day):
        gaps.append({
            "code": "market_holiday",
            "field": "session_date",
            "reason": f"{session_date_str} is a US market holiday.",
        })
    elif not observations or observations[-1]["session_date"] != session_date_str:
        gaps.append({
            "code": "missing_session_bar",
            "field": "observations",
            "reason": f"No closing observation recorded for trading session {session_date_str}.",
        })

    returns = {
        "5": _compute_window_return(
            observations,
            5,
            gaps=gaps,
            target_date_str=session_date_str,
            target_is_trading_day=target_is_trading_day,
        ),
        "20": _compute_window_return(
            observations,
            20,
            gaps=gaps,
            target_date_str=session_date_str,
            target_is_trading_day=target_is_trading_day,
        ),
    }

    # Strip internal marker flags before returning public observations.
    public_observations = [
        {k: v for k, v in obs.items() if not k.startswith("_")}
        for obs in observations
    ]

    if not public_observations:
        status = "unavailable"
    elif not target_is_trading_day:
        status = "stale"
    elif gaps:
        status = "partial"
    else:
        status = "ok"

    return {
        "ticker": canonical,
        "session_date": session_date_str,
        "as_of": as_of_iso,
        "status": status,
        "observations": public_observations,
        "returns": returns,
        "gaps": gaps,
        "revision": revision,
    }
