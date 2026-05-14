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

from live.price_context import compute_price_context
from live.sector_context import compute_sector_context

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
    p = compute_price_context(symbol).to_dict()
    rs = compute_sector_context(symbol, "QQQ")
    reasons: list[str] = []
    cautions: list[str] = []
    score = 0.0

    if not p.get("has_data"):
        return {
            "ticker": symbol,
            "confidence": 0,
            "status": "NO_DATA",
            "reasons": ["no price/volume data"],
            "cautions": [],
            "price": p,
            "relative_strength": rs,
        }

    if p.get("trend_state") == "BULLISH":
        score += 28
        reasons.append("above 20-day trend")
    else:
        cautions.append("not above 20-day trend")

    ma50 = p.get("ma50")
    close = p.get("latest_close")
    if isinstance(ma50, (int, float)) and isinstance(close, (int, float)) and close > ma50:
        score += 12
        reasons.append("above 50-day trend")

    vz = p.get("volume_zscore")
    rvol = p.get("rvol")
    if isinstance(vz, (int, float)):
        if vz >= 3:
            score += 25
            reasons.append(f"extreme volume z={vz}")
        elif vz >= 2:
            score += 19
            reasons.append(f"strong volume z={vz}")
        elif vz >= 1:
            score += 11
            reasons.append(f"notable volume z={vz}")
        else:
            cautions.append("volume not yet confirming")
    if isinstance(rvol, (int, float)) and rvol >= 1.3:
        score += min(10, (rvol - 1.0) * 8)
        reasons.append(f"relative volume {rvol}x")

    rs_state = rs.get("relative_strength_state")
    if rs_state == "STRONG":
        score += 18
        reasons.append(f"20d relative strength +{rs.get('rs_20d')} vs QQQ")
    elif rs_state == "NEUTRAL":
        score += 6
    elif rs_state == "WEAK":
        score -= 10
        cautions.append(f"weak relative strength {rs.get('rs_20d')} vs QQQ")

    dist = p.get("distance_from_ma20_atr")
    if isinstance(dist, (int, float)):
        if 0 <= dist <= 1.5:
            score += 10
            reasons.append("not overextended from 20-day")
        elif 1.5 < dist <= 2.5:
            score -= 5
            cautions.append("extended; watch entry quality")
        elif dist > 2.5:
            score -= 20
            cautions.append("overextended; chase risk")

    raw_score = round(max(0, min(100, score)), 1)
    vz_ok = isinstance(p.get("volume_zscore"), (int, float)) and p.get("volume_zscore") >= 3
    rs_ok = rs.get("relative_strength_state") == "STRONG"
    trend_ok = p.get("trend_state") == "BULLISH"
    dist = p.get("distance_from_ma20_atr")
    not_exhausted = not (isinstance(dist, (int, float)) and dist > 2.5)
    strong_entry_ready = bool(trend_ok and vz_ok and rs_ok and not_exhausted)

    # Confidence here is for the radar/watchlist only. "Golden" is reserved for
    # separately confirmed actionable setups from the stricter engine, so this
    # report must never label a name as golden on its own.
    confidence = raw_score
    if not strong_entry_ready:
        cap = 74.0
        if not rs_ok:
            cap = min(cap, 69.0)
        if not vz_ok:
            cap = min(cap, 64.0)
        if not not_exhausted:
            cap = min(cap, 67.0)
        confidence = min(confidence, cap)

    confidence = round(max(0, min(100, confidence)), 1)
    if confidence >= 85:
        status = "HIGH_MOMENTUM_WATCH"
    elif confidence >= 75:
        status = "STRONG_ENTRY_CANDIDATE"
    elif confidence >= 70:
        status = "ENTRY_WATCH"
    elif confidence >= 55:
        status = "DEVELOPING"
    else:
        status = "WEAK_OR_NO_ENTRY"

    return {
        "ticker": symbol,
        "confidence": confidence,
        "raw_score": raw_score,
        "strong_entry_ready": strong_entry_ready,
        "status": status,
        "reasons": reasons[:4],
        "cautions": cautions[:3],
        "price": p,
        "relative_strength": rs,
    }


