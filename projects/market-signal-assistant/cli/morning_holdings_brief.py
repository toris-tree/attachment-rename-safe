from __future__ import annotations

import subprocess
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


def main() -> int:
    now = datetime.now(ZoneInfo("America/New_York"))
    body = run_monitor()
    print(f"Good morning — premarket holdings brief for {now:%a %b %-d, %Y} at 8:30 AM ET")
    print("Basis: latest completed trading session / previous close, not same-day intraday action.")
    print()
    print(body or "No active holdings tracked.")
    print()
    print("Observe-only. Not financial advice.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
