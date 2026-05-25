from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "config" / "watchlist.json"
HOLDINGS = ROOT / "holdings" / "holdings.json"

from live.candidate_quality import evaluate_live_candidate
from live.alert_candidates import build_position_monitor, load_active_positions
from live.portfolio_constraints import (
    load_constraints as _pc_load_constraints,
    load_sector_map as _pc_load_sector_map,
    compute_portfolio_exposure as _pc_compute_exposure,
    check_holdings_constraints as _pc_check_holdings,
    format_constraint_summary as _pc_format_summary,
)
from live.holdings_analysis import _display_status_label as _holdings_display_status_label, _plain_label as _holdings_plain_label

ACTIONABLE_GROUP = {"GOOD_ENTRY_CANDIDATE"}
WATCH_WAIT_GROUP = {
    "GOOD_STOCK_WATCH_PULLBACK",
    "BREAKOUT_CONFIRMATION_PENDING",
    "CATALYST_HOLD",
    "QUALITY_UNKNOWN_MOMENTUM_OK",
    "SPECULATIVE_STARTER",
    "SPECULATIVE_MOMENTUM_HIGH_RISK",
    "GREAT_STOCK_BAD_ENTRY",
    "HOSTILE_REGIME_REVIEW",
}
AVOID_GROUP = {
    "MOMENTUM_EXTENDED_DO_NOT_CHASE",
    "ROLLOVER_RISK",
    "FAILED_BREAKOUT_AVOID",
    "LOW_QUALITY_AVOID",
    "LOW_QUALITY_AVOID_CONFIRMED",
    "BAD_LIQUIDITY_AVOID",
}
HIDE_GROUP = {"INCOMPLETE_DATA_REVIEW", "REVIEW_NOT_AVOID"}
WATCH_CATEGORY_PRIORITY = {
    "GOOD_STOCK_WATCH_PULLBACK": 1,
    "BREAKOUT_CONFIRMATION_PENDING": 2,
    "CATALYST_HOLD": 3,
    "QUALITY_UNKNOWN_MOMENTUM_OK": 4,
    "SPECULATIVE_STARTER": 5,
    "SPECULATIVE_MOMENTUM_HIGH_RISK": 6,
    "GREAT_STOCK_BAD_ENTRY": 7,
    "HOSTILE_REGIME_REVIEW": 8,
}
HIGH_PROFILE_MEGA_CAPS = {
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "NFLX", "AVGO", "AMD"
}
SEVERE_RISK_CODES = {
    "CONFIRMED_FAILED_BREAKOUT",
    "CONFIRMED_FAILED_SETUP",
    "CONFIRMED_BAD_LIQUIDITY",
    "TRUE_LOW_QUALITY",
}


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def watchlist_symbols() -> list[str]:
    data = _load_json(WATCHLIST, {"tickers": []})
    return [str(t).upper() for t in data.get("tickers", []) if str(t).strip()]


def holding_symbols() -> list[str]:
    data = _load_json(HOLDINGS, {"holdings": []})
    return [
        str(h.get("symbol", "")).upper()
        for h in data.get("holdings", [])
        if isinstance(h, dict) and h.get("active", True) and h.get("symbol")
    ]


def scan_rows(symbols: list[str] | None = None) -> list[dict[str, Any]]:
    ordered = symbols or sorted(set(watchlist_symbols()) | set(holding_symbols()))
    return [evaluate_live_candidate(symbol) for symbol in ordered]


def _fmt_num(value: Any, digits: int = 2) -> str | None:
    try:
        return f"{float(value):.{digits}f}"
    except Exception:
        return None


def _entry_zone(row: dict[str, Any]) -> str | None:
    entry = _fmt_num(row.get("suggested_entry_price"))
    return f"near {entry}" if entry else None


def _target_rr(row: dict[str, Any]) -> str | None:
    target = _fmt_num(row.get("target_price"))
    rr = _fmt_num(row.get("reward_risk_ratio"), 2)
    if target and rr:
        return f"target {target} / reward-risk {rr}:1"
    if target:
        return f"target {target}"
    if rr:
        return f"reward-risk {rr}:1"
    return None


