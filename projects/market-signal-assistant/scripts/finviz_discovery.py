#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "data" / "candidate-radar" / "finviz_discovery.json"
BASE = "https://finviz.com/screener.ashx"
# Free/public front-of-funnel: common stocks, liquid, >$5, positive daily move,
# above 20SMA, sorted by relative volume. MSA does final scoring after this.
FILTERS = "ind_stocksonly,sh_avgvol_o1000,sh_price_o5,ta_perf_dup,ta_sma20_pa"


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


def fetch_page(start: int = 1) -> str:
    url = f"{BASE}?v=111&f={FILTERS}&ft=4&o=-relativevolume&r={start}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; MSA observe-only discovery; +local)",
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "ignore")


def parse_tickers(html: str) -> list[str]:
    found = re.findall(r'href="quote\?t=([A-Z.]+)&', html)
    out: list[str] = []
    for t in found:
        t = t.upper().strip(".")
        if not t or t in out:
            continue
        if len(t) > 5:  # skip odd/non-common symbols
            continue
        out.append(t)
    return out


def discover(limit: int = 40, pages: int = 2, min_cache_age_seconds: int = 1800, force: bool = False) -> dict[str, Any]:
    state = load_json(STATE, {})
    now = int(time.time())
    if not force and state.get("tickers") and now - int(state.get("fetched_epoch", 0)) < min_cache_age_seconds:
        state["cached"] = True
        return state

    tickers: list[str] = []
    errors: list[str] = []
    for page in range(pages):
        start = page * 20 + 1
        try:
            for t in parse_tickers(fetch_page(start)):
                if t not in tickers:
                    tickers.append(t)
                    if len(tickers) >= limit:
                        break
        except Exception as exc:
            errors.append(f"page {start}: {type(exc).__name__}: {exc}")
        if len(tickers) >= limit:
            break

    payload = {
        "source": "finviz_public_screener",
        "filters": FILTERS,
        "sort": "relativevolume_desc",
        "fetched_epoch": now,
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "cached": False,
        "tickers": tickers[:limit],
        "errors": errors,
        "research_only": True,
    }
    write_json(STATE, payload)
    return payload


def main() -> int:
    p = argparse.ArgumentParser(description="Finviz public screener discovery for MSA")
    p.add_argument("--limit", type=int, default=40)
    p.add_argument("--pages", type=int, default=2)
    p.add_argument("--force", action="store_true")
    args = p.parse_args()
    print(json.dumps(discover(limit=args.limit, pages=args.pages, force=args.force), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
