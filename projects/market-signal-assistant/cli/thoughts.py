from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def clean_ticker(s: str) -> str:
    s = s.strip().upper()
    s = re.sub(r"[^A-Z0-9.\-]", "", s)
    if not s:
        raise SystemExit("missing ticker")
    return s


def run_ticker_brief(ticker: str) -> str:
    p = subprocess.run(
        ["python3", "live/cli.py", "ticker", ticker, "--brief"],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if p.returncode != 0:
        raise SystemExit(f"ticker brief failed:\n{p.stderr or p.stdout}")
    return p.stdout.strip()


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python3 cli/thoughts.py <ticker>", file=sys.stderr)
        return 2

    ticker = clean_ticker(sys.argv[1])
    print(run_ticker_brief(ticker))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
