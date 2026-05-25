"""End-to-end observe-only scan orchestration."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import CONFIG_DIR, ENGINE_DB, connect, config_hash, dump_json, now_iso, sha256_text
from discovery.universe_manager import explain_symbol, build_universe
from live.alert_engine import record_alert_if_needed, stale_after
from live.broker_context import get_broker_context
from live.data_health import evaluate_data_health
from live.data_provider_consensus import compute_provider_consensus
from live.event_context import compute_event_context
from live.execution_context import classify_execution
from live.macro_expectation_consensus import compute_macro_expectation_consensus
from live.news_context import compute_news_context
from live.polymarket_context import compute_polymarket_context
from live.price_context import compute_price_context, fetch_candles
from live.providers.base import ProviderConfig
from live.providers.nasdaq import NasdaqAnalystProvider, parse_nasdaq_quote_info
from live.regime_governor import classify_regime
from live.signal_policy import classify_signal_state
from live.sector_context import compute_sector_context
from live.state_machine import build_state_vector
from live.state_resolver import resolve_state
from live.time_sync import check_time_sync
from live.truth_decay import apply_truth_decay


def _latest_candle_observed_at(symbol: str) -> str | None:
    candles = fetch_candles(symbol, "1d", 1)
    return candles[-1]["observed_at"] if candles else None


def _latest_quote_observed_at(symbol: str) -> str | None:
    try:
        cfg = ProviderConfig(ROOT / "config" / "data_providers.json")
        if not cfg.provider_enabled("nasdaq_analyst"):
            return None
        quote = parse_nasdaq_quote_info(NasdaqAnalystProvider(cfg).quote_info(symbol))
        return quote.get("price_as_of")
    except Exception:
        return None


def _freshest_market_observed_at(symbol: str) -> str | None:
    candidates = [_latest_candle_observed_at(symbol), _latest_quote_observed_at(symbol)]
    best_text: str | None = None
    best_dt = None
    for value in candidates:
        if not value:
            continue
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except Exception:
            continue
        if best_dt is None or dt > best_dt:
            best_dt = dt
            best_text = str(value)
    return best_text


def scan_symbol(symbol: str) -> dict[str, Any]:
    symbol = symbol.upper()
    tradability = explain_symbol(symbol)["tradability"]
    price = compute_price_context(symbol).to_dict()
    time_sync = check_time_sync().to_dict()
    provider = compute_provider_consensus(symbol)
    # Morning briefs are premarket and intentionally use the latest completed
    # daily candle / previous close. Allow weekends and market holidays before
    # treating daily data as stale; this remains observe-only.
    regime = classify_regime().to_dict()
    sector = compute_sector_context(symbol, "QQQ")
    metadata = explain_symbol(symbol)["metadata"]
    execution = classify_execution(metadata.get("bid"), metadata.get("ask")).to_dict()
    broker = get_broker_context(symbol)
    macro = compute_macro_expectation_consensus(symbol)
    pm = compute_polymarket_context(symbol)
    news = compute_news_context(symbol)
    event = compute_event_context(symbol, news)
    missing_bid_ask = "missing_or_invalid_bid_ask" in (execution.get("blockers") or [])
    health = evaluate_data_health({"latest_candle_observed_at": _freshest_market_observed_at(symbol), "max_age_minutes": 60*96, "quote_delayed": False, "provider_conflict": bool(provider.get("provider_conflict")), "time_sync_status": time_sync.get("status"), "missing_bid_ask": missing_bid_ask, "corporate_action_uncertain": "corporate_action_uncertain" in event.get("blockers", [])}).to_dict()
    vector = build_state_vector(
        symbol,
        {
            "price": price,
            "regime": regime,
            "sector": sector,
            "execution": execution,
            "health": health,
            "tradability": tradability,
            "broker": broker,
            "macro": macro | {"polymarket": pm},
            "news": news,
            "event": event,
            "provider": provider,
            "time_sync": time_sync,
        },
    )
    vector = apply_truth_decay(vector)
    resolved = resolve_state(vector)
    final_state = resolved["final_state"]
    policy = classify_signal_state(vector, final_state, bool(resolved["actionable"]))
    vector.update(policy)
    resolved_actionable = bool(resolved["actionable"] and policy["signal_state"] == "ACTIONABLE")
    vector["final_state"] = final_state
    vector["actionable"] = resolved_actionable
    vector["matched_rule"] = resolved["matched_rule"]
    vector["previous_final_state"] = resolved.get("previous_final_state")
    vector["narrative_summary"] = f"{symbol}: {policy['signal_state']} ({final_state}). Setup={vector.get('setup_state')}; Regime={vector.get('regime_state')}; Execution={vector.get('execution_state')}; Data={vector.get('data_health')}"
    write_snapshot(vector, resolved)
    signal_id = None
    if final_state in {"ACTIONABLE_GOLDEN", "GOLDEN_ENTRY_BLOCKED", "GOLDEN_SUPPRESSED", "GOLDEN_EXHAUSTED", "CONFIRMED", "TRIGGERED"}:
        signal_id = write_signal(vector)
    alert = record_alert_if_needed(signal_id, vector, resolved)
    return {"symbol": symbol, "signal_state": policy["signal_state"], "final_state": final_state, "actionable": resolved_actionable, "matched_rule": resolved["matched_rule"], "narrative_summary": vector["narrative_summary"], "why_now": vector.get("why_now"), "why_not": vector.get("why_not"), "blockers": vector.get("blockers"), "signal_policy_reasons": policy.get("signal_policy_reasons"), "signal_reason_codes": policy.get("signal_reason_codes"), "state_vector": vector, "alert": alert}


def write_snapshot(vector: dict[str, Any], resolved: dict[str, Any]) -> None:
    ts = now_iso()
    rules_hash = config_hash()
    code_hash = sha256_text("phase2_full_observe_only")
    if vector.get("matched_rule") == "golden_override_extreme_volume_in_chop":
        vector["why_not"] = [
            x for x in vector.get("why_not", [])
            if x != "suppressed_by_regime"
        ]

    why_now = vector.get("why_now", [])
    why_not = vector.get("why_not", [])
    blockers = vector.get("blockers", [])
    with connect(ENGINE_DB) as con:
        con.execute("INSERT INTO states(observed_at,symbol,previous_final_state,final_state,setup_state,regime_state,execution_state,risk_state,alert_state,state_reason_json,narrative_summary,confidence,urgency,signal_quality,execution_quality,truth_decay_factor,config_version,rules_hash,code_version_hash,dependency_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (ts, vector["symbol"], resolved.get("previous_final_state"), vector["final_state"], vector.get("setup_state"), vector.get("regime_state"), vector.get("execution_state"), vector.get("risk_state"), vector.get("alert_state"), dump_json({"matched_rule": resolved.get("matched_rule")}), vector.get("narrative_summary"), vector.get("confidence"), vector.get("urgency"), vector.get("signal_quality"), vector.get("execution_quality"), vector.get("truth_decay_factor"), "1.0.0-observe-only", rules_hash, code_hash, "stdlib"))
        con.execute("INSERT INTO state_snapshots(observed_at,symbol,previous_final_state,final_state,setup_state,regime_state,execution_state,risk_state,alert_state,active_config,config_version,rules_hash,code_version_hash,dependency_hash,state_vector_json,narrative_summary,why_now_json,why_not_json,blockers_json,signal_quality,execution_quality,confidence,urgency,truth_decay_factor,data_health,data_fidelity_score,created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (ts, vector["symbol"], resolved.get("previous_final_state"), vector["final_state"], vector.get("setup_state"), vector.get("regime_state"), vector.get("execution_state"), vector.get("risk_state"), vector.get("alert_state"), "default", "1.0.0-observe-only", rules_hash, code_hash, "stdlib", dump_json(vector), vector.get("narrative_summary"), dump_json(why_now), dump_json(why_not), dump_json(blockers), vector.get("signal_quality"), vector.get("execution_quality"), vector.get("confidence"), vector.get("urgency"), vector.get("truth_decay_factor"), vector.get("data_health"), vector.get("data_fidelity_score"), "live_engine"))


def write_signal(vector: dict[str, Any]) -> int:
    ts = now_iso()
    with connect(ENGINE_DB) as con:
        cur = con.execute("INSERT INTO signals(created_at,symbol,final_state,setup_state,regime_state,execution_state,risk_state,alert_state,trigger_type,setup_score,confirmation_score,execution_score,confidence,urgency,narrative_summary,why_now_json,why_not_json,invalidation_level,ideal_entry_low,ideal_entry_high,chase_above,stale_after,config_version,rules_hash,code_version_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (ts, vector["symbol"], vector["final_state"], vector.get("setup_state"), vector.get("regime_state"), vector.get("execution_state"), vector.get("risk_state"), vector.get("alert_state"), "LOCAL_PRICE_VOLUME", vector.get("signal_quality"), vector.get("confidence"), vector.get("execution_quality"), vector.get("confidence"), vector.get("urgency"), vector.get("narrative_summary"), dump_json(vector.get("why_now", [])), dump_json(vector.get("why_not", [])), None, None, None, None, stale_after(), "1.0.0-observe-only", config_hash(), sha256_text("phase2_full_observe_only")))
        return int(cur.lastrowid)


def active_holdings_symbols() -> list[str]:
    import json
    holdings_path = ROOT / "holdings" / "holdings.json"
    if not holdings_path.exists():
        return []
    data = json.loads(holdings_path.read_text(encoding="utf-8"))
    return [
        str(h.get("symbol", "")).upper()
        for h in data.get("holdings", [])
        if isinstance(h, dict) and h.get("active", True) and h.get("symbol")
    ]


def scan_watchlist() -> list[dict[str, Any]]:
    import json
    watchlist = [str(s).upper() for s in json.loads((CONFIG_DIR / "watchlist.json").read_text()).get("tickers", [])]
    holdings = active_holdings_symbols()
    symbols = sorted(set(watchlist) | set(holdings))
    build_universe()
    out = [scan_symbol(s) for s in symbols]
    try:
        from scripts.extreme_golden_list import scan_rows
        extreme_result = scan_rows(out, "live/cli.py scan")
    except Exception as exc:
        extreme_result = {"error": str(exc)}
    with connect(ENGINE_DB) as con:
        con.execute("INSERT INTO heartbeat(observed_at,component,status,last_success_at,error_json) VALUES (?,?,?,?,?)", (now_iso(), "market_signal.scan", "OK", now_iso(), dump_json({"symbols": symbols, "watchlist": watchlist, "active_holdings": holdings, "extreme_golden": extreme_result})))
    return out