def exit_score(symbol: str) -> dict[str, Any]:
    p = compute_price_context(symbol).to_dict()
    rs = compute_sector_context(symbol, "QQQ")
    reasons: list[str] = []
    score = 0.0
    if not p.get("has_data"):
        return {"ticker": symbol, "confidence": 0, "status": "NO_DATA", "reasons": ["no price/volume data"]}
    if p.get("trend_state") != "BULLISH":
        score += 35
        reasons.append("lost 20-day trend")
    ma50 = p.get("ma50")
    close = p.get("latest_close")
    if isinstance(ma50, (int, float)) and isinstance(close, (int, float)) and close < ma50:
        score += 25
        reasons.append("below 50-day trend")
    if rs.get("relative_strength_state") == "WEAK":
        score += 20
        reasons.append(f"weak 20d relative strength {rs.get('rs_20d')} vs QQQ")
    vz = p.get("volume_zscore")
    # High volume is bearish only when paired with trend damage. Bullish high
    # volume in an intact uptrend should support the entry thesis, not inflate
    # exit risk.
    if isinstance(vz, (int, float)) and vz >= 2 and score >= 35:
        score += 20
        reasons.append(f"high-volume weakness z={vz}")
    confidence = round(max(0, min(100, score)), 1)
    return {
        "ticker": symbol,
        "confidence": confidence,
        "status": "STRONG_EXIT_SIGNAL" if confidence >= 70 else "NO_STRONG_EXIT",
        "reasons": reasons[:4],
        "price": p,
        "relative_strength": rs,
    }


def ranked_candidates() -> list[dict[str, Any]]:
    held = active_holdings()
    rows = [entry_score(sym) for sym in universe() if sym not in held]
    rows.sort(key=lambda r: (n(r.get("confidence")), r.get("ticker", "")), reverse=True)
    return rows


def holding_entry_reviews() -> list[dict[str, Any]]:
    rows = [entry_score(sym) for sym in sorted(active_holdings())]
    for r in rows:
        conf = n(r.get("confidence"))
        if conf >= 70:
            r["holding_thesis"] = "ENTRY_THESIS_INTACT"
        elif conf >= 55:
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
    top = [r for r in ranked if n(r.get("confidence")) >= threshold][:5]
    exits = holding_exits()
    lines = [f"MSA Opening Watch — {datetime.now().strftime('%a %b %-d, %Y')}"]
    section_label = (
        "Strong entry candidates to watch at/after the open:"
        if threshold >= strong_threshold
        else "Entry watch candidates to monitor at/after the open:"
    )
    none_label = (
        "- No strong entry candidates right now."
        if threshold >= strong_threshold
        else "- No entry watch candidates cleared the morning watch threshold."
    )
    lines.append(section_label)
    if not top:
        lines.append(none_label)
    for i, row in enumerate(top, 1):
        reasons = "; ".join(row.get("reasons") or ["ranking only; needs confirmation"])
        cautions = "; ".join(row.get("cautions") or [])
        line = f"{i}. {row['ticker']} — confidence {row['confidence']}% ({row['status']}): {reasons}"
        if row.get("raw_score") != row.get("confidence"):
            line += f". Raw momentum {row.get('raw_score')}%, capped below actionable-golden confirmation"
        if cautions:
            line += f". Caution: {cautions}"
        lines.append(line)
    qualifier = "Strong candidates" if threshold >= strong_threshold else "Watch candidates"
    lines.append(f"{qualifier} meeting >= {int(threshold)}% confidence: {len(top)}.")
    if len(top) < 5:
        lines.append("Below-threshold movers omitted to keep the list decision-useful.")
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
    add = [r for r in top if r["ticker"] not in wl and n(r.get("confidence")) >= threshold][:5]
    weaken = [r for r in top if r["ticker"] in wl and n(r.get("confidence")) < remove_threshold]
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
            lines.append(f"- {r['ticker']} — {r['confidence']}% after {streak} qualifying checks: {'; '.join(r.get('reasons') or [])}")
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
            lines.append(f"- {r['ticker']} — now {r['confidence']}% ({r['status']}): {'; '.join(r.get('cautions') or ['signal below keep threshold'])}")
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
            lines.append(f"- {r['ticker']} — entry confidence now {r['confidence']}%: {reason}")
        lines.append("No holding change was made. Review only; not an auto-sell instruction.")
        messages.append("\n".join(lines))

    state["last_checked_at"] = ts
    state["last_top5"] = [{k: r[k] for k in ("ticker", "confidence", "status") if k in r} for r in top[:5]]
    state["last_holding_entry_reviews"] = [{k: r[k] for k in ("ticker", "confidence", "status", "holding_thesis") if k in r} for r in holding_entry_reviews()]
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
        print(json.dumps({"generated_at": now_iso(), "top": ranked_candidates(), "holding_entry_reviews": holding_entry_reviews(), "holding_exits": holding_exits()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
