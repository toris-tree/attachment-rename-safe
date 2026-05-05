from __future__ import annotations

import subprocess
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]


def run_monitor() -> str:
    p = subprocess.run(
        ["python3", "cli/monitor_holdings.py"],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if p.returncode != 0:
        raise SystemExit(p.stderr or p.stdout)
    return p.stdout.strip()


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
    now = datetime.now(ZoneInfo("America/New_York"))
    body = run_monitor()
    print(f"Good morning — premarket holdings brief for {now:%a %b %-d, %Y} at 8:30 AM ET")
    print("Basis: latest completed trading session / previous close, not same-day intraday action.")
    print()
    print(body or "No active holdings tracked.")
    print()
    print(run_extreme_golden_block())
    print()
    print("Observe-only. Not financial advice.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