def _reason_summary(row: dict[str, Any]) -> str:
    reasons = [str(x) for x in (row.get("reasons") or []) if str(x).strip()]
    return "; ".join(reasons[:4]) if reasons else "needs manual review"


def _key_risk(row: dict[str, Any]) -> str:
    cat = str(row.get("final_candidate_category") or "")
    category_risks = {
        "MOMENTUM_EXTENDED_DO_NOT_CHASE": "extended chase risk",
        "ROLLOVER_RISK": "rollover risk",
        "FAILED_BREAKOUT_AVOID": "failed breakout risk",
        "LOW_QUALITY_AVOID": "low quality setup",
        "LOW_QUALITY_AVOID_CONFIRMED": "confirmed low quality setup",
        "BAD_LIQUIDITY_AVOID": "bad liquidity",
        "HOSTILE_REGIME_REVIEW": "hostile regime pressure",
    }
    if cat in category_risks:
        return category_risks[cat]
    if row.get("primary_avoid_reason"):
        return str(row["primary_avoid_reason"]).replace("_", " ").lower()
    cautions = [str(x) for x in (row.get("cautions") or []) if str(x).strip()]
    if cautions:
        return cautions[0]
    if row.get("review_instead_of_avoid_reason"):
        return str(row["review_instead_of_avoid_reason"]).replace("_", " ").lower()
    codes = [str(x) for x in (row.get("classification_reason_codes") or []) if str(x).strip()]
    if codes:
        return codes[0].replace("_", " ").lower()
    return "observe-only review needed"


def _what_changes(row: dict[str, Any]) -> str:
    cat = row.get("final_candidate_category")
    mapping = {
        "GOOD_ENTRY_CANDIDATE": "stays actionable only while the entry zone holds and the trend remains intact",
        "GOOD_STOCK_WATCH_PULLBACK": "becomes actionable if it pulls back in control and holds support without trend damage",
        "BREAKOUT_CONFIRMATION_PENDING": "becomes actionable on close/volume confirmation above pivot",
        "CATALYST_HOLD": "upgrade only after price confirms and the catalyst thesis starts translating into better trend behavior",
        "QUALITY_UNKNOWN_MOMENTUM_OK": "becomes actionable only after quality/fundamental data fills in and momentum still holds",
        "SPECULATIVE_STARTER": "upgrade only after price confirms and the catalyst thesis survives the next few checks",
        "SPECULATIVE_MOMENTUM_HIGH_RISK": "stays watch-only unless volatility compresses and the setup becomes less speculative",
        "GREAT_STOCK_BAD_ENTRY": "becomes actionable after a reset into a lower-risk entry zone",
        "HOSTILE_REGIME_REVIEW": "becomes actionable only if the market regime improves or the setup becomes exceptional",
        "MOMENTUM_EXTENDED_DO_NOT_CHASE": "revisit after a reset, pullback, or new base",
        "ROLLOVER_RISK": "revisit only after trend quality repairs and rollover pressure clears",
        "FAILED_BREAKOUT_AVOID": "revisit only after a fresh base and new breakout structure form",
        "LOW_QUALITY_AVOID": "revisit only after structure materially improves",
        "LOW_QUALITY_AVOID_CONFIRMED": "revisit only after structure materially improves",
        "BAD_LIQUIDITY_AVOID": "revisit only if liquidity/tradability improves materially",
        "INCOMPLETE_DATA_REVIEW": "show only if better candidates are missing or the data gap closes",
        "REVIEW_NOT_AVOID": "upgrade only if clearer positive evidence appears",
    }
    return mapping.get(str(cat), "needs fresh evidence before the decision improves")


def _advice_group(row: dict[str, Any]) -> str:
    cat = str(row.get("final_candidate_category") or "")
    if cat in ACTIONABLE_GROUP:
        return "ACTIONABLE WATCH"
    if cat in WATCH_WAIT_GROUP:
        return "WATCH / WAIT"
    if cat in AVOID_GROUP:
        return "DO NOT CHASE / AVOID FOR NOW"
    return "HIDE BY DEFAULT UNLESS NO BETTER CANDIDATES"


