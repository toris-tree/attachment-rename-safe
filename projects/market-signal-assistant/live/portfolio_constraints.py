"""Deterministic portfolio constraint enforcement.

Pure module — no network calls, no project imports, no side effects on import.
All thresholds come from config/portfolio_constraints.json.
Sector tags come from config/sector_map.json (optional — missing = sector unknown, not a failure).

Constraint rules (all configurable via config/portfolio_constraints.json):
  1. max_position_weight_pct       — warn if any holding exceeds this % of tracked portfolio
  2. max_sector_exposure_pct       — warn if any sector's combined weight exceeds this %
  3. max_single_position_dollar_risk — warn if any holding has > $X at risk (current → stop)
  4. block_add_language_on_breach  — if True, downgrade ACTIONABLE WATCH → WATCH / WAIT
                                     and replace add-style language with [PORTFOLIO LIMIT] note

Sector resolution order for each position row:
  1. row.get('sector') — set by analyze_tracked_holding / holdings_analysis.SECTOR_MAP
  2. sector_map_override.get(ticker) — from config/sector_map.json
  3. 'unknown' — sector rule skipped; shown as "sector unknown" in output

All constraint violations are informational (observe-only).
No positions are modified, sold, or auto-acted upon.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
_CONSTRAINTS_FILE = ROOT / "config" / "portfolio_constraints.json"
_SECTOR_MAP_FILE = ROOT / "config" / "sector_map.json"

_DEFAULTS: dict[str, Any] = {
    "max_position_weight_pct": 25.0,
    "max_sector_exposure_pct": 50.0,
    "max_single_position_dollar_risk": 2000.0,
    "block_add_language_on_breach": True,
}

_UNKNOWN_SECTOR_LABELS: frozenset[str] = frozenset({"Unknown", "unknown", "", "none"})


# ---------------------------------------------------------------------------
# Config loaders
# ---------------------------------------------------------------------------

def load_constraints() -> dict[str, Any]:
    """Load constraint thresholds, falling back to defaults for any missing keys."""
    if not _CONSTRAINTS_FILE.exists():
        return dict(_DEFAULTS)
    try:
        data = json.loads(_CONSTRAINTS_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return dict(_DEFAULTS)
        out = dict(_DEFAULTS)
        out.update({k: v for k, v in data.items() if k in _DEFAULTS})
        return out
    except Exception:
        return dict(_DEFAULTS)


def load_sector_map() -> dict[str, str]:
    """Load optional sector map. Returns {} if the file is missing — not a failure.

    Keys are uppercased on load. The '_note' meta-key is silently dropped.
    """
    if not _SECTOR_MAP_FILE.exists():
        return {}
    try:
        data = json.loads(_SECTOR_MAP_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        return {
            str(k).upper(): str(v)
            for k, v in data.items()
            if k and str(k) != "_note" and v and str(v) not in _UNKNOWN_SECTOR_LABELS
        }
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Exposure computation
# ---------------------------------------------------------------------------

def compute_portfolio_exposure(
    positions: list[dict[str, Any]],
    sector_map_override: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Compute current portfolio exposure from a list of position rows.

    Each row is expected to have:
      ticker (str), market_value (float|None),
      dollar_risk_to_invalidation (float|None), sector (str|None).

    These are present on rows returned by analyze_tracked_holding() and
    build_position_monitor_report().  sector_map_override supplements rows
    where sector is None or 'Unknown'.

    Returns a dict with:
      total_portfolio_value, positions (per-ticker dict with weight/risk/sector),
      sector_exposure (sector → pct), sector_unknown_tickers,
      max_weight_ticker / max_weight_pct, max_dollar_risk_ticker / max_dollar_risk.
    """
    override = {str(k).upper(): str(v) for k, v in (sector_map_override or {}).items()}

    # Total portfolio value from rows that have market_value
    total_value = sum(
        float(p.get("market_value") or 0)
        for p in positions
        if p.get("market_value") is not None
    )

    pos_map: dict[str, dict[str, Any]] = {}
    sector_exposure: dict[str, float] = {}
    sector_unknown: list[str] = []

    for p in positions:
        ticker = str(p.get("ticker") or "").upper()
        if not ticker:
            continue
        mv = float(p.get("market_value") or 0)
        dollar_risk = float(p.get("dollar_risk_to_invalidation") or 0)
        weight_pct = round((mv / total_value * 100.0), 2) if total_value > 0 else 0.0

        # Sector: row-level first, then override map
        raw_sector = p.get("sector")
        sector_known = bool(raw_sector) and str(raw_sector) not in _UNKNOWN_SECTOR_LABELS
        if not sector_known:
            raw_sector = override.get(ticker)
            sector_known = bool(raw_sector) and str(raw_sector) not in _UNKNOWN_SECTOR_LABELS

        sector = str(raw_sector) if sector_known else "unknown"
        if not sector_known:
            sector_unknown.append(ticker)
        else:
            sector_exposure[sector] = round(
                sector_exposure.get(sector, 0.0) + weight_pct, 2
            )

        pos_map[ticker] = {
            "weight_pct": weight_pct,
            "market_value": round(mv, 2),
            "dollar_risk": round(dollar_risk, 2),
            "sector": sector,
            "sector_known": sector_known,
        }

    max_w_ticker = max(pos_map, key=lambda t: pos_map[t]["weight_pct"], default=None)
    max_w_pct = pos_map[max_w_ticker]["weight_pct"] if max_w_ticker else 0.0
    max_dr_ticker = max(pos_map, key=lambda t: pos_map[t]["dollar_risk"], default=None)
    max_dr = pos_map[max_dr_ticker]["dollar_risk"] if max_dr_ticker else 0.0

    return {
        "total_portfolio_value": round(total_value, 2),
        "positions": pos_map,
        "sector_exposure": sector_exposure,
        "sector_unknown_tickers": sector_unknown,
        "max_weight_ticker": max_w_ticker,
        "max_weight_pct": round(max_w_pct, 2),
        "max_dollar_risk_ticker": max_dr_ticker,
        "max_dollar_risk": round(max_dr, 2),
    }


