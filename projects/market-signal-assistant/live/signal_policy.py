"""Canonical signal-state policy layer.

Canonical hierarchy:
DATA_BLOCKED > BLOCKED > SUPPRESSED > WATCHLIST > ACTIONABLE

This layer is intentionally separate from legacy detailed `final_state` values so
existing storage/alerts keep working while briefs and future policy can reason in
cleaner buckets.
"""
from __future__ import annotations

from typing import Any

HARD_SEC_FLAGS = {"dilution", "offering", "merger", "bankruptcy", "auditor_change"}
HARD_EVENT_BLOCKERS = {"earnings_within_block_window", "recent_split_or_split_event", "corporate_action_uncertain"}


def _ctx(vector: dict[str, Any], name: str) -> dict[str, Any]:
    value = vector.get("contexts", {}).get(name, {})
    return value if isinstance(value, dict) else {}


def _treasury_flags(vector: dict[str, Any]) -> set[str]:
    macro = _ctx(vector, "macro")
    treasury = macro.get("treasury", {}) if isinstance(macro.get("treasury"), dict) else {}
    return {str(x) for x in treasury.get("risk_flags", []) or []}


def _weak_benchmarks(vector: dict[str, Any]) -> bool:
    macro = _ctx(vector, "macro")
    proxies = macro.get("proxies", {}) if isinstance(macro.get("proxies"), dict) else {}
    weak = 0
    for sym in ("SPY", "QQQ"):
        row = proxies.get(sym, {}) if isinstance(proxies.get(sym), dict) else {}
        if row.get("trend_state") != "BULLISH":
            weak += 1
    return weak >= 1


def classify_signal_state(vector: dict[str, Any], final_state: str, actionable: bool) -> dict[str, Any]:
    reasons: list[str] = []
    confidence = float(vector.get("confidence") or 0.0)
    contexts = vector.get("contexts", {}) if isinstance(vector.get("contexts"), dict) else {}
    price = _ctx(vector, "price")
    event = _ctx(vector, "event")
    news = _ctx(vector, "news")
    provider = _ctx(vector, "provider")
    macro = _ctx(vector, "macro")

    # 1. DATA_BLOCKED: stale/missing critical provider data.
    if vector.get("data_health") != "OK" or vector.get("time_sync_status") not in {"OK", "UNKNOWN_OK"}:
        reasons.append("critical_data_health_or_time_block")
        return _result("DATA_BLOCKED", confidence, reasons)
    if price.get("has_data") is not True:
        reasons.append("missing_price_context")
        return _result("DATA_BLOCKED", confidence, reasons)
    if macro.get("available") is False:
        reasons.append("missing_macro_context")
        return _result("DATA_BLOCKED", confidence, reasons)

    # 2. BLOCKED: hard event/provider conflicts.
    event_blockers = {str(x) for x in event.get("blockers", []) or []}
    sec = event.get("sec", {}) if isinstance(event.get("sec"), dict) else {}
    sec_flags = {str(x) for x in sec.get("event_flags", []) or []}
    if event_blockers & HARD_EVENT_BLOCKERS:
        reasons.extend(sorted(event_blockers & HARD_EVENT_BLOCKERS))
        return _result("BLOCKED", confidence, reasons)
    if sec_flags & HARD_SEC_FLAGS:
        reasons.extend(f"sec_{x}" for x in sorted(sec_flags & HARD_SEC_FLAGS))
        return _result("BLOCKED", confidence, reasons)
    if provider.get("provider_conflict") is True:
        reasons.append("provider_conflict")
        return _result("BLOCKED", confidence, reasons)

    treasury_flags = _treasury_flags(vector)
    rate_stress = bool(treasury_flags & {"long_rate_stress", "front_end_rate_stress"})
    negative_event_or_news = bool(news.get("binary_event_risk") or event.get("binary_event_window"))
    if rate_stress and negative_event_or_news and final_state in {"ACTIONABLE_GOLDEN", "CONFIRMED", "TRIGGERED"}:
        reasons.append("rate_stress_plus_event_or_news_risk")
        return _result("BLOCKED", confidence, reasons)

    # 3. SUPPRESSED: valid setup, hostile context, not actionable.
    suppressed = False
    if final_state in {"GOLDEN_SUPPRESSED", "GOLDEN_ENTRY_BLOCKED", "GOLDEN_EXHAUSTED"}:
        suppressed = True
        reasons.append(final_state.lower())
    if rate_stress:
        confidence = max(0.0, confidence - 10.0)
        reasons.append("rate_stress_confidence_downgrade")
        if _weak_benchmarks(vector) and vector.get("setup_state") in {"GOLDEN", "CONFIRMED"}:
            suppressed = True
            reasons.append("rate_stress_plus_weak_spy_qqq")
    vix_ts = macro.get("vix_term_structure", {}) if isinstance(macro.get("vix_term_structure"), dict) else {}
    if vix_ts.get("front_month_stress") and vector.get("setup_state") in {"GOLDEN", "CONFIRMED"}:
        suppressed = True
        reasons.append("vix_term_structure_stress")
    health = provider.get("health", {}) if isinstance(provider.get("health"), dict) else {}
    if health.get("status") == "DEGRADED" and vector.get("setup_state") in {"GOLDEN", "CONFIRMED"}:
        suppressed = True
        reasons.append("provider_health_degraded")
    if news.get("available") is False and vector.get("setup_state") == "GOLDEN":
        suppressed = True
        reasons.append("weak_news_confirmation")
    if suppressed:
        return _result("SUPPRESSED", confidence, reasons)

    # 4/5. ACTIONABLE only when detailed resolver says actionable and checks aligned.
    if actionable and final_state == "ACTIONABLE_GOLDEN":
        return _result("ACTIONABLE", confidence, reasons)
    return _result("WATCHLIST", confidence, reasons or ["incomplete_confirmation"])


def _result(signal_state: str, confidence: float, reasons: list[str]) -> dict[str, Any]:
    return {
        "signal_state": signal_state,
        "signal_confidence": round(max(0.0, min(100.0, confidence)), 2),
        "signal_policy_reasons": sorted(set(reasons)),
    }
