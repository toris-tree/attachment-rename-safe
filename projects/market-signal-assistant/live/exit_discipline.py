"""Deterministic exit / trim / hold discipline for active positions.

Classifies each active position into one of eight monitor states using
pure, deterministic rules — no scoring, no threshold tuning, no
statistical inference.

Rules (evaluation_lock.json):
  - Observe-only: no auto-sell, no auto-buy.
  - Append-only event logging to position_exit_events.jsonl.
  - Deterministic: identical inputs always produce the same state.
  - Notifications disabled (notifications_enabled: false).
  - Do not tune thresholds — rules here are structural, not statistical.

State priority (highest wins):
  1. SELL_ADVISED_RISK_BROKEN      — risk line broken or setup failed
  2. PLAN_EXPIRED_NO_FOLLOW_THROUGH — horizon expired, no move, no trend
  3. EARLY_EXIT_WARNING            — below entry, above invalidation, deteriorating
  4. TAKE_PARTIAL_PROFIT_CONSIDER  — target hit or large gain with fading momentum
  5. MOVE_RISK_TO_BREAKEVEN_CONSIDER — meaningful gain, halfway to target
  6. HOLD_EXTEND_3_TO_5_DAYS       — at horizon, positive, trend supports
  7. REVIEW_MANUALLY_EVENT_RISK    — event/earnings risk near or unknown
  8. HOLD_AS_PLANNED               — default
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MONITOR_STATES: tuple[str, ...] = (
    "SELL_ADVISED_RISK_BROKEN",
    "PLAN_EXPIRED_NO_FOLLOW_THROUGH",
    "EARLY_EXIT_WARNING",
    "TAKE_PARTIAL_PROFIT_CONSIDER",
    "MOVE_RISK_TO_BREAKEVEN_CONSIDER",
    "HOLD_EXTEND_3_TO_5_DAYS",
    "REVIEW_MANUALLY_EVENT_RISK",
    "HOLD_AS_PLANNED",
)

SEVERITY_FOR_STATE: dict[str, str] = {
    "SELL_ADVISED_RISK_BROKEN":        "sell_advised",
    "PLAN_EXPIRED_NO_FOLLOW_THROUGH":  "warning",
    "EARLY_EXIT_WARNING":              "warning",
    "TAKE_PARTIAL_PROFIT_CONSIDER":    "caution",
    "MOVE_RISK_TO_BREAKEVEN_CONSIDER": "info",
    "HOLD_EXTEND_3_TO_5_DAYS":         "info",
    "REVIEW_MANUALLY_EVENT_RISK":      "caution",
    "HOLD_AS_PLANNED":                 "info",
}

# Severity sort order: lowest number = shown first
SEVERITY_ORDER: dict[str, int] = {
    "sell_advised": 0,
    "warning":      1,
    "caution":      2,
    "info":         3,
}

PLAIN_REASON: dict[str, str] = {
    "SELL_ADVISED_RISK_BROKEN": (
        "Risk line broke. The original setup is no longer valid. "
        "Suggested action: exit or reduce risk. Do not add here."
    ),
    "PLAN_EXPIRED_NO_FOLLOW_THROUGH": (
        "Plan expired without follow-through. "
        "The expected move did not happen within the planned window. "
        "Suggested action: review or exit; do not let a short-term trade "
        "become an unmanaged long-term hold."
    ),
    "EARLY_EXIT_WARNING": (
        "Early exit warning. Price is below entry but above the invalidation "
        "line, and quality signals are deteriorating. "
        "Suggested action: watch closely; exit early if the setup fails to recover."
    ),
    "TAKE_PARTIAL_PROFIT_CONSIDER": (
        "Consider trimming partial profit. Position reached the planned target "
        "or expected move, but momentum is starting to fade. "
        "Suggested action: consider trimming 25% or 50%; keep remaining only "
        "if trend holds."
    ),
    "MOVE_RISK_TO_BREAKEVEN_CONSIDER": (
        "Consider moving risk to breakeven. Position is meaningfully profitable "
        "and halfway to target. "
        "Suggested action: update your stop to entry price or better."
    ),
    "HOLD_EXTEND_3_TO_5_DAYS": (
        "Hold another 3–5 trading days. The original time window is reached, "
        "but price and trend still support the position. "
        "Suggested action: continue holding with the risk line updated."
    ),
    "REVIEW_MANUALLY_EVENT_RISK": (
        "Manual review advised: event risk is near or unknown. "
        "Do not add to this position before an earnings or significant event. "
        "Monitor closely."
    ),
    "HOLD_AS_PLANNED": (
        "Hold as planned. No action needed — the position is progressing "
        "within the expected window."
    ),
}

ACTION_SUGGESTION: dict[str, str] = {
    "SELL_ADVISED_RISK_BROKEN":        "Exit or reduce risk. Do not add.",
    "PLAN_EXPIRED_NO_FOLLOW_THROUGH":  "Review or exit. Do not extend without a new signal.",
    "EARLY_EXIT_WARNING":              "Watch closely. Exit early if setup fails to recover.",
    "TAKE_PARTIAL_PROFIT_CONSIDER":    "Consider trimming 25%–50%. Hold remainder only if trend holds.",
    "MOVE_RISK_TO_BREAKEVEN_CONSIDER": "Move stop to entry or better. Protect open profits.",
    "HOLD_EXTEND_3_TO_5_DAYS":         "Hold. Check again in 3–5 trading days.",
    "REVIEW_MANUALLY_EVENT_RISK":      "Do not add before the event. Monitor closely.",
    "HOLD_AS_PLANNED":                 "Hold. No action required today.",
}

# Rule thresholds (structural — these are trade management rules, not signal thresholds)
_PLAN_EXPIRED_PNL_MAX_PCT:   float = 1.0   # pnl ≤ this % = no meaningful follow-through
_LARGE_GAIN_PCT:             float = 6.0   # profit level where extension risk matters
_BREAKEVEN_CANDIDATE_PCT:    float = 3.0   # minimum gain to consider moving stop
_HALFWAY_FRACTION:           float = 0.5   # fraction of entry-to-target needed for breakeven move
_HOLD_EXTEND_MIN_PNL_PCT:    float = 2.0   # must be at least this profitable to extend
_EXTENSION_PENALTY_THRESHOLD: float = 15.0 # extension_penalty value that indicates fading

# Horizon labels that mean "no fixed timeframe" — plan-expiry never fires for these
_OPEN_HORIZON_LABELS: frozenset[str] = frozenset({"open holding", "open", "ongoing", ""})

# Reason override for large-gain-fading on open/legacy holdings (no MSA-defined target)
_OPEN_HOLD_PROFIT_TRIM_REASON: str = (
    "Position is significantly extended above entry cost, "
    "but momentum is starting to fade. "
    "Suggested action: consider trimming 25% or 50%; keep remainder only if trend holds."
)

# Reason override for HOLD_AS_PLANNED on open/legacy holdings (no fixed window)
_OPEN_HOLD_HOLD_REASON: str = (
    "Hold. Open position — within acceptable risk parameters. "
    "No fixed time window or target defined. "
    "Suggested action: continue holding; consider documenting exit criteria "
    "(target price, thesis-invalidation date, or concentration limit)."
)

# Fail-categories that signal the trade thesis is broken
_FAILED_CATEGORIES: frozenset[str] = frozenset({
    "FAILED_BREAKOUT_AVOID",
    "LOW_QUALITY_AVOID_CONFIRMED",
})

# Categories indicating deterioration (used for early exit check)
_DETERIORATION_CATEGORIES: frozenset[str] = frozenset({
    "ROLLOVER_RISK",
    "FAILED_BREAKOUT_AVOID",
    "LOW_QUALITY_AVOID_CONFIRMED",
})

# Event flags that mean event risk is active
_EVENT_RISK_CLEAR_FLAGS: frozenset[str] = frozenset({
    "clear",
    "not_checked",
    "no_data_available",
})

EXIT_EVENT_LOG = ROOT / "runtime" / "local" / "msa-positions" / "position_exit_events.jsonl"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_float(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    try:
        f = float(v)
        return f if f == f else default  # exclude NaN
    except (ValueError, TypeError):
        return default


def _parse_horizon_days(text: str) -> tuple[int, int]:
    """Parse '1-3d', '3-5d', '5d' etc into (min_days, max_days)."""
    raw = (
        str(text or "").strip().lower()
        .replace("trading days", "d").replace("trading day", "d")
        .replace("days", "d").replace("day", "d")
        .replace(" ", "")
    )
    if "-" in raw:
        left, right = raw.split("-", 1)
        try:
            return max(1, int(left.rstrip("d"))), max(1, int(right.rstrip("d")))
        except Exception:
            return 1, 3
    try:
        v = max(1, int(raw.rstrip("d")))
        return v, v
    except Exception:
        return 1, 3


def _days_held(entry_date: str) -> int:
    """Calendar days since entry_date (inclusive of today)."""
    try:
        d = datetime.fromisoformat(str(entry_date)).date()
    except Exception:
        return 0
    return max(0, (date.today() - d).days)


def _compute_pnl_pct(entry: float | None, current: float | None) -> float | None:
    if entry and entry > 0 and current and current > 0:
        return ((current / entry) - 1.0) * 100.0
    return None


def _halfway_to_target(
    entry: float | None,
    current: float | None,
    target: float | None,
) -> bool:
    """True if current price is at least halfway from entry to target."""
    if entry and entry > 0 and target and target > entry and current:
        total = target - entry
        achieved = current - entry
        return achieved >= total * _HALFWAY_FRACTION
    return False


def _is_deteriorating(candidate_row: dict[str, Any]) -> bool:
    """True if trend, category, volume, or regime signals are weakening."""
    category = str(candidate_row.get("final_candidate_category") or "")
    price = candidate_row.get("price") or {}
    trend = str(price.get("trend_state") or "UNKNOWN")
    volume_z = _safe_float(price.get("volume_zscore"))
    regime = str(candidate_row.get("regime_state") or "UNKNOWN")

    if category in _DETERIORATION_CATEGORIES:
        return True
    if trend == "BELOW_20MA":
        return True
    if volume_z is not None and volume_z < -1.0:
        return True
    if regime in {"RISK_OFF", "PANIC"}:
        return True
    return False


def _event_risk_active(event_risk: dict[str, Any]) -> bool:
    return str(event_risk.get("flag") or "clear") not in _EVENT_RISK_CLEAR_FLAGS


def _trim_examples(shares: Any) -> dict[str, int] | None:
    """Compute whole-share trim amounts (round down)."""
    try:
        s = int(float(shares))
        if s <= 0:
            return None
        return {
            "trim_25_pct": max(0, int(s * 0.25)),
            "trim_50_pct": max(0, int(s * 0.50)),
            "sell_all": s,
        }
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def classify_position_state(
    position: dict[str, Any],
    candidate_row: dict[str, Any],
    event_risk: dict[str, Any],
) -> dict[str, Any]:
    """Classify an active position into a deterministic monitor state.

    Args:
        position: dict with keys: ticker, entry_price, entry_date,
                  planned_horizon. Optionally: shares, avg_cost.
        candidate_row: dict output of evaluate_live_candidate() for this ticker.
        event_risk: dict with keys: flag, summary, imminent.

    Returns:
        dict with monitor_state, severity, exit_reason_code,
        exit_reason_plain, action_suggestion, and supporting diagnostics.
    """
    ticker = str(position.get("ticker") or "").upper()
    entry = _safe_float(position.get("entry_price"))
    entry_date = str(position.get("entry_date") or "")
    planned_horizon = str(position.get("planned_horizon") or "1-3d")
    shares = position.get("shares")

    price_info = candidate_row.get("price") or {}
    current = _safe_float(price_info.get("latest_close"))
    invalidation = _safe_float(candidate_row.get("invalidation_price"))
    target = _safe_float(candidate_row.get("target_price"))
    category = str(candidate_row.get("final_candidate_category") or "")
    extension_penalty = _safe_float(candidate_row.get("extension_penalty"), 0.0) or 0.0
    stop_dist_pct = _safe_float(candidate_row.get("stop_distance_pct"), 0.0) or 0.0
    trend_state = str(price_info.get("trend_state") or "UNKNOWN")
    volume_state = str(price_info.get("volume_state") or "NORMAL_VOLUME")
    regime = str(candidate_row.get("regime_state") or "UNKNOWN")
    reward_risk = _safe_float(candidate_row.get("reward_risk_ratio"))

    days_min, days_max = _parse_horizon_days(planned_horizon)
    held = _days_held(entry_date)
    pnl_pct = _compute_pnl_pct(entry, current)
    deteriorating = _is_deteriorating(candidate_row)
    event_active = _event_risk_active(event_risk)
    # True when the holding has no fixed time window (legacy / open-ended positions)
    _open_plan = planned_horizon.strip().lower() in _OPEN_HORIZON_LABELS

    def _result(state: str, reason_override: str | None = None) -> dict[str, Any]:
        trim = _trim_examples(shares)
        pnl_dollars: float | None = None
        avg_cost = _safe_float(position.get("avg_cost"))
        cost_basis = avg_cost if avg_cost else entry
        if shares is not None and current is not None and cost_basis:
            try:
                pnl_dollars = round(float(shares) * (current - cost_basis), 2)
            except Exception:
                pnl_dollars = None
        return {
            "monitor_state": state,
            "severity": SEVERITY_FOR_STATE.get(state, "info"),
            "exit_reason_code": state.lower(),
            "exit_reason_plain": reason_override if reason_override is not None else PLAIN_REASON.get(state, ""),
            "action_suggestion": ACTION_SUGGESTION.get(state, ""),
            "ticker": ticker,
            "entry_price": entry,
            "current_price": current,
            "invalidation_price": invalidation,
            "target_price": target,
            "reward_risk_ratio": reward_risk,
            "holding_days": held,
            "planned_horizon": planned_horizon,
            "unrealized_pnl_pct": round(pnl_pct, 3) if pnl_pct is not None else None,
            "unrealized_pnl_dollars": pnl_dollars,
            "trend_state": trend_state,
            "volume_state": volume_state,
            "regime_state": regime,
            "event_risk_flag": str(event_risk.get("flag") or "clear"),
            "trim_examples": trim,
            # Raw diagnostics (shown in --debug, hidden in --brief)
            "internal_category": category,
            "extension_penalty": extension_penalty,
            "stop_distance_pct": stop_dist_pct,
            "is_deteriorating": deteriorating,
            "days_min": days_min,
            "days_max": days_max,
        }

    # --- Rule 1: SELL_ADVISED_RISK_BROKEN ---
    risk_broken = (
        (invalidation is not None and current is not None and current <= invalidation)
        or category in _FAILED_CATEGORIES
    )
    if risk_broken:
        return _result("SELL_ADVISED_RISK_BROKEN")

    # --- Rule 2: PLAN_EXPIRED_NO_FOLLOW_THROUGH ---
    # Open/legacy holdings have no fixed window; plan-expiry is not meaningful for them.
    if (
        not _open_plan
        and held > days_max
        and (pnl_pct is None or pnl_pct <= _PLAN_EXPIRED_PNL_MAX_PCT)
        and trend_state != "BULLISH"
    ):
        return _result("PLAN_EXPIRED_NO_FOLLOW_THROUGH")

    # --- Rule 3: EARLY_EXIT_WARNING ---
    above_invalidation = (
        invalidation is None
        or current is None
        or current > invalidation
    )
    below_entry = pnl_pct is not None and pnl_pct < 0
    if below_entry and above_invalidation and deteriorating:
        return _result("EARLY_EXIT_WARNING")

    # --- Rule 4: TAKE_PARTIAL_PROFIT_CONSIDER ---
    target_hit = (
        target is not None
        and current is not None
        and current >= target
    )
    # For time-bounded plans: gain-from-cost is reasonable extension proxy.
    # For open/legacy holdings: gain-from-cost only reflects how long ago you bought —
    # it is NOT evidence of overextension. Use technical signals only.
    large_gain_fading = (
        pnl_pct is not None
        and pnl_pct >= max(stop_dist_pct, _LARGE_GAIN_PCT)
        and (extension_penalty >= _EXTENSION_PENALTY_THRESHOLD or deteriorating)
    )
    technical_overextension = (
        deteriorating
        and extension_penalty >= _EXTENSION_PENALTY_THRESHOLD
    )

    if target_hit:
        return _result("TAKE_PARTIAL_PROFIT_CONSIDER")
    if _open_plan:
        # Require BOTH deterioration AND technical overextension — not cost-basis gain.
        if technical_overextension:
            return _result("TAKE_PARTIAL_PROFIT_CONSIDER", reason_override=_OPEN_HOLD_PROFIT_TRIM_REASON)
    elif large_gain_fading:
        return _result("TAKE_PARTIAL_PROFIT_CONSIDER")

    # --- Rule 5: MOVE_RISK_TO_BREAKEVEN_CONSIDER ---
    meaningful_gain = (
        pnl_pct is not None
        and pnl_pct >= max(stop_dist_pct, _BREAKEVEN_CANDIDATE_PCT)
    )
    halfway = _halfway_to_target(entry, current, target)
    invalidation_below_entry = (
        invalidation is None
        or entry is None
        or invalidation < entry
    )
    if meaningful_gain and halfway and invalidation_below_entry:
        return _result("MOVE_RISK_TO_BREAKEVEN_CONSIDER")

    # --- Rule 6: HOLD_EXTEND_3_TO_5_DAYS ---
    # Open/legacy holdings have no fixed window to "extend" — skip this rule for them.
    if (
        not _open_plan
        and held >= days_max
        and pnl_pct is not None
        and pnl_pct > _HOLD_EXTEND_MIN_PNL_PCT
        and trend_state == "BULLISH"
        and not deteriorating
        and not event_active
    ):
        return _result("HOLD_EXTEND_3_TO_5_DAYS")

    # --- Rule 7: REVIEW_MANUALLY_EVENT_RISK ---
    if event_active:
        return _result("REVIEW_MANUALLY_EVENT_RISK")

    # --- Default: HOLD_AS_PLANNED ---
    # Open holdings have no fixed plan to "hold as planned" — use honest language.
    if _open_plan:
        return _result("HOLD_AS_PLANNED", reason_override=_OPEN_HOLD_HOLD_REASON)
    return _result("HOLD_AS_PLANNED")


# ---------------------------------------------------------------------------
# Event logging
# ---------------------------------------------------------------------------

def _event_id(ticker: str, ts: str) -> str:
    raw = f"{ticker}:{ts}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def build_exit_event(
    position: dict[str, Any],
    classification: dict[str, Any],
    logged_from: str = "position-monitor",
) -> dict[str, Any]:
    """Build a structured exit event row for append to the event log."""
    ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    ticker = str(position.get("ticker") or classification.get("ticker") or "").upper()
    return {
        "event_id": _event_id(ticker, ts),
        "timestamp": ts,
        "ticker": ticker,
        "position_id": position.get("position_id"),
        "shares": position.get("shares"),
        "avg_cost": position.get("avg_cost"),
        "current_price": classification.get("current_price"),
        "entry_price": classification.get("entry_price"),
        "entry_date": str(position.get("entry_date") or ""),
        "holding_days": classification.get("holding_days"),
        "planned_horizon": classification.get("planned_horizon"),
        "unrealized_pnl_pct": classification.get("unrealized_pnl_pct"),
        "unrealized_pnl_dollars": classification.get("unrealized_pnl_dollars"),
        "monitor_state": classification.get("monitor_state"),
        "exit_reason_code": classification.get("exit_reason_code"),
        "exit_reason_plain": classification.get("exit_reason_plain"),
        "severity": classification.get("severity"),
        "invalidation_price": classification.get("invalidation_price"),
        "target_price": classification.get("target_price"),
        "reward_risk_ratio": classification.get("reward_risk_ratio"),
        "trend_state": classification.get("trend_state"),
        "volume_state": classification.get("volume_state"),
        "regime_state": classification.get("regime_state"),
        "event_risk_flag": classification.get("event_risk_flag"),
        "action_suggestion": classification.get("action_suggestion"),
        "logged_from": logged_from,
        "notifications_enabled": False,
    }


def log_exit_event(event: dict[str, Any]) -> None:
    """Append a single exit event to position_exit_events.jsonl.

    Creates the file and its parent directory if they do not exist.
    Append-only: never modifies or deletes existing rows.
    """
    try:
        EXIT_EVENT_LOG.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(event, sort_keys=True, ensure_ascii=False)
        with EXIT_EVENT_LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass  # logging must never crash the caller


# ---------------------------------------------------------------------------
# Formatting helpers (used by CLI and morning brief)
# ---------------------------------------------------------------------------

def format_position_lines(
    classification: dict[str, Any],
    debug: bool = False,
) -> list[str]:
    """Return formatted lines for a single position's exit state.

    Args:
        classification: result of classify_position_state().
        debug: if True, include raw reason codes and internal fields.
    """
    ticker = str(classification.get("ticker") or "")
    state = str(classification.get("monitor_state") or "HOLD_AS_PLANNED")
    severity = str(classification.get("severity") or "info")
    plain = str(classification.get("exit_reason_plain") or "")
    action = str(classification.get("action_suggestion") or "")
    entry = classification.get("entry_price")
    current = classification.get("current_price")
    pnl_pct = classification.get("unrealized_pnl_pct")
    held = classification.get("holding_days")
    horizon = classification.get("planned_horizon")
    invalidation = classification.get("invalidation_price")
    target = classification.get("target_price")
    pnl_dollars = classification.get("unrealized_pnl_dollars")
    trim = classification.get("trim_examples")

    # Header line
    pnl_str = f"{pnl_pct:+.1f}%" if pnl_pct is not None else "n/a"
    entry_str = f"${entry:.2f}" if entry else "n/a"
    current_str = f"${current:.2f}" if current else "n/a"
    lines = [f"{ticker} — {_severity_label(severity, state)}"]
    lines.append(f"  Entry {entry_str} → Current {current_str} ({pnl_str})")
    if pnl_dollars is not None:
        lines.append(f"  P/L: ${pnl_dollars:+,.2f}")
    lines.append(f"  Held {held} day(s) | Plan: {horizon}")

    if not debug:
        # Plain-English only
        lines.append(f"  {plain}")
        lines.append(f"  → {action}")
    else:
        # Full detail including reason codes
        lines.append(f"  monitor_state: {state}")
        lines.append(f"  severity: {severity}")
        lines.append(f"  exit_reason_code: {classification.get('exit_reason_code')}")
        lines.append(f"  internal_category: {classification.get('internal_category') or 'n/a'}")
        lines.append(f"  trend: {classification.get('trend_state') or 'n/a'}")
        lines.append(f"  regime: {classification.get('regime_state') or 'n/a'}")
        lines.append(f"  event_risk: {classification.get('event_risk_flag') or 'n/a'}")
        if invalidation:
            lines.append(f"  invalidation: ${invalidation:.2f}")
        if target:
            lines.append(f"  target: ${target:.2f}")
        lines.append(f"  extension_penalty: {classification.get('extension_penalty')}")
        lines.append(f"  is_deteriorating: {classification.get('is_deteriorating')}")
        lines.append(f"  {plain}")
        lines.append(f"  → {action}")

    # Trim suggestions (always shown when relevant)
    if trim and state in {
        "TAKE_PARTIAL_PROFIT_CONSIDER",
        "SELL_ADVISED_RISK_BROKEN",
    }:
        t25 = trim.get("trim_25_pct", 0)
        t50 = trim.get("trim_50_pct", 0)
        t100 = trim.get("sell_all", 0)
        # Skip tiers that round to zero shares (small positions like 1-3 shares)
        parts = []
        if t25 > 0:
            parts.append(f"25% = {t25} share{'s' if t25 != 1 else ''}")
        if t50 > 0:
            parts.append(f"50% = {t50} share{'s' if t50 != 1 else ''}")
        if t100 > 0:
            parts.append(f"all = {t100} share{'s' if t100 != 1 else ''}")
        if parts:
            lines.append(f"  Trim: {' | '.join(parts)}")

    return lines


def _severity_label(severity: str, state: str) -> str:
    labels = {
        "sell_advised": "SELL ADVISED",
        "warning":      "WARNING",
        "caution":      "CAUTION",
        "info":         "INFO",
    }
    label = labels.get(severity, severity.upper())
    # Humanise the state into a short readable phrase
    phrases = {
        "SELL_ADVISED_RISK_BROKEN":        "Sell advised: risk line broke",
        "PLAN_EXPIRED_NO_FOLLOW_THROUGH":  "Plan expired without follow-through",
        "EARLY_EXIT_WARNING":              "Early exit warning",
        "TAKE_PARTIAL_PROFIT_CONSIDER":    "Consider trimming partial profit",
        "MOVE_RISK_TO_BREAKEVEN_CONSIDER": "Consider moving stop to breakeven",
        "HOLD_EXTEND_3_TO_5_DAYS":         "Hold another 3–5 trading days",
        "REVIEW_MANUALLY_EVENT_RISK":      "Manual review: event risk",
        "HOLD_AS_PLANNED":                 "Hold as planned",
    }
    phrase = phrases.get(state, state)
    return f"[{label}] {phrase}"