def _brief_item(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "ticker": row.get("ticker"),
        "advice_group": _advice_group(row),
        "priority_tag": _priority_tag(row),
        "final_score": row.get("final_score"),
        "suggested_action": row.get("suggested_watch_action"),
        "entry_zone": _entry_zone(row),
        "invalidation_price": row.get("invalidation_price"),
        "target_reward_risk": _target_rr(row),
        "reason_summary": _reason_summary(row),
        "key_risk": _key_risk(row),
        "what_changes_the_decision": _what_changes(row),
    }


def _warning_text(row: dict[str, Any]) -> str:
    ticker = str(row.get("ticker") or "").upper() or "UNKNOWN"
    return f"{ticker} — {_key_risk(row)}"


def _n(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _distance_to_entry(row: dict[str, Any]) -> float:
    latest = _n((row.get("price") or {}).get("latest_close"), -1.0)
    entry = _n(row.get("suggested_entry_price"), -1.0)
    if latest <= 0 or entry <= 0:
        return 9999.0
    return abs(latest - entry) / entry


def _is_watchlist_or_owned(row: dict[str, Any], watchlist: set[str], holdings: set[str]) -> bool:
    ticker = str(row.get("ticker") or "").upper()
    return ticker in watchlist or ticker in holdings


def _has_severe_risk(row: dict[str, Any]) -> bool:
    codes = {str(x) for x in (row.get("classification_reason_codes") or [])}
    primary = str(row.get("primary_avoid_reason") or "")
    if codes & SEVERE_RISK_CODES:
        return True
    return primary in {"FAILED_SETUP", "STRUCTURAL_WEAKNESS", "BAD_LIQUIDITY"}


def _priority_tag(row: dict[str, Any]) -> str:
    cat = str(row.get("final_candidate_category") or "")
    score = _n(row.get("final_score"))
    if cat in AVOID_GROUP:
        return "AVOID WARNING"
    if cat == "GOOD_ENTRY_CANDIDATE":
        return "HIGH PRIORITY WATCH" if score >= 85 else "NORMAL WATCH"
    if cat in {"GOOD_STOCK_WATCH_PULLBACK", "BREAKOUT_CONFIRMATION_PENDING"} and score >= 75:
        return "HIGH PRIORITY WATCH"
    if cat in {"HOSTILE_REGIME_REVIEW", "SPECULATIVE_MOMENTUM_HIGH_RISK", "SPECULATIVE_STARTER", "GREAT_STOCK_BAD_ENTRY"} and score < 75:
        return "LOW PRIORITY WATCH"
    return "NORMAL WATCH"


def _actionable_sort_key(row: dict[str, Any]) -> tuple[float, float, float, str]:
    return (
        -_n(row.get("final_score")),
        -_n(row.get("reward_risk_ratio")),
        _distance_to_entry(row),
        str(row.get("ticker") or ""),
    )


def _watch_wait_sort_key(row: dict[str, Any], watchlist: set[str], holdings: set[str]) -> tuple[int, int, float, float, str]:
    return (
        0 if _is_watchlist_or_owned(row, watchlist, holdings) else 1,
        WATCH_CATEGORY_PRIORITY.get(str(row.get("final_candidate_category") or ""), 99),
        -_n(row.get("final_score")),
        -_n(row.get("reward_risk_ratio")),
        str(row.get("ticker") or ""),
    )


def _avoid_sort_key(row: dict[str, Any], watchlist: set[str], holdings: set[str]) -> tuple[int, int, float, str]:
    ticker = str(row.get("ticker") or "").upper()
    return (
        0 if ticker in holdings else (1 if ticker in watchlist else 2),
        0 if _has_severe_risk(row) else (1 if ticker in HIGH_PROFILE_MEGA_CAPS else 2),
        -_n(row.get("final_score")),
        ticker,
    )


def build_morning_brief(rows: list[dict[str, Any]]) -> dict[str, Any]:
    watchlist = set(watchlist_symbols())
    holdings = set(holding_symbols())
    active_positions = load_active_positions()
    tracked_position_tickers = set(active_positions.keys()) | holdings
    actionable = [
        r for r in rows
        if r.get("final_candidate_category") in ACTIONABLE_GROUP
        and not r.get("speculative_momentum_flag")
        and str(r.get("ticker") or "").upper() not in tracked_position_tickers
    ]
    watch_wait = [
        r for r in rows
        if r.get("final_candidate_category") in WATCH_WAIT_GROUP
        and str(r.get("ticker") or "").upper() not in tracked_position_tickers
    ]
    avoid = [
        r for r in rows
        if r.get("final_candidate_category") in AVOID_GROUP
        and (
            _is_watchlist_or_owned(r, watchlist, holdings)
            or str(r.get("ticker") or "").upper() in HIGH_PROFILE_MEGA_CAPS
            or _n(r.get("final_score")) >= 65
            or _has_severe_risk(r)
        )
    ]
    hidden = [r for r in rows if r.get("final_candidate_category") in HIDE_GROUP]

    actionable.sort(key=_actionable_sort_key)
    watch_wait.sort(key=lambda r: _watch_wait_sort_key(r, watchlist, holdings))
    avoid.sort(key=lambda r: _avoid_sort_key(r, watchlist, holdings))
    hidden.sort(key=lambda r: (-_n(r.get("final_score")), str(r.get("ticker") or "")))

    actionable = actionable[:3]
    watch_wait = watch_wait[:5]
    avoid = avoid[:5]

    best_current_opportunity = actionable[0].get("ticker") if actionable else None
    main_market_warning = None
    if avoid:
        main_market_warning = _warning_text(avoid[0])
    elif any(r.get("final_candidate_category") == "HOSTILE_REGIME_REVIEW" for r in watch_wait):
        top_hostile = next(r for r in watch_wait if r.get("final_candidate_category") == "HOSTILE_REGIME_REVIEW")
        main_market_warning = _warning_text(top_hostile)

    active_positions = build_position_monitor().get("positions", [])

    # Portfolio constraint check — errors are non-fatal
    portfolio_exposure: dict[str, Any] = {}
    portfolio_constraint_violations: list[dict[str, Any]] = []
    _pc_constraints: dict[str, Any] = {}
    try:
        _pc_constraints = _pc_load_constraints()
        _pc_sector_map = _pc_load_sector_map()
        portfolio_exposure = _pc_compute_exposure(
            active_positions, sector_map_override=_pc_sector_map
        )
        portfolio_constraint_violations = _pc_check_holdings(portfolio_exposure, _pc_constraints)
    except Exception:
        pass

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "active_positions": active_positions,
        "portfolio_exposure": portfolio_exposure,
        "portfolio_constraint_violations": portfolio_constraint_violations,
        "portfolio_constraints_config": _pc_constraints,
        "morning_summary": {
            "actionable_count": len(actionable),
            "watch_wait_count": len(watch_wait),
            "avoid_warning_count": len(avoid),
            "best_current_opportunity": best_current_opportunity,
            "main_market_warning": main_market_warning,
        },
        "stable_v1_behavior_summary": [
            "Keeps all internal candidate categories intact and maps them into advice groups only at presentation time.",
            "ACTIONABLE WATCH shows GOOD_ENTRY_CANDIDATE only, capped at 3 names.",
            "WATCH / WAIT prefers owned/watchlist names, then category priority, then score and reward/risk, capped at 5.",
            "DO NOT CHASE / AVOID FOR NOW shows only owned/watchlist names, high-profile mega-caps, high-score warns, or severe-risk setups, capped at 5.",
            "INCOMPLETE_DATA_REVIEW and generic review labels stay hidden by default unless the list is otherwise thin.",
            "This is advice-layer logic only; classifier thresholds remain unchanged.",
        ],
        "actionable_watch": [_brief_item(r) for r in actionable],
        "watch_wait": [_brief_item(r) for r in watch_wait],
        "do_not_chase": [_brief_item(r) for r in avoid],
        "hidden_default_count": len(hidden),
        "all_actionable_watch_names": [r.get("ticker") for r in actionable],
        "top_watch_wait_names": [r.get("ticker") for r in watch_wait],
        "do_not_chase_warnings": [_warning_text(r) for r in avoid],
    }


