"""Deterministic tradability rules with no external API calls."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any


@dataclass(frozen=True)
class TradabilityResult:
    symbol: str
    status: str
    tradable: bool
    reasons: list[str]
    warnings: list[str]
    metrics: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def spread_pct(bid: float | None, ask: float | None) -> float | None:
    if bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid:
        return None
    mid = (bid + ask) / 2.0
    return (ask - bid) / mid if mid else None


def classify_spread(spread: float | None) -> str:
    if spread is None:
        return "UNKNOWN"
    if spread >= 0.02:
        return "LIQUIDITY_MIRAGE"
    if spread > 0.01:
        return "ENTRY_BLOCKED"
    if spread > 0.005:
        return "CAUTION"
    if spread > 0.002:
        return "ACCEPTABLE"
    return "CLEAN"


def evaluate_tradability(symbol: str, metadata: dict[str, Any], rules: dict[str, Any]) -> TradabilityResult:
    reasons: list[str] = []
    warnings: list[str] = []
    unknowns: list[str] = []
    exchange = metadata.get("exchange")
    if exchange is None:
        unknowns.append("missing_exchange")
    elif exchange not in set(rules.get("allowed_exchanges", [])):
        reasons.append(f"unsupported_exchange:{exchange}")
    if rules.get("exclude_otc") and metadata.get("is_otc"):
        reasons.append("otc_excluded")
    if rules.get("exclude_pink_sheets") and metadata.get("is_pink"):
        reasons.append("pink_sheet_excluded")
    if rules.get("exclude_foreign_ordinary") and metadata.get("is_foreign_ordinary"):
        reasons.append("foreign_ordinary_excluded")
    if rules.get("etrade_supported_only") and metadata.get("etrade_supported") is False:
        reasons.append("etrade_not_supported")
    market_cap_raw = metadata.get("market_cap")
    market_cap = float(market_cap_raw or 0)
    if market_cap_raw is None:
        unknowns.append("missing_market_cap")
    elif market_cap < float(rules.get("min_market_cap", 0)):
        reasons.append("market_cap_below_min")
    avg_vol_raw = metadata.get("avg_daily_volume")
    avg_vol = float(avg_vol_raw or 0)
    if avg_vol_raw is None:
        unknowns.append("missing_avg_daily_volume")
    elif avg_vol < float(rules.get("min_avg_daily_volume", 0)):
        reasons.append("avg_daily_volume_below_min")
    if metadata.get("halted"):
        reasons.append("halted")
    if metadata.get("quote_delayed"):
        reasons.append("quote_delayed")
    sp = metadata.get("spread_pct")
    if sp is None:
        sp = spread_pct(metadata.get("bid"), metadata.get("ask"))
    spread_state = classify_spread(sp)
    if spread_state == "LIQUIDITY_MIRAGE":
        reasons.append("spread_liquidity_mirage")
    elif spread_state == "ENTRY_BLOCKED":
        reasons.append("spread_entry_blocked")
    elif spread_state == "CAUTION":
        warnings.append("spread_caution")
    if rules.get("prefer_optionsable") and metadata.get("optionsable") is False:
        warnings.append("not_optionsable")
    if reasons:
        status = "BLOCKED"
    elif unknowns:
        status = "UNKNOWN"
        warnings.extend(unknowns)
    else:
        status = "TRADABLE"
    return TradabilityResult(symbol=symbol.upper(), status=status, tradable=status == "TRADABLE", reasons=reasons, warnings=warnings, metrics={"spread_pct": sp, "spread_state": spread_state, "market_cap": market_cap if market_cap_raw is not None else None, "avg_daily_volume": avg_vol if avg_vol_raw is not None else None, "exchange": exchange, "unknowns": unknowns})
