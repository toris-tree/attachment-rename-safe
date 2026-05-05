from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOLDINGS = ROOT / "holdings" / "holdings.json"
WATCHLIST = ROOT / "config" / "watchlist.json"

def clean_ticker(s: str) -> str:
    s = re.sub(r"[^A-Z0-9.\-]", "", s.upper().strip())
    if not s:
        raise SystemExit("missing ticker")
    return s

def load() -> dict:
    if not HOLDINGS.exists():
        return {"holdings": []}
    return json.loads(HOLDINGS.read_text())

def save(data: dict) -> None:
    HOLDINGS.parent.mkdir(exist_ok=True)
    HOLDINGS.write_text(json.dumps(data, indent=2) + "\n")

def remove_from_watchlist(ticker: str) -> bool:
    if not WATCHLIST.exists():
        return False
    data = json.loads(WATCHLIST.read_text())
    before = [clean_ticker(x) for x in data.get("tickers", [])]
    after = [x for x in before if x != ticker]
    if after == before:
        return False
    data["tickers"] = after
    WATCHLIST.write_text(json.dumps(data, indent=2) + "\n")
    return True

def add(ticker: str) -> None:
    data = load()
    ticker = clean_ticker(ticker)
    now = datetime.now(timezone.utc).isoformat()

    for h in data["holdings"]:
        if h["symbol"] == ticker:
            h["active"] = True
            h["updated_at"] = now
            save(data)
            moved = remove_from_watchlist(ticker)
            print(f"{ticker}: already tracked; marked active" + ("; removed from watchlist" if moved else ""))
            return

    data["holdings"].append({
        "symbol": ticker,
        "active": True,
        "added_at": now,
        "updated_at": now,
        "source": "manual"
    })
    save(data)
    moved = remove_from_watchlist(ticker)
    print(f"{ticker}: added to holdings monitor" + ("; removed from watchlist" if moved else ""))

def remove(ticker: str) -> None:
    data = load()
    ticker = clean_ticker(ticker)

    found = False
    for h in data["holdings"]:
        if h["symbol"] == ticker:
            h["active"] = False
            h["updated_at"] = datetime.now(timezone.utc).isoformat()
            found = True

    save(data)
    print(f"{ticker}: {'deactivated' if found else 'not found'}")

def list_holdings() -> None:
    data = load()
    active = [h["symbol"] for h in data["holdings"] if h.get("active", True)]
    print("\n".join(active) if active else "no active holdings")

def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python3 cli/holdings.py add|remove|list [ticker]")
        return 2

    cmd = sys.argv[1]
    if cmd == "add" and len(sys.argv) >= 3:
        add(sys.argv[2])
    elif cmd == "remove" and len(sys.argv) >= 3:
        remove(sys.argv[2])
    elif cmd == "list":
        list_holdings()
    else:
        print("usage: python3 cli/holdings.py add|remove|list [ticker]")
        return 2
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