# ---------------------------------------------------------------------------
# Constraint checks
# ---------------------------------------------------------------------------

def check_candidate_constraints(
    ticker: str,
    candidate_sector: str | None,
    exposure: dict[str, Any],
    constraints: dict[str, Any],
) -> dict[str, Any]:
    """Check portfolio constraints for a candidate (new or already held).

    ticker: the candidate ticker
    candidate_sector: sector label for this ticker, or None / 'unknown'
    exposure: output of compute_portfolio_exposure()
    constraints: output of load_constraints()

    Verdict:
      'ok'        — no constraints breached
      'warn'      — soft breach (dollar risk only); advice group unchanged
      'block_add' — hard breach (weight or sector); add language blocked

    Returns dict with verdict, violations list, constraint_note, sector info.
    """
    ticker = ticker.upper()
    max_weight = float(constraints.get("max_position_weight_pct", 25.0))
    max_sector = float(constraints.get("max_sector_exposure_pct", 50.0))
    max_dollar_risk = float(constraints.get("max_single_position_dollar_risk", 2000.0))
    block_on_breach = bool(constraints.get("block_add_language_on_breach", True))

    positions = exposure.get("positions", {})
    sector_exposure = exposure.get("sector_exposure", {})

    violations: list[dict[str, Any]] = []
    sector_known = (
        bool(candidate_sector)
        and str(candidate_sector) not in _UNKNOWN_SECTOR_LABELS
    )
    sector = str(candidate_sector) if sector_known else "unknown"

    # Rule 1 — position already held and overweight
    if ticker in positions:
        current_weight = positions[ticker]["weight_pct"]
        if current_weight >= max_weight:
            violations.append({
                "rule": "max_position_weight_pct",
                "ticker": ticker,
                "current_value": current_weight,
                "limit": max_weight,
                "message": (
                    f"{ticker} already at {current_weight:.1f}% weight "
                    f"(limit {max_weight:.0f}%)"
                ),
                "severity": "block_add",
            })
        # Rule 3 — dollar risk for existing holding
        dollar_risk = positions[ticker].get("dollar_risk", 0.0)
        if dollar_risk >= max_dollar_risk:
            violations.append({
                "rule": "max_single_position_dollar_risk",
                "ticker": ticker,
                "current_value": dollar_risk,
                "limit": max_dollar_risk,
                "message": (
                    f"{ticker} has ${dollar_risk:,.0f} at risk "
                    f"(limit ${max_dollar_risk:,.0f})"
                ),
                "severity": "warn",
            })

    # Rule 2 — sector already overexposed
    current_sector_pct: float | None = None
    if sector_known:
        current_sector_pct = sector_exposure.get(sector, 0.0)
        if current_sector_pct >= max_sector:
            violations.append({
                "rule": "max_sector_exposure_pct",
                "sector": sector,
                "current_value": current_sector_pct,
                "limit": max_sector,
                "message": (
                    f"{sector} sector at {current_sector_pct:.1f}% "
                    f"(limit {max_sector:.0f}%)"
                ),
                "severity": "block_add",
            })

    if not violations:
        verdict = "ok"
    elif any(v["severity"] == "block_add" for v in violations) and block_on_breach:
        verdict = "block_add"
    else:
        verdict = "warn"

    constraint_note = "; ".join(v["message"] for v in violations) if violations else ""

    return {
        "verdict": verdict,
        "violations": violations,
        "constraint_note": constraint_note,
        "sector": sector,
        "sector_known": sector_known,
        "sector_exposure_pct": current_sector_pct,
    }


