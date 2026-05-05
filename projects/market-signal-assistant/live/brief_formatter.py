"""Human-readable ticker brief formatting for MSA scan results."""
from __future__ import annotations

from typing import Any

TRANSLATIONS = {
    "trend_above_20ma": "Bullish trend detected",
    "price_above_20ma": "Bullish trend detected",
    "relative_strength_positive": "Strong relative strength",
    "binary_event_window": "Possible event or news-related risk",
    "long_rate_stress": "Elevated rates lower confidence",
    "front_end_rate_stress": "Short-term rates lower confidence",
    "no_abnormal_volume": "No strong volume confirmation",
    "relative_strength_weak": "Weak relative strength",
    "trend_not_bullish": "Trend is not bullish yet",
    "extended_move_risk": "Move may be extended",
    "golden_exhausted": "Move may be extended",
    "suppressed_by_regime": "Market regime is suppressing the setup",
    "rate_stress_confidence_downgrade": "Elevated rates lower confidence",
    "rate_stress_plus_event_or_news_risk": "Rate stress plus event/news risk blocks action",
    "earnings_within_block_window": "Earnings are too close",
    "recent_split_or_split_event": "Recent split/corporate action may distort signals",
    "provider_conflict": "Provider data conflict detected",
    "incomplete_confirmation": "Setup needs more confirmation",
    "tradability_unknown": "Tradability reference data is incomplete",
}

CODE_TRANSLATIONS = {
    "EVENT_RISK_ACTIVE": "Possible event or news-related risk",
    "RATE_STRESS": "Elevated rates lower confidence",
    "NO_VOLUME_CONFIRMATION": "No strong volume confirmation",
    "WEAK_RELATIVE_STRENGTH": "Weak relative strength",
    "TREND_NOT_BULLISH": "Trend is not bullish yet",
    "EXTENSION_RISK": "Move may be extended",
    "EARNINGS_IMMINENT": "Earnings are too close",
    "CORPORATE_ACTION_RISK": "Corporate-action risk",
    "PROVIDER_CONFLICT": "Provider conflict",
    "CRITICAL_DATA_BLOCK": "Critical data issue",
    "TRADABILITY_UNKNOWN": "Tradability reference data is incomplete",
    "TRADABILITY_BLOCKED": "Tradability is blocked",
}

DATA_NOTE_CODES = {"TRADABILITY_UNKNOWN"}
DATA_NOTE_TEXT = {"tradability_unknown", "Tradability reference data is incomplete"}

CONCEPT_PRIORITY = [
    "NO_VOLUME_CONFIRMATION",
    "EXTENSION_RISK",
    "RATE_STRESS",
    "EVENT_RISK_ACTIVE",
    "WEAK_RELATIVE_STRENGTH",
    "TREND_NOT_BULLISH",
    "EARNINGS_IMMINENT",
    "CORPORATE_ACTION_RISK",
    "PROVIDER_CONFLICT",
    "CRITICAL_DATA_BLOCK",
]

TEXT_TO_CONCEPT = {
    "No strong volume confirmation": "NO_VOLUME_CONFIRMATION",
    "Move may be extended": "EXTENSION_RISK",
    "Move looks exhausted": "EXTENSION_RISK",
    "Elevated rates lower confidence": "RATE_STRESS",
    "Rate stress lowers confidence": "RATE_STRESS",
    "Rate stress is active": "RATE_STRESS",
    "Possible event or news-related risk": "EVENT_RISK_ACTIVE",
    "Event/news risk is active": "EVENT_RISK_ACTIVE",
    "Weak relative strength": "WEAK_RELATIVE_STRENGTH",
    "Stock is underperforming peers": "WEAK_RELATIVE_STRENGTH",
    "Trend is not bullish yet": "TREND_NOT_BULLISH",
    "Earnings are too close": "EARNINGS_IMMINENT",
    "Corporate-action risk": "CORPORATE_ACTION_RISK",
    "Provider conflict": "PROVIDER_CONFLICT",
    "Critical data issue": "CRITICAL_DATA_BLOCK",
}

CONCEPT_TEXT = {
    "NO_VOLUME_CONFIRMATION": "No strong volume confirmation",
    "EXTENSION_RISK": "Move may be extended",
    "RATE_STRESS": "Elevated rates lower confidence",
    "EVENT_RISK_ACTIVE": "Possible event or news-related risk",
    "WEAK_RELATIVE_STRENGTH": "Weak relative strength",
    "TREND_NOT_BULLISH": "Trend is not bullish yet",
    "EARNINGS_IMMINENT": "Earnings are too close",
    "CORPORATE_ACTION_RISK": "Corporate-action risk",
    "PROVIDER_CONFLICT": "Provider conflict",
    "CRITICAL_DATA_BLOCK": "Critical data issue",
}


def humanize(items: list[Any] | None) -> list[str]:
    out: list[str] = []
    for item in items or []:
        key = str(item)
        out.append(TRANSLATIONS.get(key, CODE_TRANSLATIONS.get(key, key.replace("_", " ").title())))
    return out


