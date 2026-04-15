#!/usr/bin/env python3
from __future__ import annotations

import argparse, datetime as dt, json, os, subprocess, sys

def sh(cmd: list[str]) -> str:
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or f"Command failed: {' '.join(cmd)}")
    return p.stdout.strip()

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("id", help="Headline id like H3")
    args = ap.parse_args()

    state_path = "/home/tori/.openclaw/workspace/state/market_links.json"
    if not os.path.exists(state_path):
        raise SystemExit("No state file yet. Wait for next briefing or run market_briefing.py first.")

    state = json.load(open(state_path, "r", encoding="utf-8"))
    generated = dt.datetime.fromisoformat(state["generatedAt"])
    if dt.datetime.now(dt.timezone.utc) - generated > dt.timedelta(hours=24):
        raise SystemExit("State is older than 24h. Wait for next briefing.")

    item = state["items"].get(args.id)
    if not item:
        raise SystemExit(f"Unknown id: {args.id}")

    target = state["target"]
    msg = f"{args.id} link: {item['link']}"
    sh(["openclaw","message","send","--channel","telegram","--target",str(target),"--message",msg])
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