def format_brief_text(brief: dict[str, Any]) -> str:
    lines = ["MSA Morning Brief v1", ""]
    summary = brief.get("morning_summary") or {}
    lines.append("BEHAVIOR SUMMARY:")
    lines.append(f"- actionable names: {summary.get('actionable_count', 0)}")
    lines.append(f"- watch/wait names: {summary.get('watch_wait_count', 0)}")
    lines.append(f"- avoid warnings: {summary.get('avoid_warning_count', 0)}")
    lines.append(f"- best current opportunity: {summary.get('best_current_opportunity') or 'none'}")
    lines.append(f"- main market warning: {summary.get('main_market_warning') or 'none'}")
    lines.append("")
    lines.append("Behavior rules in force:")
    for item in brief.get("stable_v1_behavior_summary", []):
        lines.append(f"- {item}")

    # Portfolio constraints section
    portfolio_exposure = brief.get("portfolio_exposure") or {}
    portfolio_violations = brief.get("portfolio_constraint_violations") or []
    pc_config = brief.get("portfolio_constraints_config") or {}
    if portfolio_exposure or portfolio_violations:
        lines.extend(["", "PORTFOLIO CONSTRAINTS:"])
        constraint_lines = _pc_format_summary(portfolio_exposure, portfolio_violations, pc_config)
        for cl in constraint_lines:
            lines.append(cl)

    lines.extend(["", "ACTIVE POSITIONS:"])
    active_positions = brief.get("active_positions") or []
    if not active_positions:
        lines.append("- No tracked active positions.")
    else:
        from live.exit_discipline import format_position_lines, SEVERITY_ORDER
        # Sort by exit severity first so sell-advised positions appear at top
        sorted_positions = sorted(
            active_positions,
            key=lambda r: SEVERITY_ORDER.get(r.get("monitor_severity") or "info", 99),
        )
        for row in sorted_positions:
            ec = row.get("exit_classification") or {}
            if ec.get("monitor_state"):
                pos_lines = format_position_lines(ec, debug=False)
                for pl in pos_lines:
                    lines.append(pl)
            else:
                # Fallback for rows without exit classification (e.g. data-blocked)
                lines.append(f"- {row['ticker']}: {_holdings_display_status_label(row.get('status_label'))}")
                lines.append(f"  suggested action: {_holdings_plain_label(row.get('suggested_action'))}")

    def add_section(title: str, rows: list[dict[str, Any]], empty: str) -> None:
        lines.extend(["", title + ":"])
        if not rows:
            lines.append(f"- {empty}")
            return
        for row in rows:
            lines.append(f"- ticker: {row['ticker']}")
            lines.append(f"  advice group: {row['advice_group']}")
            lines.append(f"  priority tag: {row['priority_tag']}")
            lines.append(f"  final score: {row['final_score']}")
            lines.append(f"  suggested action: {row['suggested_action']}")
            lines.append(f"  entry zone: {row['entry_zone'] or 'n/a'}")
            lines.append(f"  invalidation price: {row['invalidation_price'] or 'n/a'}")
            lines.append(f"  target/reward-risk: {row['target_reward_risk'] or 'n/a'}")
            lines.append(f"  reason summary: {row['reason_summary']}")
            lines.append(f"  key risk: {row['key_risk']}")
            lines.append(f"  what changes the decision: {row['what_changes_the_decision']}")

    lines.extend(["", "NEW CANDIDATES:"])
    add_section("ACTIONABLE WATCH", brief.get("actionable_watch", []), "No actionable names today.")
    add_section("WATCH / WAIT", brief.get("watch_wait", []), "No watch/wait names worth surfacing.")
    add_section("DO NOT CHASE / AVOID FOR NOW", brief.get("do_not_chase", []), "No notable avoid warnings.")

    lines.extend([
        "",
        "List of ACTIONABLE WATCH names today:",
        f"- {', '.join(brief.get('all_actionable_watch_names') or ['none'])}",
        "",
        "Top WATCH / WAIT names:",
        f"- {', '.join(brief.get('top_watch_wait_names') or ['none'])}",
        "",
        "DO NOT CHASE warnings:",
    ])
    warnings = brief.get("do_not_chase_warnings") or []
    if warnings:
        for item in warnings:
            lines.append(f"- {item}")
    else:
        lines.append("- none")
    return "\n".join(lines)
