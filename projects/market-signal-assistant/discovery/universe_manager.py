"""Universe manager stub: local watchlist + deterministic metadata only."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import CONFIG_DIR, MARKET_DB, connect, dump_json, now_iso, sha256_text
from discovery.tradability_filter import evaluate_tradability
from live.providers.base import ProviderConfig
from live.providers.massive import MassiveProvider, parse_massive_aggs, parse_massive_snapshot, parse_massive_ticker_details
from live.provider_health import record_provider_result
from live.providers.etrade import quote as etrade_quote, parse_bid_ask as parse_etrade_bid_ask, ACCESS_TOKEN_PATH

# Phase-safe local metadata. No external calls.
DEFAULT_METADATA: dict[str, dict[str, Any]] = {
    "RKLB": {"exchange":"NASDAQ","market_cap":4500000000,"avg_daily_volume":6500000,"etrade_supported":True,"optionsable":True,"bid":15.00,"ask":15.04},
    "PL": {"exchange":"NYSE","market_cap":1200000000,"avg_daily_volume":1800000,"etrade_supported":True,"optionsable":True,"bid":2.45,"ask":2.47},
    "FLY": {"exchange":"NASDAQ","market_cap":3000000000,"avg_daily_volume":1100000,"etrade_supported":True,"optionsable":False,"bid":25.00,"ask":25.12},
    "SPY": {"exchange":"NYSE","market_cap":500000000000,"avg_daily_volume":65000000,"etrade_supported":True,"optionsable":True,"bid":500.00,"ask":500.02},
    "QQQ": {"exchange":"NASDAQ","market_cap":250000000000,"avg_daily_volume":45000000,"etrade_supported":True,"optionsable":True,"bid":420.00,"ask":420.02},
}

EXCHANGE_MAP = {
    "XNYS": "NYSE",
    "XNAS": "NASDAQ",
    "ARCX": "NYSE",
    "BATS": "NYSE",
}


def load_watchlist() -> list[str]:
    import json
    p = CONFIG_DIR / "watchlist.json"
    return [s.upper() for s in json.loads(p.read_text()).get("tickers", [])]


def load_rules() -> dict[str, Any]:
    import json
    return json.loads((CONFIG_DIR / "universe_rules.json").read_text())


def etrade_quote_metadata(symbol: str) -> dict[str, Any]:
    if not ACCESS_TOKEN_PATH.exists():
        return {}
    try:
        status, body = etrade_quote([symbol])
        if status >= 400:
            return {}
        row = parse_etrade_bid_ask(body).get(symbol.upper(), {})
    except Exception:
        return {}
    md: dict[str, Any] = {}
    if row.get("bid") is not None:
        md["bid"] = row.get("bid")
    if row.get("ask") is not None:
        md["ask"] = row.get("ask")
    if row.get("bid_size") is not None:
        md["bid_size"] = row.get("bid_size")
    if row.get("ask_size") is not None:
        md["ask_size"] = row.get("ask_size")
    if row.get("quote_status") is not None:
        md["quote_status"] = row.get("quote_status")
    return md


def massive_metadata(symbol: str) -> dict[str, Any]:
    cfg = ProviderConfig(ROOT / "config" / "data_providers.json")
    if not cfg.provider_enabled("massive"):
        return {}
    provider_cfg = cfg.provider("massive")
    massive = MassiveProvider(cfg)
    md: dict[str, Any] = {"etrade_supported": True}

    details = massive.ticker_details(symbol)
    record_provider_result(details)
    detail_md = parse_massive_ticker_details(details)
    exchange = detail_md.get("exchange")
    if exchange:
        md["exchange"] = EXCHANGE_MAP.get(str(exchange), exchange)
    if detail_md.get("market_cap") is not None:
        md["market_cap"] = detail_md.get("market_cap")

    aggs = massive.aggregates(symbol)
    record_provider_result(aggs)
    rows = parse_massive_aggs(aggs)
    if rows:
        vols = [float(r.get("volume") or 0) for r in rows[-30:] if r.get("volume") is not None]
        if vols:
            md["avg_daily_volume"] = sum(vols) / len(vols)

    if bool(provider_cfg.get("snapshot_enabled", False)):
        snapshot = massive.snapshot(symbol)
        record_provider_result(snapshot)
        snap_md = parse_massive_snapshot(snapshot)
        if snap_md.get("bid") is not None:
            md["bid"] = snap_md.get("bid")
        if snap_md.get("ask") is not None:
            md["ask"] = snap_md.get("ask")

    return md


def explain_symbol(symbol: str, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    symbol = symbol.upper()
    rules = load_rules()
    md = dict(DEFAULT_METADATA.get(symbol, {}))
    md.update({k: v for k, v in massive_metadata(symbol).items() if v is not None})
    md.update({k: v for k, v in etrade_quote_metadata(symbol).items() if v is not None})
    if metadata:
        md.update(metadata)
    result = evaluate_tradability(symbol, md, rules)
    return {"symbol": symbol, "metadata": md, "tradability": result.to_dict()}


def build_universe() -> dict[str, Any]:
    rules = load_rules()
    included: list[str] = []
    excluded: dict[str, Any] = {}
    for symbol in sorted(set(load_watchlist()) | {"SPY", "QQQ"}):
        md = dict(DEFAULT_METADATA.get(symbol, {}))
        md.update({k: v for k, v in massive_metadata(symbol).items() if v is not None})
        md.update({k: v for k, v in etrade_quote_metadata(symbol).items() if v is not None})
        result = evaluate_tradability(symbol, md, rules)
        if result.tradable:
            included.append(symbol)
        else:
            excluded[symbol] = result.to_dict()
    payload = {"included": included, "excluded": excluded, "rules_hash": sha256_text(dump_json(rules))}
    with connect(MARKET_DB) as con:
        con.execute("INSERT INTO universe_snapshots(observed_at, universe_name, included_symbols_json, excluded_symbols_json, rules_hash) VALUES (?,?,?,?,?)", (now_iso(), "default", dump_json(included), dump_json(excluded), payload["rules_hash"]))
    return payload
