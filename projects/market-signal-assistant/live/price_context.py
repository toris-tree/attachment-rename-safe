"""Price context from local candles. No external calls."""
from __future__ import annotations

import statistics
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import os

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import MARKET_DB, connect
from live.providers.base import ProviderConfig
from live.provider_health import record_provider_result
from live.providers.yahoo import YahooChartProvider, parse_yahoo_candles
from live.providers.stooq import StooqProvider, parse_stooq_candles
from live.providers.massive import MassiveProvider, parse_massive_aggs


@dataclass(frozen=True)
class PriceContext:
    symbol: str
    has_data: bool
    latest_close: float | None
    latest_volume: float | None
    ma20: float | None
    ma50: float | None
    atr14: float | None
    volume_zscore: float | None
    rvol: float | None
    distance_from_ma20_atr: float | None
    trend_state: str
    volume_state: str
    blockers: list[str]
    why: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def fetch_candles(symbol: str, timeframe: str = "1d", limit: int = 80) -> list[dict[str, Any]]:
    with connect(MARKET_DB) as con:
        rows = con.execute("SELECT * FROM candles WHERE symbol=? AND timeframe=? ORDER BY candle_timestamp DESC LIMIT ?", (symbol.upper(), timeframe, limit)).fetchall()
    local_rows = [dict(r) for r in reversed(rows)]
    if local_rows:
        return local_rows
    provider_rows = fetch_provider_candles(symbol, timeframe, limit)
    if provider_rows:
        return provider_rows
    return []