def _raw_items(*groups: Any) -> list[str]:
    out: list[str] = []
    for group in groups:
        if not group:
            continue
        for item in group:
            out.append(str(item))
    return out


def _concepts_from_items(items: list[str]) -> set[str]:
    concepts: set[str] = set()
    for raw in items:
        if raw in DATA_NOTE_CODES or raw in DATA_NOTE_TEXT:
            continue
        text = TRANSLATIONS.get(raw, CODE_TRANSLATIONS.get(raw, raw.replace("_", " ").title()))
        if raw in CONCEPT_TEXT:
            concepts.add(raw)
        elif text in TEXT_TO_CONCEPT:
            concepts.add(TEXT_TO_CONCEPT[text])
    return concepts


def _ordered_reason_text(concepts: set[str]) -> list[str]:
    return [CONCEPT_TEXT[c] for c in CONCEPT_PRIORITY if c in concepts]


def _data_notes(items: list[str]) -> list[str]:
    notes: list[str] = []
    for raw in items:
        if raw in DATA_NOTE_CODES or raw in DATA_NOTE_TEXT:
            text = CODE_TRANSLATIONS.get(raw, TRANSLATIONS.get(raw, raw.replace("_", " ").title()))
            if text not in notes:
                notes.append(text)
    return notes


def _setup_line(signal_state: str, sv: dict[str, Any]) -> str:
    setup = sv.get("setup_state")
    if signal_state == "ACTIONABLE":
        return "High-quality setup detected with favorable conditions."
    if signal_state == "WATCHLIST":
        if setup in {"GOLDEN", "CONFIRMED", "TRIGGERED"}:
            return "Bullish setup detected, but confirmation is not strong enough yet."
        return "Setup forming, but needs confirmation."
    if signal_state == "SUPPRESSED":
        return "Valid setup, but current conditions reduce reliability."
    if signal_state == "BLOCKED":
        if setup in {"GOLDEN", "CONFIRMED", "TRIGGERED"}:
            return "Bullish setup detected, but hard risk checks block action."
        return "Setup is blocked by hard risk or data policy."
    if signal_state == "DATA_BLOCKED":
        return "Critical data is stale or unavailable."
    return "Bullish setup detected, but conditions are not favorable."


def _decision(signal_state: str, actionable: bool) -> str:
    if actionable or signal_state == "ACTIONABLE":
        return "Eligible candidate."
    if signal_state == "WATCHLIST":
        return "Monitor only."
    return "Do not act."


def format_ticker_brief(result: dict[str, Any]) -> str:
    sv = result.get("state_vector", result)
    if not isinstance(sv, dict):
        sv = {}

    symbol = result.get("symbol") or sv.get("symbol", "UNKNOWN")
    signal_state = result.get("signal_state") or sv.get("signal_state", "UNKNOWN")
    actionable = bool(result.get("actionable") or sv.get("actionable"))

    raw_reason_items = _raw_items(
        result.get("signal_reason_codes") or sv.get("signal_reason_codes"),
        result.get("signal_policy_reasons") or sv.get("signal_policy_reasons"),
        result.get("why_not") or sv.get("why_not"),
    )
    why_now = humanize(result.get("why_now") or sv.get("why_now"))

    contexts = sv.get("contexts", {}) if isinstance(sv.get("contexts"), dict) else {}
    macro = contexts.get("macro", {}) if isinstance(contexts.get("macro"), dict) else {}
    treasury = macro.get("treasury", {}) if isinstance(macro.get("treasury"), dict) else {}
    regime = str(sv.get("regime_state", "UNKNOWN"))
    regime_line = f"- {regime.replace('_', '-').title()} overall"
    if treasury.get("regime_bias") == "RATE_STRESS":
        regime_line += ", but elevated rates lower confidence"

    lines = [
        f"{symbol} — {signal_state}",
        "",
        _setup_line(str(signal_state), sv),
        "",
        "Market context:",
        regime_line,
        "",
        "Decision:",
        _decision(str(signal_state), actionable),
        "",
        "Reasons:",
    ]

    reason_text = _ordered_reason_text(_concepts_from_items(raw_reason_items))
    if not reason_text:
        reason_text = ["No major blockers detected."]
    for r in reason_text[:6]:
        lines.append(f"- {r}")

    if why_now:
        seen: set[str] = set()
        positives = [x for x in why_now if not (x in seen or seen.add(x))]
        lines.extend(["", "Positive evidence:"])
        for r in positives[:5]:
            lines.append(f"- {r}")

    notes = _data_notes(raw_reason_items)
    if notes:
        lines.extend(["", "Data note:"])
        for note in notes:
            lines.append(f"- {note}")

    lines.append("")
    lines.append("→ Wait for clearer confirmation or improved conditions" if not actionable else "→ Eligible for review under observe-only policy")
    return "\n".join(lines)
