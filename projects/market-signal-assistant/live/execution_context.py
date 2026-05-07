"""Execution-quality calculations and spread guardrails."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class ExecutionContext:
    execution_state: str
    execution_quality: float
    spread_pct: float | None
    spread_label: str
    blockers: list[str]
    warnings: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_spread_pct(bid: float | None, ask: float | None) -> float | None:
    if bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid:
        return None
    mid = (bid + ask) / 2
    return (ask - bid) / mid if mid else None


def classify_execution(bid: float | None, ask: float | None, now: datetime | None = None) -> ExecutionContext:
    sp = compute_spread_pct(bid, ask)
    blockers: list[str] = []
    warnings: list[str] = []
    if sp is None:
        # Missing bid/ask is a data gap, not proof that entry is blocked.
        # Keep it non-actionable, but make the uncertainty explicit so reports
        # do not imply a real liquidity/entry rejection.
        return ExecutionContext("NOT_ASSESSED", 20.0, sp, "MISSING_BID_ASK", ["missing_or_invalid_bid_ask"], [])
    if sp >= 0.02:
        return ExecutionContext("LIQUIDITY_MIRAGE", 0.0, sp, "LIQUIDITY_MIRAGE", ["spread_gte_2pct"], [])
    if sp > 0.01:
        return ExecutionContext("ENTRY_BLOCKED", 25.0, sp, "ENTRY_BLOCKED", ["spread_gt_1pct"], [])
    if sp > 0.005:
        return ExecutionContext("CAUTION", 55.0, sp, "CAUTION", [], ["spread_gt_0.5pct"])
    if sp > 0.002:
        return ExecutionContext("ACCEPTABLE", 78.0, sp, "ACCEPTABLE", [], [])
    return ExecutionContext("CLEAN", 95.0, sp, "CLEAN", [], [])