def _observed_at_from_epoch(ts: int | float | None) -> str:
    if ts is None:
        return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return datetime.fromtimestamp(float(ts), timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _normalize_yahoo_row(symbol: str, row: dict[str, Any]) -> dict[str, Any]:
    observed_at = _observed_at_from_epoch(row.get("ts"))
    return {
        "symbol": symbol.upper(),
        "timeframe": "1d",
        "candle_timestamp": observed_at,
        "observed_at": observed_at,
        "open": row.get("open"),
        "high": row.get("high"),
        "low": row.get("low"),
        "close": row.get("close"),
        "volume": row.get("volume"),
        "source": "yahoo_chart",
    }


def _normalize_stooq_row(symbol: str, row: dict[str, Any]) -> dict[str, Any]:
    date = row.get("date") or datetime.now(timezone.utc).date().isoformat()
    observed_at = f"{date}T21:00:00Z"
    return {
        "symbol": symbol.upper(),
        "timeframe": "1d",
        "candle_timestamp": observed_at,
        "observed_at": observed_at,
        "open": row.get("open"),
        "high": row.get("high"),
        "low": row.get("low"),
        "close": row.get("close"),
        "volume": row.get("volume"),
        "source": "stooq",
    }


def _normalize_massive_row(symbol: str, row: dict[str, Any]) -> dict[str, Any]:
    observed_at = _observed_at_from_epoch(row.get("ts"))
    return {
        "symbol": symbol.upper(),
        "timeframe": "1d",
        "candle_timestamp": observed_at,
        "observed_at": observed_at,
        "open": row.get("open"),
        "high": row.get("high"),
        "low": row.get("low"),
        "close": row.get("close"),
        "volume": row.get("volume"),
        "source": "massive_aggs",
    }


def fetch_provider_candles(symbol: str, timeframe: str = "1d", limit: int = 80) -> list[dict[str, Any]]:
    if timeframe != "1d":
        return []
    try:
        cfg = ProviderConfig(ROOT / "config" / "data_providers.json")
        if cfg.provider_enabled("massive") and os.environ.get("MSA_SKIP_MASSIVE") != "1":
            massive = MassiveProvider(cfg).aggregates(symbol)
            record_provider_result(massive)
            m_rows = parse_massive_aggs(massive)
            if massive.available and m_rows:
                return [_normalize_massive_row(symbol, r) for r in m_rows[-limit:]]
        yahoo = YahooChartProvider(cfg).candles(symbol, range_="6mo", interval="1d")
        record_provider_result(yahoo)
        y_rows = parse_yahoo_candles(yahoo)
        if yahoo.available and y_rows:
            return [_normalize_yahoo_row(symbol, r) for r in y_rows[-limit:]]
        stooq = StooqProvider(cfg).candles(symbol)
        record_provider_result(stooq)
        s_rows = parse_stooq_candles(stooq)
        if stooq.available and s_rows:
            return [_normalize_stooq_row(symbol, r) for r in s_rows[-limit:]]
    except Exception:
        return []
    return []


def _latest_candle_timestamp(rows: list[dict[str, Any]]) -> float:
    if not rows:
        return 0.0
    raw = rows[-1].get("candle_timestamp") or rows[-1].get("observed_at")
    if isinstance(raw, datetime):
        return raw.timestamp()
    if not raw:
        return 0.0
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def sma(values: list[float], n: int) -> float | None:
    if len(values) < n:
        return None
    return sum(values[-n:]) / n


def atr(candles: list[dict[str, Any]], n: int = 14) -> float | None:
    if len(candles) < n + 1:
        return None
    trs: list[float] = []
    for i in range(1, len(candles)):
        high = float(candles[i]["high"])
        low = float(candles[i]["low"])
        prev_close = float(candles[i-1]["close"])
        trs.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    return sum(trs[-n:]) / n if len(trs) >= n else None


def compute_price_context(symbol: str) -> PriceContext:
    candles = fetch_candles(symbol, "1d", 80)
    if not candles:
        return PriceContext(symbol.upper(), False, None, None, None, None, None, None, None, None, "NO_DATA", "NO_DATA", ["no_candles"], [])
    closes = [float(c["close"]) for c in candles]
    vols = [float(c["volume"] or 0) for c in candles]
    latest_close = closes[-1]
    latest_volume = vols[-1]
    ma20 = sma(closes, 20)
    ma50 = sma(closes, 50)
    atr14 = atr(candles, 14)
    vol_base = vols[-21:-1] if len(vols) >= 21 else vols[:-1]
    volume_z = None
    rvol = None
    if vol_base:
        avg = sum(vol_base) / len(vol_base)
        rvol = latest_volume / avg if avg else None
        if len(vol_base) >= 2:
            stdev = statistics.pstdev(vol_base)
            volume_z = (latest_volume - avg) / stdev if stdev else 0.0
    dist_atr = None
    if ma20 and atr14 and atr14 > 0:
        dist_atr = (latest_close - ma20) / atr14
    why: list[str] = []
    blockers: list[str] = []
    if ma20 and latest_close > ma20:
        trend_state = "BULLISH"
        why.append("price_above_20ma")
    elif ma20:
        trend_state = "BELOW_20MA"
        blockers.append("price_below_20ma")
    else:
        trend_state = "UNKNOWN"
    if volume_z is not None and volume_z >= 3:
        volume_state = "GOLDEN_VOLUME"
        why.append("volume_zscore_gte_3")
    elif volume_z is not None and volume_z >= 2:
        volume_state = "STRONG_VOLUME"
        why.append("volume_zscore_gte_2")
    elif volume_z is not None and volume_z >= 1:
        volume_state = "NOTABLE_VOLUME"
    else:
        volume_state = "NORMAL_VOLUME"
    if dist_atr is not None and dist_atr > 2.5:
        blockers.append("overextended_gt_2_5_atr_from_ma20")
    return PriceContext(symbol.upper(), True, latest_close, latest_volume, ma20, ma50, atr14, None if volume_z is None else round(volume_z, 3), None if rvol is None else round(rvol, 3), None if dist_atr is None else round(dist_atr, 3), trend_state, volume_state, blockers, why)


# Conservative extension/volume nuance helper added after scan review.
def enrich_price_risk(price_context: dict) -> dict:
    """Add extension and tiered volume warnings to price context."""
    warnings = list(price_context.get("warnings", []) or [])
    why = list(price_context.get("why", []) or [])
    blockers = list(price_context.get("blockers", []) or [])

    dist = price_context.get("distance_from_ma20_atr")
    vz = price_context.get("volume_zscore")

    if isinstance(dist, (int, float)):
        if dist > 2.5:
            blockers.append("golden_exhausted_gt_2_5atr_from_20ma")
            warnings.append("GOLDEN_EXHAUSTED")
        elif dist > 1.5:
            warnings.append("extended_move_risk_gt_1_5atr_from_20ma")

    if isinstance(vz, (int, float)):
        if vz < 1:
            price_context["volume_tier"] = "LOW_CONVICTION_VOLUME"
        elif vz < 3:
            price_context["volume_tier"] = "NORMAL_CONFIRMATION"
        else:
            price_context["volume_tier"] = "GOLDEN_VOLUME"

    price_context["warnings"] = sorted(set(warnings))
    price_context["why"] = sorted(set(why))
    price_context["blockers"] = sorted(set(blockers))
    return price_context
