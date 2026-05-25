"""Deterministic state machine for observe-only market-signal assistant."""

from __future__ import annotations

from typing import Any


def _get(ctx: dict[str, Any], path: list[str], default: Any = None) -> Any:
    cur: Any = ctx
    for key in path:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(key)
    return default if cur is None else cur


def build_state_vector(symbol: str, contexts: dict[str, Any], previous_final_state: str | None = None) -> dict[str, Any]:
    """Build a dimensional state vector from local contexts.

    Conservative observe-only rules:
    - GOLDEN requires bullish trend, abnormal volume, strong RS, and acceptable execution.
    - CONFIRMED requires at least moderate volume confirmation.
    - CHOP regime may later suppress GOLDEN in the resolver.
    """

    price = contexts.get("price", {})
    regime = contexts.get("regime", {})
    execution = contexts.get("execution", {})
    sector = contexts.get("sector", {})
    data_health = contexts.get("health", contexts.get("data_health", {}))
    time_sync = contexts.get("time_sync", {})
    event = contexts.get("event", {})
    macro = contexts.get("macro", {})
    tradability = contexts.get("tradability", {})

    trend_state = price.get("trend_state")
    volume_zscore = float(price.get("volume_zscore") or 0.0)
    rvol = float(price.get("rvol") or 0.0)
    distance_from_ma20_atr = float(price.get("distance_from_ma20_atr") or 0.0)
    rs_state = sector.get("relative_strength_state")
    execution_state = execution.get("execution_state", "UNKNOWN")
    regime_state = regime.get("regime_state", regime.get("active_regime", "UNKNOWN"))
    risk_state = regime.get("risk_state", "NORMAL")
    data_status = data_health.get("status", "UNKNOWN")
    time_status = time_sync.get("status", "UNKNOWN")
    tradability_status = tradability.get("status", "UNKNOWN") if isinstance(tradability, dict) else "UNKNOWN"

    why_now: list[str] = []
    why_not: list[str] = []
    blockers: list[str] = []

    if trend_state == "BULLISH":
        why_now.append("trend_above_20ma")
    else:
        why_not.append("trend_not_bullish")

    if rs_state == "STRONG":
        why_now.append("relative_strength_positive")
    elif rs_state == "WEAK":
        why_not.append("relative_strength_weak")

    if volume_zscore >= 3.0:
        why_now.append("golden_volume_zscore")
        volume_tier = "GOLDEN_VOLUME"
    elif volume_zscore >= 1.5:
        why_now.append("confirmed_volume_zscore")
        volume_tier = "CONFIRMING_VOLUME"
    else:
        why_not.append("no_abnormal_volume")
        volume_tier = "LOW_CONVICTION_VOLUME"

    if distance_from_ma20_atr > 2.5:
        blockers.append("golden_exhausted_gt_2_5atr_from_20ma")
        why_not.append("golden_exhausted")
    elif distance_from_ma20_atr > 1.5:
        # distinguish breakout vs exhaustion
        if volume_zscore >= 3.0:
            # high-volume expansion → likely breakout, not pure risk
            why_not.append("extended_but_expanding")
        else:
            why_not.append("extended_move_risk")

    data_gaps: list[str] = []
    if data_status != "OK":
        blockers.append("data_health_not_ok")
        data_gaps.append(f"data_health_{str(data_status).lower()}")
    if execution_state == "NOT_ASSESSED":
        why_not.append("entry_quote_missing")
        data_gaps.append("missing_bid_ask")
    if trend_state in {None, "NO_DATA", "UNKNOWN"}:
        data_gaps.append("missing_price_trend")
    if volume_zscore is None:
        data_gaps.append("missing_volume_confirmation")
    if rs_state in {None, "UNKNOWN"}:
        data_gaps.append("missing_relative_strength")
    if time_status not in {"OK", "UNKNOWN_OK"}:
        blockers.append("time_sync_not_ok")
    if tradability_status == "UNKNOWN":
        why_not.append("tradability_unknown")
        data_gaps.append("missing_tradability_metadata")
    for blocker in event.get("blockers", []) or []:
        blockers.append(str(blocker))
        why_not.append(str(blocker))
    if event.get("binary_event_window"):
        why_not.append("binary_event_window")
    treasury = macro.get("treasury") if isinstance(macro, dict) else None
    if isinstance(treasury, dict):
        for flag in treasury.get("risk_flags", []) or []:
            why_not.append(str(flag))

    # Observe-only mode: disabled external macro feeds are informational,
    # not a signal-quality penalty.

    # Conservative setup classification.
    # True GOLDEN should be rare: no hard blockers, strong trend/volume/RS,
    # clean execution, and not meaningfully extended from the 20d anchor.
    if blockers:
        setup_state = "WATCH"
    elif (
        trend_state == "BULLISH"
        and volume_zscore >= 3.0
        and rs_state == "STRONG"
        and execution_state == "CLEAN"
        and distance_from_ma20_atr <= 1.5
    ):
        setup_state = "GOLDEN"
    elif (
        trend_state == "BULLISH"
        and volume_zscore >= 1.5
        and execution_state in {"CLEAN", "ACCEPTABLE", "CAUTION"}
    ):
        setup_state = "CONFIRMED"
    elif trend_state == "BULLISH":
        setup_state = "TRIGGERED"
    else:
        setup_state = "WATCH"

    signal_quality = {
        "GOLDEN": 92.0,
        "CONFIRMED": 67.0,
        "TRIGGERED": 55.0,
        "WATCH": 35.0,
    }.get(setup_state, 25.0)

    if regime_state == "CHOP":
        why_not.append("suppressed_by_regime")

    state_vector = {
        "symbol": symbol,
        "previous_final_state": previous_final_state,
        "setup_state": setup_state,
        "regime_state": regime_state,
        "execution_state": execution_state,
        "risk_state": risk_state,
        "alert_state": "CANDIDATE",
        "tradability_status": tradability_status,
        "data_health": data_status,
        "data_fidelity_score": data_health.get("data_fidelity_score", 0.0),
        "time_sync_status": time_status,
        "signal_quality": signal_quality,
        "execution_quality": execution.get("execution_quality", 0.0),
        "confidence": signal_quality,
        "urgency": 50.0 if setup_state == "GOLDEN" else 25.0,
        "truth_decay_factor": 1.0,
        "truth_decay_reasons": [],
        "why_now": sorted(set(why_now)),
        "why_not": sorted(set(why_not)),
        "blockers": sorted(set(blockers)),
        "data_gaps": sorted(set(data_gaps)),
        "contexts": contexts,
        "price_volume_tier": volume_tier,
    }

    return state_vector
