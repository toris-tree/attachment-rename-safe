"""Earnings and corporate-action risk blockers from free/no-key sources."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

from live.provider_health import record_provider_result
from live.providers.base import ProviderConfig
from live.providers.yahoo import YahooChartProvider, parse_yahoo_events


def _event_day(event: dict[str, Any]) -> datetime | None:
    raw = event.get("date") or event.get("startdatetime") or event.get("earningsDate")
    if raw is None:
        return None
    try:
        return datetime.fromtimestamp(float(raw), timezone.utc)
    except Exception:
        return None


def _days_from_now(dt: datetime) -> int:
    return int(round((dt - datetime.now(timezone.utc)).total_seconds() / 86400))


def compute_corporate_actions_context(symbol: str, earnings_block_days: int = 7) -> dict[str, Any]:
    sym = symbol.upper()
    cfg = ProviderConfig(ROOT / "config" / "data_providers.json")
    if not cfg.external_calls_enabled or not cfg.provider_enabled("yahoo_chart"):
        return {"status": "DATA_BLOCKED", "available": False, "symbol": sym, "reason": "yahoo_chart_disabled", "events": {}, "blockers": []}

    result = YahooChartProvider(cfg).chart_events(sym, range_="6mo", interval="1d")
    record_provider_result(result)
    events = parse_yahoo_events(result)
    if not result.available:
        return {"status": "DATA_BLOCKED", "available": False, "symbol": sym, "reason": "corporate_action_events_unavailable", "provider_status": result.status, "error": result.error, "events": events, "blockers": ["corporate_action_uncertain"]}

    blockers: list[str] = []
    warnings: list[str] = []
    upcoming_earnings: list[dict[str, Any]] = []
    for ev in events.get("earnings", []):
        dt = _event_day(ev)
        if not dt:
            continue
        days = _days_from_now(dt)
        if 0 <= days <= earnings_block_days:
            upcoming_earnings.append({"days_until": days, "date": dt.date().isoformat(), "raw": ev})
    if upcoming_earnings:
        blockers.append("earnings_within_block_window")

    recent_splits = events.get("splits", [])[-3:]
    recent_dividends = events.get("dividends", [])[-5:]
    if recent_splits:
        blockers.append("recent_split_or_split_event")
    if recent_dividends:
        warnings.append("recent_dividend_event")

    return {
        "status": "OK",
        "available": True,
        "symbol": sym,
        "events": events,
        "upcoming_earnings": upcoming_earnings,
        "recent_splits": recent_splits,
        "recent_dividends": recent_dividends,
        "blockers": sorted(set(blockers)),
        "warnings": sorted(set(warnings)),
        "golden_allowed": not blockers,
        "provider": "yahoo_chart",
        "cached": result.cached,
        "fetched_at": result.fetched_at,
        "confidence": 60.0,
    }
