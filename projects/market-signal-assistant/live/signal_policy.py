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
    reason_codes = _base_reason_codes(vector)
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
        reason_codes.add("CRITICAL_DATA_BLOCK")
        return _result("DATA_BLOCKED", confidence, reasons, reason_codes)
    if price.get("has_data") is not True:
        reasons.append("missing_price_context")
        reason_codes.add("MISSING_PRICE_CONTEXT")
        return _result("DATA_BLOCKED", confidence, reasons, reason_codes)
    if macro.get("available") is False:
        reasons.append("missing_macro_context")
        reason_codes.add("MISSING_MACRO_CONTEXT")
        return _result("DATA_BLOCKED", confidence, reasons, reason_codes)

    tradability = _ctx(vector, "tradability")
    if tradability.get("status") == "UNKNOWN" or vector.get("tradability_status") == "UNKNOWN":
        reasons.append("tradability_unknown")
        reason_codes.add("TRADABILITY_UNKNOWN")
        if final_state == "ACTIONABLE_GOLDEN":
            return _result("SUPPRESSED", confidence, reasons, reason_codes)
    elif final_state == "TRADABILITY_BLOCKED" or vector.get("tradability_status") != "TRADABLE" or tradability.get("status") == "BLOCKED":
        reasons.append("tradability_blocked")
        reason_codes.add("TRADABILITY_BLOCKED")
        return _result("BLOCKED", confidence, reasons, reason_codes)

    # 2. BLOCKED: hard event/provider conflicts.
    event_blockers = {str(x) for x in event.get("blockers", []) or []}
    sec = event.get("sec", {}) if isinstance(event.get("sec"), dict) else {}
    sec_flags = {str(x) for x in sec.get("event_flags", []) or []}
    if event_blockers & HARD_EVENT_BLOCKERS:
        reasons.extend(sorted(event_blockers & HARD_EVENT_BLOCKERS))
        reason_codes.update(_code_from_blocker(x) for x in event_blockers & HARD_EVENT_BLOCKERS)
        return _result("BLOCKED", confidence, reasons, reason_codes)
    if sec_flags & HARD_SEC_FLAGS:
        reasons.extend(f"sec_{x}" for x in sorted(sec_flags & HARD_SEC_FLAGS))
        reason_codes.update(f"SEC_{x.upper()}" for x in sec_flags & HARD_SEC_FLAGS)
        return _result("BLOCKED", confidence, reasons, reason_codes)
    if provider.get("provider_conflict") is True:
        reasons.append("provider_conflict")
        reason_codes.add("PROVIDER_CONFLICT")
        return _result("BLOCKED", confidence, reasons, reason_codes)

    treasury_flags = _treasury_flags(vector)
    rate_stress = bool(treasury_flags & {"long_rate_stress", "front_end_rate_stress"})
    # GDELT/news mentions are context-only because they are noisy; only official
    # SEC/corporate-action event windows hard-block when combined with rate stress.
    negative_event_or_news = bool(event.get("binary_event_window"))
    if rate_stress and negative_event_or_news and final_state in {"ACTIONABLE_GOLDEN", "CONFIRMED", "TRIGGERED"}:
        reasons.append("rate_stress_plus_event_or_news_risk")
        reason_codes.update({"RATE_STRESS", "EVENT_RISK_ACTIVE"})
        return _result("BLOCKED", confidence, reasons, reason_codes)

    # 3. SUPPRESSED: valid setup, hostile context, not actionable.
    suppressed = False
    if final_state in {"GOLDEN_SUPPRESSED", "GOLDEN_ENTRY_BLOCKED", "GOLDEN_EXHAUSTED"}:
        suppressed = True
        reasons.append(final_state.lower())
    if rate_stress:
        confidence = max(0.0, confidence - 10.0)
        reasons.append("rate_stress_confidence_downgrade")
        reason_codes.add("RATE_STRESS")
        if _weak_benchmarks(vector) and vector.get("setup_state") in {"GOLDEN", "CONFIRMED"}:
            suppressed = True
            reasons.append("rate_stress_plus_weak_spy_qqq")
            reason_codes.add("WEAK_BENCHMARKS")
    vix_ts = macro.get("vix_term_structure", {}) if isinstance(macro.get("vix_term_structure"), dict) else {}
    if vix_ts.get("front_month_stress") and vector.get("setup_state") in {"GOLDEN", "CONFIRMED"}:
        suppressed = True
        reasons.append("vix_term_structure_stress")
        reason_codes.add("VIX_TERM_STRUCTURE_STRESS")
    health = provider.get("health", {}) if isinstance(provider.get("health"), dict) else {}
    if health.get("status") == "DEGRADED" and vector.get("setup_state") in {"GOLDEN", "CONFIRMED"}:
        suppressed = True
        reasons.append("provider_health_degraded")
        reason_codes.add("PROVIDER_HEALTH_DEGRADED")
    if news.get("available") is False and vector.get("setup_state") == "GOLDEN":
        suppressed = True
        reasons.append("weak_news_confirmation")
        reason_codes.add("WEAK_NEWS_CONFIRMATION")
    if suppressed:
        return _result("SUPPRESSED", confidence, reasons, reason_codes)

    # 4/5. ACTIONABLE only when detailed resolver says actionable and checks aligned.
    if actionable and final_state == "ACTIONABLE_GOLDEN":
        return _result("ACTIONABLE", confidence, reasons, reason_codes)
    if not reasons:
        reasons.append("incomplete_confirmation")
    return _result("WATCHLIST", confidence, reasons, reason_codes)


def _base_reason_codes(vector: dict[str, Any]) -> set[str]:
    codes: set[str] = set()
    why_not = {str(x) for x in vector.get("why_not", []) or []}
    if "binary_event_window" in why_not:
        codes.add("EVENT_RISK_ACTIVE")
    if "long_rate_stress" in why_not or "front_end_rate_stress" in why_not:
        codes.add("RATE_STRESS")
    if "no_abnormal_volume" in why_not:
        codes.add("NO_VOLUME_CONFIRMATION")
    if "relative_strength_weak" in why_not:
        codes.add("WEAK_RELATIVE_STRENGTH")
    if "trend_not_bullish" in why_not:
        codes.add("TREND_NOT_BULLISH")
    if "extended_move_risk" in why_not or "golden_exhausted" in why_not:
        codes.add("EXTENSION_RISK")
    for blocker in vector.get("blockers", []) or []:
        codes.add(_code_from_blocker(str(blocker)))
    return codes


def _code_from_blocker(blocker: str) -> str:
    mapping = {
        "earnings_within_block_window": "EARNINGS_IMMINENT",
        "recent_split_or_split_event": "CORPORATE_ACTION_RISK",
        "corporate_action_uncertain": "CORPORATE_ACTION_UNCERTAIN",
        "data_health_not_ok": "CRITICAL_DATA_BLOCK",
        "time_sync_not_ok": "TIME_SYNC_BLOCK",
    }
    return mapping.get(blocker, blocker.upper())


def _result(signal_state: str, confidence: float, reasons: list[str], reason_codes: set[str]) -> dict[str, Any]:
    return {
        "signal_state": signal_state,
        "signal_confidence": round(max(0.0, min(100.0, confidence)), 2),
        "signal_policy_reasons": sorted(set(reasons)),
        "signal_reason_codes": sorted(reason_codes),
    }
