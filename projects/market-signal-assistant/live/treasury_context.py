"""Treasury yield-curve context for regime/rate stress."""
from __future__ import annotations

from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

from live.provider_health import record_provider_result
from live.providers.base import ProviderConfig
from live.providers.treasury import TreasuryCsvProvider, parse_latest_yield_curve


def compute_treasury_context() -> dict[str, Any]:
    cfg = ProviderConfig(ROOT / "config" / "data_providers.json")
    if not cfg.external_calls_enabled or not cfg.provider_enabled("treasury_csv"):
        return {"status": "DATA_BLOCKED", "available": False, "reason": "treasury_csv_disabled", "curve": None, "risk_flags": []}
    result = TreasuryCsvProvider(cfg).daily_treasury_rates()
    record_provider_result(result)
    curve = parse_latest_yield_curve(result)
    if not result.available or not curve:
        return {"status": "DATA_BLOCKED", "available": False, "reason": "treasury_curve_unavailable", "provider_status": result.status, "error": result.error, "curve": curve, "risk_flags": []}

    spread_10y_2y = round(curve["10y"] - curve["2y"], 3)
    spread_10y_3m = round(curve["10y"] - curve["3m"], 3)
    risk_flags: list[str] = []
    if spread_10y_2y < 0:
        risk_flags.append("2s10s_inversion")
    if spread_10y_3m < 0:
        risk_flags.append("3m10y_inversion")
    if curve["10y"] >= 4.75 or curve["30y"] >= 5.0:
        risk_flags.append("long_rate_stress")
    if curve["3m"] >= 5.0:
        risk_flags.append("front_end_rate_stress")

    if "long_rate_stress" in risk_flags or "front_end_rate_stress" in risk_flags:
        regime_bias = "RATE_STRESS"
    elif any("inversion" in f for f in risk_flags):
        regime_bias = "LATE_CYCLE_CAUTION"
    else:
        regime_bias = "NEUTRAL"

    return {
        "status": "OK",
        "available": True,
        "curve": curve,
        "spreads": {"10y_2y": spread_10y_2y, "10y_3m": spread_10y_3m},
        "risk_flags": risk_flags,
        "regime_bias": regime_bias,
        "provider": "treasury_csv",
        "cached": result.cached,
        "fetched_at": result.fetched_at,
        "confidence": 90.0,
    }
