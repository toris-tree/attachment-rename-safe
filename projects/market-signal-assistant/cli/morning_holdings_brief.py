from __future__ import annotations

import importlib.util
import subprocess
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "config" / "watchlist.json"
HOLDINGS = ROOT / "holdings" / "holdings.json"


def freshness_header(rows: list[dict]) -> str:
    observed = sorted(str(r.get("observed_at") or "") for r in rows if isinstance(r, dict) and r.get("observed_at"))
    latest = observed[-1] if observed else "unknown"
    stale = "fresh" if observed else "stale-blocked"
    return "\n".join([
        "Freshness contract:",
        f"- Observed/scanned timestamp: {latest}",
        f"- Price freshness status: {'fresh' if observed else 'missing'}",
        "- News freshness status: context-dependent",
        "- SEC freshness status: context-dependent",
        f"- Verdict: {stale}",
        "",
    ])


def refresh_before_brief() -> list[dict]:
    policy = load_json(ROOT / "config" / "alert_policy.json", {})
    if not bool(policy.get("refresh_before_morning_brief", True)):
        return
    p = subprocess.run(
        ["python3", "live/cli.py", "scan"],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if p.returncode != 0:
        raise SystemExit("Morning brief blocked: fresh market scan failed; refusing to send stale data.\n" + (p.stderr or p.stdout))
    try:
        rows = json.loads(p.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Morning brief blocked: fresh market scan returned invalid JSON; refusing to send stale data. {exc}")
    return rows if isinstance(rows, list) else []


def run_monitor() -> str:
    p = subprocess.run(
        ["python3", "cli/monitor_holdings.py", "--latest-usable", "--max-age-hours", "96"],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if p.returncode != 0:
        raise SystemExit(p.stderr or p.stdout)
    return p.stdout.strip()


def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def active_holdings() -> set[str]:
    data = load_json(HOLDINGS, {"holdings": []})
    return {
        str(h.get("symbol", "")).upper()
        for h in data.get("holdings", [])
        if isinstance(h, dict) and h.get("active", True) and h.get("symbol")
    }


def watchlist_not_held() -> list[str]:
    data = load_json(WATCHLIST, {"tickers": []})
    held = active_holdings()
    return [str(t).upper() for t in data.get("tickers", []) if str(t).strip() and str(t).upper() not in held]


def run_watchlist_block() -> str:
    tickers = watchlist_not_held()
    lines = ["Watchlist not held:"]
    if not tickers:
        return "Watchlist not held:\n- None."
    spec = importlib.util.spec_from_file_location("monitor_holdings", ROOT / "cli" / "monitor_holdings.py")
    if spec is None or spec.loader is None:
        lines.extend(f"- {t}: latest completed-session snapshot unavailable" for t in tickers)
        return "\n".join(lines)
    monitor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(monitor)
    by_symbol = monitor.latest_usable_snapshots(tickers, max_age_hours=96)
    for ticker in tickers:
        row = by_symbol.get(ticker)
        if not row:
            lines.append(f"- {ticker}: no current scan row")
            continue
        sv = row.get("state_vector", {}) if isinstance(row.get("state_vector"), dict) else {}
        lines.append(
            f"- {ticker}: {row.get('signal_state', row.get('final_state'))} ({row.get('final_state')}) | "
            f"Market: {sv.get('regime_state')} | Execution: {sv.get('execution_state')} | "
            f"Confidence: {sv.get('signal_confidence', sv.get('confidence'))} | "
            f"Snapshot: {row.get('observed_at')}"
        )
    return "\n".join(lines)


def run_extreme_golden_block() -> str:
    p = subprocess.run(
        ["python3", "scripts/extreme_golden_list.py", "morning-brief"],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if p.returncode != 0:
        return "Extreme Golden: unavailable (brief generator failed)."
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError:
        return "Extreme Golden: unavailable (brief generator returned invalid JSON)."

    sections = data.get("sections", {}) if isinstance(data, dict) else {}
    candidates = sections.get("extreme_golden_candidates_not_owned") or []
    changes = sections.get("changes_since_yesterday") or []

    lines = ["Extreme Golden candidates not owned:"]
    if not candidates:
        lines.append("- None currently open.")
    for c in candidates[:5]:
        hold = c.get("hold_window", {}) if isinstance(c.get("hold_window"), dict) else {}
        thesis = c.get("thesis", {}) if isinstance(c.get("thesis"), dict) else {}
        lines.append(
            f"- {c.get('ticker')}: confidence {c.get('confidence')}; "
            f"approx hold {hold.get('base_days', '?')} days "
            f"({hold.get('min_days', '?')}-{hold.get('max_days', '?')}); "
            f"why: {thesis.get('base_case', 'review evidence')}; "
            f"invalidation: {thesis.get('invalidation_condition', 'review watch')}"
        )
    if len(candidates) > 5:
        lines.append(f"- Plus {len(candidates) - 5} more candidate(s) in data/extreme-golden/.")

    lines.append("Status changes:")
    if not changes:
        lines.append("- None recorded in Extreme Golden state.")
    else:
        for change in changes[:5]:
            lines.append(f"- {change}")
    return "\n".join(lines)


def main() -> int:
    # New morning contract: useful discovery first. The old holdings/watchlist
    # dump was too noisy; Sam only wants strong opening candidates and strong
    # holding exit signals.
    rows = refresh_before_brief()
    p = subprocess.run(
        ["python3", "scripts/candidate_radar.py", "morning"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=180,
    )
    if p.returncode != 0:
        raise SystemExit(p.stderr or p.stdout or "Morning candidate radar failed")
    print((freshness_header(rows) + (p.stdout or "").strip()).strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
