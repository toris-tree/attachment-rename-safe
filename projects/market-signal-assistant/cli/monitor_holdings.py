from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOLDINGS = ROOT / "holdings" / "holdings.json"

def run_scan() -> list[dict]:
    p = subprocess.run(
        ["python3", "live/cli.py", "scan"],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if p.returncode != 0:
        raise SystemExit(p.stderr or p.stdout)
    return json.loads(p.stdout)

def load_holdings() -> list[str]:
    if not HOLDINGS.exists():
        return []
    data = json.loads(HOLDINGS.read_text())
    return [h["symbol"] for h in data.get("holdings", []) if h.get("active", True)]

def _num(value, default=0):
    return value if isinstance(value, (int, float)) else default


def sell_review(row: dict) -> dict:
    sv = row.get("state_vector", {})
    reasons = []
    severity = "HOLD"

    final_state = row.get("final_state")
    signal_state = row.get("signal_state", final_state)
    price = sv.get("contexts", {}).get("price", {})
    regime = sv.get("regime_state")
    execution = sv.get("execution_state")
    data_health = sv.get("data_health") or row.get("data_health")

    if signal_state == "DATA_BLOCKED" or final_state == "DATA_BLOCKED" or data_health in {"STALE", "MISSING", "UNKNOWN"}:
        reasons.append("market data is stale or unavailable")
        severity = "DATA_UNAVAILABLE"

    if signal_state == "BLOCKED":
        reasons.append("signal is blocked by hard policy checks")
        severity = "REVIEW"

    if signal_state == "SUPPRESSED":
        reasons.append("valid setup is suppressed by macro/regime/event context")
        severity = "CAUTION"

    if final_state in {"WATCH", "GOLDEN_EXHAUSTED", "GOLDEN_ENTRY_BLOCKED"}:
        reasons.append("signal has weakened")
        severity = "REVIEW"

    if price.get("trend_state") == "BELOW_20MA":
        reasons.append("price broke below short-term trend")
        severity = "REVIEW"

    latest_close = _num(price.get("latest_close"))
    ma20 = _num(price.get("ma20"))
    volume_zscore = _num(price.get("volume_zscore"))
    if latest_close and ma20 and latest_close < ma20 and volume_zscore >= 1.5:
        reasons.append("weakness is happening on elevated volume")
        severity = "EXIT_BIAS"

    if regime in {"RISK_OFF", "PANIC"}:
        reasons.append("market regime has turned risky")
        severity = "EXIT_BIAS"

    if execution in {"LIQUIDITY_MIRAGE", "BLOCKED"}:
        reasons.append("exit/entry quality has degraded")
        if severity == "HOLD":
            severity = "CAUTION"

    if final_state in {"TRIGGERED"} and severity == "HOLD":
        reasons.append("signal is only early-stage now")
        severity = "CAUTION"

    if not reasons:
        reasons.append("no major sell-review warning")

    return {
        "symbol": row["symbol"],
        "status": severity,
        "signal_state": signal_state,
        "final_state": final_state,
        "regime": regime,
        "execution": execution,
        "reasons": reasons,
    }

def human(r: dict) -> str:
    label = {
        "HOLD": "Hold",
        "CAUTION": "Caution",
        "REVIEW": "Risk signal detected",
        "EXIT_BIAS": "Elevated risk signal",
        "DATA_UNAVAILABLE": "Data unavailable",
    }.get(r["status"], r["status"])

    return (
        f"{r['symbol']}: {label}\n"
        f"State: {r['signal_state']} | Market: {r['regime']} | Execution: {r['execution']}\n"
        f"Reason: " + "; ".join(r["reasons"][:3]) + "\n"
        "Observe-only — no action suggested."
    )

def main() -> int:
    holdings = load_holdings()
    if not holdings:
        print("No active holdings tracked.")
        return 0

    rows = run_scan()
    by_symbol = {r.get("symbol"): r for r in rows}

    outputs = []
    for sym in holdings:
        row = by_symbol.get(sym)
        if not row:
            outputs.append(f"{sym}: Not in scan watchlist. Add it to watchlist before monitoring.")
        else:
            outputs.append(human(sell_review(row)))

    print("\n\n".join(outputs))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
