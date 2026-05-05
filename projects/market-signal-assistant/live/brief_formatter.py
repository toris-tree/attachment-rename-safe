"""Human-readable ticker brief formatting for MSA scan results."""
from __future__ import annotations

from typing import Any

TRANSLATIONS = {
    "trend_above_20ma": "Bullish trend detected",
    "price_above_20ma": "Bullish trend detected",
    "binary_event_window": "Possible event or news-related risk",
    "long_rate_stress": "Higher interest rate environment adds pressure",
    "front_end_rate_stress": "Short-term rates are adding pressure",
    "no_abnormal_volume": "No strong volume confirmation",
    "relative_strength_weak": "Stock is underperforming peers",
    "trend_not_bullish": "Trend is not bullish yet",
    "extended_move_risk": "Move may be extended",
    "golden_exhausted": "Move looks exhausted",
    "suppressed_by_regime": "Market regime is suppressing the setup",
    "rate_stress_confidence_downgrade": "Rate stress lowers confidence",
    "rate_stress_plus_event_or_news_risk": "Rate stress plus event/news risk blocks action",
    "earnings_within_block_window": "Earnings are too close",
    "recent_split_or_split_event": "Recent split/corporate action may distort signals",
    "provider_conflict": "Provider data conflict detected",
    "incomplete_confirmation": "Setup needs more confirmation",
}

CODE_TRANSLATIONS = {
    "EVENT_RISK_ACTIVE": "Event/news risk is active",
    "RATE_STRESS": "Rate stress is active",
    "NO_VOLUME_CONFIRMATION": "No strong volume confirmation",
    "WEAK_RELATIVE_STRENGTH": "Weak relative strength",
    "TREND_NOT_BULLISH": "Trend is not bullish yet",
    "EXTENSION_RISK": "Extension risk",
    "EARNINGS_IMMINENT": "Earnings are imminent",
    "CORPORATE_ACTION_RISK": "Corporate-action risk",
    "PROVIDER_CONFLICT": "Provider conflict",
    "CRITICAL_DATA_BLOCK": "Critical data issue",
    "TRADABILITY_UNKNOWN": "Tradability reference data is incomplete",
    "TRADABILITY_BLOCKED": "Tradability is blocked",
}


def humanize(items: list[Any] | None) -> list[str]:
    out: list[str] = []
    for item in items or []:
        key = str(item)
        out.append(TRANSLATIONS.get(key, CODE_TRANSLATIONS.get(key, key.replace("_", " ").title())))
    return out


def format_ticker_brief(result: dict[str, Any]) -> str:
    sv = result.get("state_vector", result)
    if not isinstance(sv, dict):
        sv = {}

    symbol = result.get("symbol") or sv.get("symbol", "UNKNOWN")
    signal_state = result.get("signal_state") or sv.get("signal_state", "UNKNOWN")
    final_state = result.get("final_state") or sv.get("final_state")
    actionable = bool(result.get("actionable") or sv.get("actionable"))

    why_now = humanize(result.get("why_now") or sv.get("why_now"))
    why_not = humanize(result.get("why_not") or sv.get("why_not"))
    reason_codes = humanize(result.get("signal_reason_codes") or sv.get("signal_reason_codes"))
    policy_reasons = humanize(result.get("signal_policy_reasons") or sv.get("signal_policy_reasons"))

    setup_line = "Bullish setup detected, but conditions are not favorable."
    if signal_state == "ACTIONABLE":
        setup_line = "High-quality setup detected with favorable conditions."
    elif signal_state == "WATCHLIST":
        setup_line = "Setup forming, but needs confirmation."
    elif signal_state == "SUPPRESSED":
        setup_line = "Valid setup, but current conditions reduce reliability."
    elif signal_state == "BLOCKED":
        setup_line = "Setup is blocked by hard risk or data policy."
    elif signal_state == "DATA_BLOCKED":
        setup_line = "Critical data is stale or unavailable."

    contexts = sv.get("contexts", {}) if isinstance(sv.get("contexts"), dict) else {}
    macro = contexts.get("macro", {}) if isinstance(contexts.get("macro"), dict) else {}
    treasury = macro.get("treasury", {}) if isinstance(macro.get("treasury"), dict) else {}
    regime = str(sv.get("regime_state", "UNKNOWN"))
    regime_line = f"- {regime.replace('_', '-').title()} overall"
    if treasury.get("regime_bias") == "RATE_STRESS":
        regime_line += ", but interest rates are elevated"

    decision = "Eligible candidate." if actionable else "Do not act."
    label = f"{signal_state} ({final_state})" if final_state and final_state != signal_state else str(signal_state)

    lines = [
        f"{symbol} — {label}",
        "",
        setup_line,
        "",
        "Market context:",
        regime_line,
        "",
        "Decision:",
        decision,
        "",
        "Reasons:",
    ]

    reasons = []
    for group in (reason_codes, policy_reasons, why_not):
        for item in group:
            if item not in reasons:
                reasons.append(item)
    if not reasons and why_now:
        reasons = why_now
    if not reasons:
        reasons = ["No major blockers detected."]

    for r in reasons[:8]:
        lines.append(f"- {r}")

    if why_now:
        lines.extend(["", "Positive evidence:"])
        for r in why_now[:5]:
            lines.append(f"- {r}")

    lines.append("")
    lines.append("→ Wait for clearer confirmation or improved conditions" if not actionable else "→ Eligible for review under observe-only policy")
    return "\n".join(lines)
