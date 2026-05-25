#!/usr/bin/env python3
"""CLI for the complete observe-only Golden Opportunity Finder."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import CONFIG_DIR, ENGINE_DB, EVAL_CANDLE_DB, MARKET_DB, EVALUATOR_DB, META_DB, connect, pretty_json
from live.market_data_store import candle_store_status
from discovery.universe_manager import explain_symbol, build_universe
from live.market_signal import scan_symbol, scan_watchlist
from live.alert_candidates import (
    build_position_monitor,
    collect_alert_candidates,
    format_alert_candidates_brief,
    format_alert_candidates_debug,
    format_position_monitor_brief,
    load_active_positions,
    position_close,
    position_open,
)
from live.holdings_analysis import build_holdings_summary, format_holdings_summary_brief, build_tax_context_report, format_tax_context_brief
from live.holdings_state import holdings_close, holdings_upsert
from live.brief_formatter import format_ticker_brief
from live.morning_brief import build_morning_brief, format_brief_text, scan_rows as scan_morning_rows
from live.providers.base import ProviderConfig, utc_now_iso
from live.regime_governor import classify_regime
from scripts.validate_matrix import validate_matrix


def cmd_init_db(args) -> int:
    from scripts.init_db import init_db
    print(pretty_json(init_db()))
    return 0


def cmd_validate(args) -> int:
    ok, errors, warnings = validate_matrix()
    print(pretty_json({"ok": ok, "errors": errors, "warnings": warnings}))
    return 0 if ok else 2


def _db_tables(db):
    if not db.exists(): return []
    with connect(db) as con:
        return [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]


def _wal_mode(db):
    if not db.exists(): return "missing"
    with connect(db) as con:
        return con.execute("PRAGMA journal_mode").fetchone()[0]


def cmd_status(args) -> int:
    cfg = json.loads((CONFIG_DIR / "watchlist.json").read_text())
    manifest_path = CONFIG_DIR / "config_manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    status = {
        "project_root": str(ROOT),
        "observe_only": cfg.get("observe_only"),
        "external_calls_enabled": False,
        "alerts_enabled": bool(manifest.get("external_alerts_enabled", False)),
        "alerts_note": manifest.get("external_alerts_note"),
        "databases": {
            "market_data": {"path": str(MARKET_DB), "exists": MARKET_DB.exists(), "journal_mode": _wal_mode(MARKET_DB), "tables": _db_tables(MARKET_DB)},
            "engine_state": {"path": str(ENGINE_DB), "exists": ENGINE_DB.exists(), "journal_mode": _wal_mode(ENGINE_DB), "tables": _db_tables(ENGINE_DB)},
            "evaluator": {"path": str(EVALUATOR_DB), "exists": EVALUATOR_DB.exists(), "journal_mode": _wal_mode(EVALUATOR_DB), "tables": _db_tables(EVALUATOR_DB)},
            "sentinel_meta": {"path": str(META_DB), "exists": META_DB.exists(), "journal_mode": _wal_mode(META_DB), "tables": _db_tables(META_DB)},
        }
    }
    print(pretty_json(status))
    return 0


def cmd_ticker(args) -> int:
    result = scan_symbol(args.symbol.upper()) if args.scan else {"symbol": args.symbol.upper(), "tradability": explain_symbol(args.symbol.upper())}
    if args.brief:
        print(format_ticker_brief(result))
    else:
        print(pretty_json(result))
    return 0


def cmd_scan(args) -> int:
    print(pretty_json(scan_watchlist()))
    return 0


def cmd_regime(args) -> int:
    print(pretty_json(classify_regime().to_dict()))
    return 0


def cmd_seed_demo(args) -> int:
    script = ROOT / "scripts" / "dev_seed_data.py"
    proc = subprocess.run([sys.executable, str(script)], cwd=str(ROOT), text=True, capture_output=True)
    print(proc.stdout.strip())
    if proc.stderr.strip(): print(proc.stderr.strip(), file=sys.stderr)
    return proc.returncode


def cmd_db_check(args) -> int:
    missing = []
    for db in [MARKET_DB, ENGINE_DB, EVALUATOR_DB, META_DB]:
        if not db.exists(): missing.append(str(db))
    ok, errors, warnings = validate_matrix()
    report = {"ok": not missing and ok, "missing_dbs": missing, "matrix_errors": errors, "matrix_warnings": warnings, "wal": {str(db): _wal_mode(db) for db in [MARKET_DB, ENGINE_DB, EVALUATOR_DB, META_DB]}}
    print(pretty_json(report))
    return 0 if report["ok"] else 2


def cmd_data_status(args) -> int:
    cfg = ProviderConfig(args.config)
    rows = []
    for name, p in sorted(cfg.providers.items()):
        rows.append({
            "provider": name,
            "configured_enabled": bool(p.get("enabled")),
            "effective_enabled": cfg.provider_enabled(name),
            "data_type": p.get("data_type"),
            "cache_ttl_seconds": cfg.ttl(name),
            "stale_after_seconds": cfg.stale_after(name),
            "requires_env": p.get("api_key_env") or p.get("user_agent_env"),
            "status": p.get("status", "configured"),
        })
    print(pretty_json({
        "generated_at": utc_now_iso(),
        "external_calls_enabled": cfg.external_calls_enabled,
        "fail_closed": cfg.fail_closed,
        "cache_dir": str(cfg.cache_dir),
        "providers": rows,
        "observe_only": True,
        "ok_to_auto_apply": False,
    }))
    return 0


def cmd_market_data_status(args) -> int:
    """Show evaluation candle store status (runtime/local/market_data.sqlite)."""
    status = candle_store_status(EVAL_CANDLE_DB)

    if not args.brief:
        print(pretty_json(status))
        return 0

    lines = [
        "MSA evaluation candle store",
        "===========================",
        "",
        f"DB path   : {status['db_path']}",
        f"DB exists : {status['db_exists']}",
        "",
    ]

    if not status["db_exists"]:
        lines.append(
            "No candle DB yet — run: python3 live/cli.py alert-candidates --brief"
        )
        print("\n".join(lines))
        return 0

    lines.append(f"total symbols  : {status['total_symbols']}")
    lines.append(f"total rows     : {status['total_rows']}")
    lines.append(f"latest candle  : {status['latest_date'] or 'none'}")
    lines.append(f"oldest candle  : {status['oldest_date'] or 'none'}")
    lines.append("")

    bms = status.get("benchmarks", {})
    for bm in ("SPY", "QQQ"):
        bm_data = bms.get(bm, {})
        flag = "OK" if bm_data.get("ok") else "MISSING"
        rows = bm_data.get("rows", 0)
        latest = bm_data.get("latest_date") or "—"
        lines.append(f"{bm:5s}: {rows:4d} rows, latest {latest}  [{flag}]")

    if status.get("error"):
        lines.append("")
        lines.append(f"ERROR: {status['error']}")

    print("\n".join(lines))
    return 0


def cmd_morning_brief(args) -> int:
    rows = scan_morning_rows()
    brief = build_morning_brief(rows)
    if args.brief:
        print(format_brief_text(brief))
    else:
        print(pretty_json(brief))
    return 0


def cmd_alert_candidates(args) -> int:
    report = collect_alert_candidates(write_log=not args.no_log, fresh_review=args.fresh_review)
    if args.brief:
        print(format_alert_candidates_brief(report))
    elif args.debug:
        print(format_alert_candidates_debug(report))
    else:
        print(pretty_json(report))
    return 0


def cmd_position_open(args) -> int:
    row = position_open(args.ticker, args.entry_price, args.entry_date, args.planned_horizon)
    print(pretty_json({"ok": True, "position_opened": row, "real_notifications_enabled": False}))
    return 0


def cmd_position_close(args) -> int:
    row = position_close(args.ticker, args.exit_price, args.reason)
    print(pretty_json({"ok": True, "position_closed": row, "real_notifications_enabled": False}))
    return 0


def cmd_position_monitor(args) -> int:
    from live.holdings_analysis import format_position_monitor_brief as _fmt_brief
    report = build_position_monitor()
    if args.brief:
        print(_fmt_brief(report, debug=False))
    elif args.debug:
        print(_fmt_brief(report, debug=True))
    else:
        print(pretty_json(report))
    return 0


def cmd_holdings_upsert(args) -> int:
    avg_cost = args.avg_cost if args.avg_cost is not None else args.purchase_price
    if args.shares is None and avg_cost is None:
        raise SystemExit('holdings-upsert requires --shares and/or --avg-cost/--purchase-price')
    row = holdings_upsert(args.ticker, args.shares, avg_cost, purchase_date=args.purchase_date, account=args.account, notes=args.notes)
    print(pretty_json({"ok": True, "holding_upserted": row, "real_notifications_enabled": False}))
    return 0


def cmd_holdings_close(args) -> int:
    row = holdings_close(args.ticker, reason=args.reason)
    print(pretty_json({"ok": True, "holding_closed": row, "real_notifications_enabled": False}))
    return 0


def cmd_portfolio_constraints(args) -> int:
    from live.portfolio_constraints import (
        load_constraints, load_sector_map,
        compute_portfolio_exposure, check_holdings_constraints,
        format_constraint_summary,
    )
    constraints = load_constraints()
    sector_map = load_sector_map()
    positions = build_position_monitor().get('positions', [])
    exposure = compute_portfolio_exposure(positions, sector_map_override=sector_map)
    violations = check_holdings_constraints(exposure, constraints)
    if args.brief:
        lines = format_constraint_summary(exposure, violations, constraints)
        print('\n'.join(lines))
    else:
        print(pretty_json({
            'constraints': constraints,
            'exposure': exposure,
            'violations': violations,
            'real_notifications_enabled': False,
        }))
    return 1 if violations else 0


def cmd_holdings_summary(args) -> int:
    report = build_holdings_summary()
    if args.brief:
        print(format_holdings_summary_brief(report))
    else:
        print(pretty_json(report))
    return 0


def cmd_tax_context(args) -> int:
    report = build_tax_context_report(args.ticker)
    if args.brief:
        print(format_tax_context_brief(report))
    else:
        print(pretty_json(report))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="OpenClaw Golden Opportunity Finder (observe-only)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db").set_defaults(func=cmd_init_db)
    sub.add_parser("validate").set_defaults(func=cmd_validate)
    sub.add_parser("status").set_defaults(func=cmd_status)
    sub.add_parser("db-check").set_defaults(func=cmd_db_check)
    sub.add_parser("seed-demo").set_defaults(func=cmd_seed_demo)
    sub.add_parser("scan").set_defaults(func=cmd_scan)
    sub.add_parser("regime").set_defaults(func=cmd_regime)
    ds = sub.add_parser("data-status")
    ds.add_argument("--config", default="config/data_providers.json")
    ds.set_defaults(func=cmd_data_status)
    mds = sub.add_parser("market-data-status")
    mds.add_argument("--brief", action="store_true", help="Print a human-readable candle store summary")
    mds.set_defaults(func=cmd_market_data_status, brief=False)
    mb = sub.add_parser("morning-brief")
    mb.add_argument("--brief", action="store_true", help="Print a human-readable morning brief")
    mb.set_defaults(func=cmd_morning_brief, brief=False)
    ac = sub.add_parser("alert-candidates")
    ac.add_argument("--brief", action="store_true", help="Print plain-English dry-run alert candidates")
    ac.add_argument("--debug", action="store_true", help="Print debug JSON with internal categories and scoring context")
    ac.add_argument("--fresh-review", action="store_true", help="Ignore persisted dry-run dedupe/cap state for a clean manual review pass")
    ac.add_argument("--no-log", action="store_true", help="Do not append this run to the dry-run candidate alert log")
    ac.set_defaults(func=cmd_alert_candidates, brief=False, debug=False, fresh_review=False, no_log=False)
    po = sub.add_parser("position-open")
    po.add_argument("--ticker", required=True)
    po.add_argument("--entry-price", required=True, type=float)
    po.add_argument("--entry-date", required=True)
    po.add_argument("--planned-horizon", required=True)
    po.set_defaults(func=cmd_position_open)
    pm = sub.add_parser("position-monitor")
    pm.add_argument("--brief", action="store_true", help="Print plain-English exit/trim/hold state (hides raw reason codes)")
    pm.add_argument("--debug", action="store_true", help="Print exit states with raw reason codes and internal fields")
    pm.set_defaults(func=cmd_position_monitor, brief=False, debug=False)
    pc = sub.add_parser("position-close")
    pc.add_argument("--ticker", required=True)
    pc.add_argument("--exit-price", required=True, type=float)
    pc.add_argument("--reason", required=True)
    pc.set_defaults(func=cmd_position_close)
    hu = sub.add_parser("holdings-upsert")
    hu.add_argument("--ticker", required=True)
    hu.add_argument("--shares", type=float)
    hu.add_argument("--avg-cost", type=float)
    hu.add_argument("--purchase-price", type=float)
    hu.add_argument("--purchase-date")
    hu.add_argument("--account")
    hu.add_argument("--notes")
    hu.set_defaults(func=cmd_holdings_upsert)
    pcon = sub.add_parser("portfolio-constraints")
    pcon.add_argument("--brief", action="store_true", help="Print plain-English constraint summary")
    pcon.set_defaults(func=cmd_portfolio_constraints, brief=False)
    hs = sub.add_parser("holdings-summary")
    hs.add_argument("--brief", action="store_true", help="Print a plain-English holdings summary")
    hs.add_argument("--debug", action="store_true", help="Print raw holdings calculations")
    hs.set_defaults(func=cmd_holdings_summary, brief=False, debug=False)
    tc = sub.add_parser("tax-context")
    tc.add_argument("--ticker")
    tc.add_argument("--brief", action="store_true", help="Print a plain-English tax context / tax lots summary")
    tc.set_defaults(func=cmd_tax_context, brief=False)
    hc = sub.add_parser("holdings-close")
    hc.add_argument("--ticker", required=True)
    hc.add_argument("--reason")
    hc.set_defaults(func=cmd_holdings_close)
    t = sub.add_parser("ticker")
    t.add_argument("symbol")
    t.add_argument("--no-scan", action="store_false", dest="scan", help="Only explain local tradability metadata")
    t.add_argument("--brief", action="store_true", help="Print a human-readable ticker brief instead of JSON")
    t.set_defaults(func=cmd_ticker, scan=True, brief=False)
    args = p.parse_args(argv)
    return args.func(args)

if __name__ == "__main__":
    raise SystemExit(main())
