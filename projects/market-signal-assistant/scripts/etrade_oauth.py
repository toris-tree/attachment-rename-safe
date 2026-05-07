#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from live.providers.etrade import finish_oauth, parse_bid_ask, quote, start_oauth  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="E*TRADE read-only quote OAuth helper")
    sub = ap.add_subparsers(dest="cmd", required=True)
    start = sub.add_parser("start", help="create request token and print authorization URL")
    start.add_argument("--env", choices=["prod", "sandbox"], default="prod")
    finish = sub.add_parser("finish", help="exchange verifier for access token")
    finish.add_argument("verifier")
    q = sub.add_parser("quote", help="fetch read-only bid/ask quote")
    q.add_argument("symbols", nargs="+")
    args = ap.parse_args()

    if args.cmd == "start":
        result = start_oauth(args.env)
        print("Open this E*TRADE authorization URL as Sam, approve, then give me the verifier code:")
        print(result["authorize_url"])
        return 0
    if args.cmd == "finish":
        result = finish_oauth(args.verifier)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    if args.cmd == "quote":
        status, body = quote(args.symbols)
        if status >= 400:
            print(f"HTTP {status}")
            print(body[:500])
            return 1
        print(json.dumps(parse_bid_ask(body), indent=2, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
