"""Macro expectation consensus from no-key market proxies.

This stays observe-only and fail-closed: if enabled providers cannot return fresh
benchmark data, the context is explicitly unavailable instead of silently using
stale/local assumptions.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from live.price_context import compute_price_context
from live.providers.base import ProviderConfig


def _proxy(symbol: str) -> dict[str, object]:
    ctx = compute_price_context(symbol).to_dict()
    return {
        "symbol": symbol,
        "available": bool(ctx.get("has_data")),
        "latest_close": ctx.get("latest_close"),
        "trend_state": ctx.get("trend_state"),
        "volume_state": ctx.get("volume_state"),
        "distance_from_ma20_atr": ctx.get("distance_from_ma20_atr"),
        "blockers": ctx.get("blockers", []),
    }


def compute_macro_expectation_consensus(symbol: str | None = None) -> dict[str, object]:
    cfg = ProviderConfig(ROOT / "config" / "data_providers.json")
    if not cfg.external_calls_enabled or not cfg.provider_enabled("yahoo_chart"):
        return {
            "status": "DATA_BLOCKED",
            "reason": "real_macro_provider_unavailable",
            "expectation_consensus_score": None,
            "source_agreement": None,
            "divergence_flags": [],
            "leading_source": None,
            "confidence": 0.0,
            "available": False,
        }

    spy = _proxy("SPY")
    qqq = _proxy("QQQ")
    vix = _proxy("^VIX")
    proxies = {"SPY": spy, "QQQ": qqq, "^VIX": vix}
    missing = [k for k, v in proxies.items() if not v.get("available")]
    if missing:
        return {
            "status": "DATA_BLOCKED",
            "reason": "missing_fresh_macro_proxy_data",
            "missing": missing,
            "proxies": proxies,
            "expectation_consensus_score": None,
            "source_agreement": None,
            "divergence_flags": [],
            "leading_source": None,
            "confidence": 0.0,
            "available": False,
        }

    score = 50.0
    if spy.get("trend_state") == "BULLISH":
        score += 15
    else:
        score -= 15
    if qqq.get("trend_state") == "BULLISH":
        score += 15
    else:
        score -= 15
    if vix.get("trend_state") == "BULLISH":
        score -= 10
    else:
        score += 5
    score = max(0.0, min(100.0, round(score, 2)))

    divergence_flags: list[str] = []
    if spy.get("trend_state") != qqq.get("trend_state"):
        divergence_flags.append("spy_qqq_trend_divergence")
    if vix.get("trend_state") == "BULLISH" and (spy.get("trend_state") == "BULLISH" or qqq.get("trend_state") == "BULLISH"):
        divergence_flags.append("vix_rising_against_equity_strength")

    return {
        "status": "OK",
        "available": True,
        "expectation_consensus_score": score,
        "source_agreement": "HIGH" if not divergence_flags else "MIXED",
        "divergence_flags": divergence_flags,
        "leading_source": "yahoo_chart",
        "confidence": 70.0 if not divergence_flags else 55.0,
        "proxies": proxies,
    }
