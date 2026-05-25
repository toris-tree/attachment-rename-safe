#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Discovery radar must be fast enough for morning/intraday use. Massive has a
# 13s rate-limit interval, so use no-key Yahoo/Stooq fallbacks here.
os.environ.setdefault("MSA_SKIP_MASSIVE", "1")

from live.candidate_quality import CATEGORY_ORDER, append_signal_rows, evaluate_live_candidate

CONFIG = ROOT / "config" / "smart_universe.json"
FOCUS_POSITIONS = ROOT / "config" / "focus_positions.json"
WATCHLIST = ROOT / "config" / "watchlist.json"
HOLDINGS = ROOT / "holdings" / "holdings.json"
STATE = Path(os.environ.get("MSA_RADAR_STATE", str(ROOT / "data" / "candidate-radar" / "state.json")))


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def active_holding_rows() -> list[dict[str, Any]]:
    data = load_json(HOLDINGS, {"holdings": []})
    return [
        h for h in data.get("holdings", [])
        if isinstance(h, dict) and h.get("active", True) and h.get("symbol")
    ]


def active_holdings() -> set[str]:
    return {str(h.get("symbol", "")).upper() for h in active_holding_rows()}


def focus_positions_config() -> dict[str, Any]:
    return load_json(FOCUS_POSITIONS, {"tickers": [], "alert_focus": {}})


def focus_positions() -> set[str]:
    data = focus_positions_config()
    return {str(t).upper() for t in data.get("tickers", []) if str(t).strip()}


def focus_alert_enabled(key: str, default: bool = False) -> bool:
    data = focus_positions_config()
    alert_focus = data.get("alert_focus") if isinstance(data, dict) else {}
    if not isinstance(alert_focus, dict):
        return default
    value = alert_focus.get(key, default)
    return bool(value)


def recent_test_holdings(max_age_hours: int = 72) -> set[str]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
    out: set[str] = set()
    for h in active_holding_rows():
        raw = h.get("added_at") or h.get("updated_at")
        try:
            ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except Exception:
            continue
        if ts >= cutoff:
            out.add(str(h.get("symbol", "")).upper())
    return out | focus_positions()


def watchlist() -> set[str]:
    data = load_json(WATCHLIST, {"tickers": []})
    return {str(t).upper() for t in data.get("tickers", []) if str(t).strip()}


def finviz_front_funnel(limit: int = 25) -> list[str]:
    try:
        from scripts.finviz_discovery import discover
        data = discover(limit=limit, pages=2, min_cache_age_seconds=1800, force=False)
        return [str(t).upper() for t in data.get("tickers", []) if str(t).strip()]
    except Exception:
        return []


def universe() -> list[str]:
    cfg = load_json(CONFIG, {})
    base = [str(t).upper() for t in cfg.get("tickers", []) if str(t).strip()]
    dynamic = finviz_front_funnel(int(cfg.get("finviz_front_funnel_limit", 25)))
    # Priority order: existing watchlist for maintenance, Finviz movers for discovery,
    # curated liquid/high-momentum names for stability.
    ordered: list[str] = []
    for source in (sorted(watchlist()), dynamic, base):
        for sym in source:
            if sym and sym not in ordered:
                ordered.append(sym)
    limit = int(cfg.get("max_symbols_per_scan", 55))
    return ordered[:limit]


