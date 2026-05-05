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
from live.treasury_context import compute_treasury_context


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
    vix9d = _proxy("^VIX9D")
    vix3m = _proxy("^VIX3M")
    treasury = compute_treasury_context()
    proxies = {"SPY": spy, "QQQ": qqq, "^VIX": vix, "^VIX9D": vix9d, "^VIX3M": vix3m}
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
    vix_term_structure: dict[str, object] = {"available": False}
    if vix.get("available") and vix3m.get("available"):
        ratio = round(float(vix.get("latest_close") or 0) / float(vix3m.get("latest_close") or 1), 3)
        vix_term_structure = {"available": True, "vix_vix3m": ratio, "front_month_stress": ratio >= 1.0}
        if ratio >= 1.0:
            score -= 12
    if vix9d.get("available") and vix.get("available"):
        ratio9d = round(float(vix9d.get("latest_close") or 0) / float(vix.get("latest_close") or 1), 3)
        vix_term_structure["vix9d_vix"] = ratio9d
        if ratio9d >= 1.05:
            score -= 6
    for flag in treasury.get("risk_flags", []) if treasury.get("available") else []:
        if flag in {"long_rate_stress", "front_end_rate_stress"}:
            score -= 10
        elif "inversion" in flag:
            score -= 5
    score = max(0.0, min(100.0, round(score, 2)))

    divergence_flags: list[str] = []
    if spy.get("trend_state") != qqq.get("trend_state"):
        divergence_flags.append("spy_qqq_trend_divergence")
    if vix.get("trend_state") == "BULLISH" and (spy.get("trend_state") == "BULLISH" or qqq.get("trend_state") == "BULLISH"):
        divergence_flags.append("vix_rising_against_equity_strength")
    if vix_term_structure.get("front_month_stress"):
        divergence_flags.append("vix_term_structure_stress")
    if float(vix_term_structure.get("vix9d_vix") or 0) >= 1.05:
        divergence_flags.append("near_term_vix_stress")
    if treasury.get("available") and treasury.get("risk_flags"):
        divergence_flags.extend(str(x) for x in treasury.get("risk_flags", []))

    return {
        "status": "OK",
        "available": True,
        "expectation_consensus_score": score,
        "source_agreement": "HIGH" if not divergence_flags else "MIXED",
        "divergence_flags": divergence_flags,
        "leading_source": "yahoo_chart",
        "confidence": 70.0 if not divergence_flags else 55.0,
        "proxies": proxies,
        "treasury": treasury,
        "vix_term_structure": vix_term_structure,
    }