def check_holdings_constraints(
    exposure: dict[str, Any],
    constraints: dict[str, Any],
) -> list[dict[str, Any]]:
    """Check all current holdings against all constraint rules.

    Returns a flat list of violation dicts (empty if all within limits).
    """
    max_weight = float(constraints.get("max_position_weight_pct", 25.0))
    max_sector = float(constraints.get("max_sector_exposure_pct", 50.0))
    max_dollar_risk = float(constraints.get("max_single_position_dollar_risk", 2000.0))

    violations: list[dict[str, Any]] = []

    for ticker, pos in exposure.get("positions", {}).items():
        weight = pos["weight_pct"]
        if weight > max_weight:
            violations.append({
                "rule": "max_position_weight_pct",
                "ticker": ticker,
                "current_value": weight,
                "limit": max_weight,
                "message": f"{ticker}: {weight:.1f}% weight exceeds {max_weight:.0f}% limit",
                "severity": "warn",
            })
        dollar_risk = pos.get("dollar_risk", 0.0)
        if dollar_risk > max_dollar_risk:
            violations.append({
                "rule": "max_single_position_dollar_risk",
                "ticker": ticker,
                "current_value": dollar_risk,
                "limit": max_dollar_risk,
                "message": (
                    f"{ticker}: ${dollar_risk:,.0f} at risk exceeds "
                    f"${max_dollar_risk:,.0f} limit"
                ),
                "severity": "warn",
            })

    for sector, pct in exposure.get("sector_exposure", {}).items():
        if pct > max_sector:
            violations.append({
                "rule": "max_sector_exposure_pct",
                "sector": sector,
                "current_value": pct,
                "limit": max_sector,
                "message": f"{sector} sector: {pct:.1f}% exceeds {max_sector:.0f}% limit",
                "severity": "warn",
            })

    return violations


# ---------------------------------------------------------------------------
# Downgrade helper
# ---------------------------------------------------------------------------

def apply_constraint_downgrade(
    candidate_row: dict[str, Any],
    check_result: dict[str, Any],
) -> dict[str, Any]:
    """Return a modified copy of candidate_row with constraint metadata applied.

    block_add verdict:
      - 'ACTIONABLE WATCH' advice_group → 'WATCH / WAIT'
      - suggested_action replaced with [PORTFOLIO LIMIT] note
    warn verdict:
      - advice_group unchanged
      - [PORTFOLIO CAUTION] note appended to suggested_action
    ok verdict:
      - no changes to advice/action fields; constraint metadata still added

    Always adds: constraint_verdict, constraint_note, constraint_violations,
                 constraint_sector, constraint_sector_known, constraint_sector_exposure_pct.
    """
    row = copy.deepcopy(candidate_row)
    verdict = check_result.get("verdict", "ok")
    note = check_result.get("constraint_note", "")

    row["constraint_verdict"] = verdict
    row["constraint_note"] = note
    row["constraint_violations"] = check_result.get("violations", [])
    row["constraint_sector"] = check_result.get("sector", "unknown")
    row["constraint_sector_known"] = check_result.get("sector_known", False)
    row["constraint_sector_exposure_pct"] = check_result.get("sector_exposure_pct")

    if verdict == "block_add" and note:
        current_group = str(row.get("advice_group") or "")
        if current_group == "ACTIONABLE WATCH":
            row["advice_group"] = "WATCH / WAIT"
            row["advice_group_original"] = "ACTIONABLE WATCH"
        row["suggested_action"] = f"[PORTFOLIO LIMIT] {note}"
    elif verdict == "warn" and note:
        existing = str(row.get("suggested_action") or "")
        suffix = f"[PORTFOLIO CAUTION: {note}]"
        row["suggested_action"] = f"{existing} {suffix}".strip() if existing else suffix

    return row


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------

def format_constraint_summary(
    exposure: dict[str, Any],
    violations: list[dict[str, Any]],
    constraints: dict[str, Any],
) -> list[str]:
    """Return plain-text lines for the PORTFOLIO CONSTRAINTS section.

    Used by morning-brief --brief and the portfolio-constraints CLI command.
    """
    max_weight = float(constraints.get("max_position_weight_pct", 25.0))
    max_sector = float(constraints.get("max_sector_exposure_pct", 50.0))
    max_dollar_risk = float(constraints.get("max_single_position_dollar_risk", 2000.0))

    lines: list[str] = []

    if not violations:
        lines.append(
            f"Portfolio constraints: all within limits "
            f"(weight <={max_weight:.0f}%, sector <={max_sector:.0f}%, "
            f"risk <=${max_dollar_risk:,.0f})"
        )
    else:
        lines.append(f"Portfolio constraints: {len(violations)} limit breach(es)")
        for v in violations:
            lines.append(f"  [WARN] {v['message']}")

    sector_exp = exposure.get("sector_exposure", {})
    if sector_exp:
        lines.append("Sector exposure:")
        for sector, pct in sorted(sector_exp.items(), key=lambda x: -x[1]):
            tag = " [LIMIT]" if pct > max_sector else ""
            lines.append(f"  {sector}: {pct:.1f}%{tag}")

    unknown = exposure.get("sector_unknown_tickers", [])
    if unknown:
        lines.append(
            f"Sector unknown (not in sector_map.json): {', '.join(sorted(unknown))}"
        )

    return lines