def n(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def entry_score(symbol: str) -> dict[str, Any]:
    return evaluate_live_candidate(symbol)


def exit_score(symbol: str) -> dict[str, Any]:
    row = evaluate_live_candidate(symbol)
    reasons: list[str] = []
    score = 0.0
    category = row.get("final_candidate_category")
    price = row.get("price") or {}
    rs = row.get("relative_strength") or {}
    latest_close = price.get("latest_close") or 0.0
    ma50 = price.get("ma50") or 0.0
    if category == "BAD_LIQUIDITY_AVOID":
        score += 80
        reasons.append("bad liquidity avoid")
    elif row.get("true_low_quality_flag") or category == "LOW_QUALITY_AVOID_CONFIRMED":
        score += 70
        reasons.append("confirmed structural weakness")
    elif category == "FAILED_BREAKOUT_AVOID" and price.get("recent_close_above_prebreakout_pivot"):
        score += 30
        reasons.append("confirmed failed breakout")
    elif category == "ROLLOVER_RISK":
        score += 20
        reasons.append("rollover risk")
    if price.get("trend_state") != "BULLISH":
        score += 10
        reasons.append("lost 20-day trend")
    if ma50 and latest_close < ma50:
        score += 20
        reasons.append("lost 50-day support")
    if rs.get("relative_strength_state") == "WEAK":
        score += 15
        reasons.append("relative strength weak")
    if rs.get("rs_trend_direction") == "WEAKENING":
        score += 10
        reasons.append("relative strength weakening")
    if (row.get("rollover_penalty") or 0) >= 30:
        score += 10
        reasons.append("trend quality weakening")
    if (row.get("failed_breakout_penalty") or 0) >= 25 and price.get("recent_close_above_prebreakout_pivot"):
        score += 10
        reasons.append("failed breakout behavior")
    if (row.get("event_risk_penalty") or 0) >= 25:
        score += 5
        reasons.append("hostile regime / event backdrop")
    confidence = round(max(0, min(100, score)), 1)
    return {
        "ticker": symbol,
        "confidence": confidence,
        "status": "STRONG_EXIT_SIGNAL" if confidence >= 70 else "NO_STRONG_EXIT",
        "reasons": reasons[:4] or ["no strong exit signal"],
        "price": price,
        "relative_strength": row.get("relative_strength") or {},
        "final_candidate_category": category,
    }


def ranked_candidates() -> list[dict[str, Any]]:
    held = active_holdings()
    rows = [entry_score(sym) for sym in universe() if sym not in held]
    rows.sort(key=lambda r: (CATEGORY_ORDER.get(str(r.get("final_candidate_category")), -1), n(r.get("final_score")), r.get("ticker", "")), reverse=True)
    return rows


def holding_entry_reviews() -> list[dict[str, Any]]:
    rows = [entry_score(sym) for sym in sorted(active_holdings())]
    for r in rows:
        category = r.get("final_candidate_category")
        if category == "GOOD_ENTRY_CANDIDATE":
            r["holding_thesis"] = "ENTRY_THESIS_INTACT"
        elif category in {"GOOD_STOCK_WATCH_PULLBACK", "BREAKOUT_CONFIRMATION_PENDING", "GREAT_STOCK_BAD_ENTRY", "CATALYST_HOLD", "SPECULATIVE_STARTER"}:
            r["holding_thesis"] = "ENTRY_THESIS_WEAKENING"
        else:
            r["holding_thesis"] = "ENTRY_THESIS_BROKEN"
    return rows


def holding_exits() -> list[dict[str, Any]]:
    rows = [exit_score(sym) for sym in sorted(active_holdings())]
    return [r for r in rows if r.get("status") == "STRONG_EXIT_SIGNAL"]


def format_morning() -> str:
    cfg = load_json(CONFIG, {})
    ranked = ranked_candidates()
    threshold = n(cfg.get("strong_entry_threshold", 70))
    strong_threshold = n(cfg.get("escalate_entry_threshold", 75), 75)
    allowed = {"GOOD_ENTRY_CANDIDATE", "BREAKOUT_CONFIRMATION_PENDING", "GOOD_STOCK_WATCH_PULLBACK", "GREAT_STOCK_BAD_ENTRY", "CATALYST_HOLD", "QUALITY_UNKNOWN_MOMENTUM_OK", "SPECULATIVE_STARTER", "SPECULATIVE_MOMENTUM_HIGH_RISK"}
    top = [r for r in ranked if r.get("final_candidate_category") in allowed and n(r.get("final_score")) >= threshold][:5]
    append_signal_rows(top, source="candidate_radar:morning")
    exits = holding_exits()
    lines = [f"MSA Opening Watch — {datetime.now().strftime('%a %b %-d, %Y')}"]
    section_label = (
        "Professional-grade candidate categories at/after the open:"
        if threshold >= strong_threshold
        else "Professional-grade watch categories at/after the open:"
    )
    none_label = (
        "- No GOOD_ENTRY_CANDIDATE or watch-worthy pullback/breakout setups cleared the threshold."
    )
    lines.append(section_label)
    if not top:
        lines.append(none_label)
    for i, row in enumerate(top, 1):
        reasons = "; ".join(row.get("reasons") or ["needs manual review"])
        cautions = "; ".join(row.get("cautions") or [])
        price = row.get("price") or {}
        chg = price.get("daily_change")
        chg_pct = price.get("daily_change_pct")
        if chg is None or chg_pct is None:
            change_text = "change unavailable"
        else:
            change_text = f"day {chg:+.2f} / {chg_pct:+.2f}%"
        line = (
            f"{i}. {row['ticker']} — {row['final_candidate_category']} ({row['final_score']}%): "
            f"{reasons}. {change_text}. Watch action: {row.get('suggested_watch_action')}"
        )
        if row.get("price", {}).get("volume_confirmation_state") == "PENDING":
            line += ". Volume confirmation pending; early-session partial volume not penalized"
        if cautions:
            line += f". Caution: {cautions}"
        lines.append(line)
    qualifier = "Candidate categories" if threshold >= strong_threshold else "Watch categories"
    lines.append(f"{qualifier} meeting >= {int(threshold)}% final score: {len(top)}.")
    if len(top) < 5:
        lines.append("Below-threshold or avoid-category names omitted to keep the list decision-useful.")
    lines.append("")
    lines.append("Current holdings:")
    if exits:
        for r in exits:
            lines.append(f"- {r['ticker']} — STRONG EXIT SIGNAL {r['confidence']}%: {'; '.join(r.get('reasons') or [])}")
    else:
        lines.append("- No strong exit signals detected.")
    lines.append("")
    lines.append("Observe-only. No auto-trades; use this as a shortlist for manual review.")
    return "\n".join(lines)


def format_intraday(mark: bool = False, audience: str = "manager") -> str:
    cfg = load_json(CONFIG, {})
    threshold = n(cfg.get("escalate_entry_threshold", 75), 75)
    remove_threshold = n(cfg.get("remove_watch_threshold", 45), 45)
    wl = watchlist()
    top = ranked_candidates()
    add = [
        r for r in top
        if r["ticker"] not in wl
        and r.get("final_candidate_category") in {"GOOD_ENTRY_CANDIDATE", "BREAKOUT_CONFIRMATION_PENDING", "GOOD_STOCK_WATCH_PULLBACK", "CATALYST_HOLD", "QUALITY_UNKNOWN_MOMENTUM_OK", "SPECULATIVE_STARTER", "SPECULATIVE_MOMENTUM_HIGH_RISK"}
        and n(r.get("final_score")) >= threshold
    ][:5]
    append_signal_rows(add, source="candidate_radar:intraday")
    weaken = [
        r for r in top
        if r["ticker"] in wl and (
            r.get("final_candidate_category") in {"ROLLOVER_RISK", "FAILED_BREAKOUT_AVOID", "LOW_QUALITY_AVOID_CONFIRMED", "BAD_LIQUIDITY_AVOID", "MOMENTUM_EXTENDED_DO_NOT_CHASE", "HOSTILE_REGIME_REVIEW", "INCOMPLETE_DATA_REVIEW", "REVIEW_NOT_AVOID", "SPECULATIVE_MOMENTUM_HIGH_RISK"}
            or n(r.get("final_score")) < remove_threshold
        )
    ]
    exits = holding_exits()
    # Avoid turning old long-term holdings into noisy entry-thesis alerts. For
    # holdings, Sam wants only strong exits; entry-thesis monitoring is useful
    # only for newly bought/test positions from the candidate pipeline.
    recent_tests = recent_test_holdings()
    focus = focus_positions()
    allow_broken = focus_alert_enabled("entry_thesis_broken", default=True)
    allow_weakening = focus_alert_enabled("entry_thesis_weakening", default=False)
    thesis_reviews = [
        r for r in holding_entry_reviews()
        if r.get("ticker") in recent_tests and (
            (allow_broken and r.get("holding_thesis") == "ENTRY_THESIS_BROKEN")
            or (
                allow_weakening
                and r.get("ticker") in focus
                and r.get("holding_thesis") == "ENTRY_THESIS_WEAKENING"
            )
        )
    ]

    state = load_json(STATE, {"notices": {}})
    messages: list[str] = []
    ts = now_iso()

    prior_add_streaks = state.get("add_streaks", {}) if isinstance(state.get("add_streaks"), dict) else {}
    add_streaks: dict[str, dict[str, Any]] = {}
    for r in add:
        ticker = r["ticker"]
        prior = prior_add_streaks.get(ticker, {}) if isinstance(prior_add_streaks.get(ticker), dict) else {}
        count = int(prior.get("count", 0)) + 1
        add_streaks[ticker] = {"count": count, "confidence": r["confidence"], "last_seen_at": ts}

    fresh_adds = []
    for r in add:
        streak = int(add_streaks.get(r["ticker"], {}).get("count", 0))
        if streak < 2:
            continue
        key = f"add:{r['ticker']}:{int(n(r.get('confidence')))}"
        if key not in state.get("notices", {}):
            fresh_adds.append(r)
            if mark:
                state.setdefault("notices", {})[key] = {
                    "notified_at": ts,
                    "ticker": r["ticker"],
                    "confidence": r["confidence"],
                    "streak": streak,
                }
    if fresh_adds and audience == "manager":
        lines = ["MSA → Tori internal review: possible watchlist adds"]
        for r in fresh_adds:
            streak = int(add_streaks.get(r["ticker"], {}).get("count", 0))
            lines.append(f"- {r['ticker']} — {r['final_candidate_category']} at {r['final_score']}% after {streak} qualifying checks: {'; '.join(r.get('reasons') or [])}")
        lines.append("Internal only: no alert to Sam unless Tori decides it affects entry decision quality.")
        messages.append("\n".join(lines))

    fresh_removes = []
    for r in weaken:
        key = f"remove:{r['ticker']}:{int(n(r.get('confidence')))}"
        if key not in state.get("notices", {}):
            fresh_removes.append(r)
            if mark:
                state.setdefault("notices", {})[key] = {"notified_at": ts, "ticker": r["ticker"], "confidence": r["confidence"]}
    if fresh_removes and audience == "manager":
        lines = ["MSA → Tori internal review: watchlist signals weakened"]
        for r in fresh_removes:
            lines.append(f"- {r['ticker']} — now {r['final_score']}% ({r['final_candidate_category']}): {'; '.join(r.get('cautions') or ['signal below keep threshold'])}")
        lines.append("Internal only: no alert to Sam unless Tori decides it affects entry/watchlist decision quality.")
        messages.append("\n".join(lines))

    if exits:
        lines = ["MSA Telegram alert: strong holding exit signal(s)"]
        for r in exits:
            lines.append(f"- {r['ticker']} — {r['confidence']}%: {'; '.join(r.get('reasons') or [])}")
        messages.append("\n".join(lines))

    fresh_thesis_reviews = []
    for r in thesis_reviews:
        # Focused thesis alerts are useful when a position first degrades, but
        # noisy if repeated every live cycle with the same state. Re-alert only
        # when the thesis bucket changes (e.g. weakening -> broken); strong exit
        # signals are handled separately above.
        key = f"thesis:{r['ticker']}:{r.get('holding_thesis')}"
        if key not in state.get("notices", {}):
            fresh_thesis_reviews.append(r)
            if mark:
                state.setdefault("notices", {})[key] = {
                    "notified_at": ts,
                    "ticker": r["ticker"],
                    "confidence": r["confidence"],
                    "holding_thesis": r.get("holding_thesis"),
                }
    if fresh_thesis_reviews:
        lines = ["MSA Telegram alert: focused position thesis watch"]
        for r in fresh_thesis_reviews:
            reason = '; '.join((r.get('cautions') or r.get('reasons') or ['entry thesis below threshold'])[:3])
            lines.append(f"- {r['ticker']} — entry category {r.get('final_candidate_category')} at {r['final_score']}%: {reason}")
        lines.append("No holding change was made. Review only; not an auto-sell instruction.")
        messages.append("\n".join(lines))

    state["last_checked_at"] = ts
    state["last_top5"] = [{k: r[k] for k in ("ticker", "final_score", "final_candidate_category") if k in r} for r in top[:5]]
    state["last_holding_entry_reviews"] = [{k: r[k] for k in ("ticker", "final_score", "final_candidate_category", "holding_thesis") if k in r} for r in holding_entry_reviews()]
    state["last_watchlist"] = sorted(wl)
    state["add_streaks"] = add_streaks
    if mark:
        write_json(STATE, state)
    return "\n\n---\n\n".join(messages)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="MSA smart candidate radar")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("morning")
    intraday = sub.add_parser("intraday")
    intraday.add_argument("--mark-sent", action="store_true")
    intraday.add_argument("--audience", choices=["manager", "user"], default="manager", help="manager emits internal MSA→Tori review items; user emits only Tori→Sam decision alerts")
    sub.add_parser("json")
    args = p.parse_args(argv)
    if args.cmd == "morning":
        print(format_morning())
    elif args.cmd == "intraday":
        out = format_intraday(mark=bool(args.mark_sent), audience=args.audience)
        if out:
            print(out)
    elif args.cmd == "json":
        top = ranked_candidates()
        append_signal_rows(top, source="candidate_radar:json")
        print(json.dumps({"generated_at": now_iso(), "top": top, "holding_entry_reviews": holding_entry_reviews(), "holding_exits": holding_exits()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
