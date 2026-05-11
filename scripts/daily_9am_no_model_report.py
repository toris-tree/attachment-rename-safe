#!/usr/bin/env python3
"""No-model daily 9AM Signal report.

Preserves the old daily health + priorities behavior without starting an
OpenClaw agent/model turn. It runs the existing healthcheck, extracts a small
priority list from today's memory file with deterministic rules, and sends via
OpenClaw message CLI.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

WORKSPACE = Path(os.environ.get("OPENCLAW_WORKSPACE", "/home/tori/.openclaw/workspace"))
SIGNAL_TARGET = os.environ.get("DAILY_9AM_SIGNAL_TARGET", "+17577530396")
LOG_DIR = WORKSPACE / "runtime" / "local" / "daily-9am-no-model-report"
LOG_PATH = LOG_DIR / "run.log"
STATE_PATH = LOG_DIR / "latest_message.txt"
ETRADE_STATUS_PATH = WORKSPACE / "runtime" / "local" / "market-signal-assistant" / "etrade" / "status.json"

PRIORITY_RE = re.compile(
    r"\b(priority|priorities|todo|to-do|next|follow[- ]?up|urgent|blocked|blocker|fix|verify|review|investigate|recommend|need|needs|should|continue|convert|disable|enabled|error|warning|failed|failure)\b",
    re.IGNORECASE,
)
NOISE_RE = re.compile(r"^(#|```|\s*$|## Codes ran today|[-*]\s*Used OpenClaw cron tool)", re.IGNORECASE)


def run(cmd: list[str], cwd: Path = WORKSPACE, timeout: int = 60) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=str(cwd), text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    return proc.returncode, proc.stdout.strip()


def health_summary() -> str:
    rc, out = run(["bash", str(WORKSPACE / "scripts" / "daily_healthcheck.sh")], timeout=90)
    if rc != 0:
        return f"attention: healthcheck command failed rc={rc}: {out[-500:]}"
    line = out.splitlines()[-1] if out else "Healthcheck produced no output"
    compact = re.sub(r"\s+", " ", line).strip(" -")

    facts: list[str] = []
    if re.search(r"Gateway.*reachable", compact, re.I):
        facts.append("Gateway OK")
    elif re.search(r"Gateway", compact, re.I):
        facts.append("Gateway status present")
    if re.search(r"Signal.*OK", compact, re.I):
        facts.append("Signal OK")
    if re.search(r"Security summary unavailable", compact, re.I):
        facts.append("security summary unavailable")
    if re.search(r"Update.*available", compact, re.I):
        m = re.search(r"Update.*?available.*?(\d{4}\.\d+\.\d+)", compact, re.I)
        facts.append(f"update available {m.group(1)}" if m else "update available")

    status = "healthy"
    if re.search(r"warning|unavailable|unknown|update available", compact, re.I):
        status = "warnings"
    if re.search(r"critical|down|unreachable|failed|error", compact, re.I):
        status = "attention"
    return f"{status}: " + ("; ".join(facts) if facts else compact[:350])


def read_today_memory() -> str:
    path = WORKSPACE / "memory" / f"{datetime.now().date().isoformat()}.md"
    if not path.exists():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def etrade_note() -> str | None:
    if not ETRADE_STATUS_PATH.exists():
        return None
    try:
        status = json.loads(ETRADE_STATUS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None
    state = str(status.get("status") or "").lower()
    if state in {"expired", "missing", "error", "reauth_required"}:
        return f"E*TRADE auth {state}; MSA live bid/ask coverage may need reauth."
    return None


def clean_bullet(line: str) -> str:
    line = re.sub(r"^\s*[-*]\s*", "", line).strip()
    line = re.sub(r"`([^`]{1,120})`", r"\1", line)
    line = re.sub(r"\s+", " ", line)
    return line[:220].rstrip()


def extract_priorities(memory_text: str, max_items: int = 3) -> list[str]:
    # Only read human-level summary bullets, never command-log/code sections.
    summary_bullets: list[str] = []
    in_summary = False
    for raw in memory_text.splitlines():
        heading = raw.strip().lower()
        if heading == "## summary of tasks today":
            in_summary = True
            continue
        if heading.startswith("## ") and heading != "## summary of tasks today":
            in_summary = False
        if not in_summary:
            continue
        stripped = raw.strip()
        if stripped.startswith(("-", "*")) and not NOISE_RE.search(stripped):
            item = clean_bullet(stripped)
            if len(item) >= 12:
                summary_bullets.append(item)

    candidates = [item for item in reversed(summary_bullets) if PRIORITY_RE.search(item)]
    if not candidates:
        candidates = list(reversed(summary_bullets))

    seen: set[str] = set()
    out: list[str] = []
    for item in candidates:
        key = re.sub(r"[^a-z0-9]+", " ", item.lower()).strip()[:120]
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
        if len(out) >= max_items:
            break
    return out


def build_message() -> str:
    health = health_summary()
    memory = read_today_memory()
    priorities = extract_priorities(memory)
    etrade = etrade_note()
    today = datetime.now().strftime("%a %b %-d") if os.name != "nt" else datetime.now().strftime("%a %b %#d")
    lines = [
        f"Morning summary — {today}",
        "",
        f"Status: {health}",
    ]
    if etrade:
        lines.extend(["", f"MSA note: {etrade}"])
    lines.extend([
        "",
        "Top priorities detected:",
    ])
    if priorities:
        for idx, item in enumerate(priorities, 1):
            lines.append(f"{idx}. {item}")
    else:
        lines.append("1. No explicit priorities found in today's memory yet.")
    lines.extend([
        "",
        "Urgent follow-up: deterministic check only; no model used. If this misses nuance, tell me and I’ll tune the extractor during the one-week trial.",
    ])
    return "\n".join(lines)


def send_signal(message: str) -> tuple[int, str]:
    openclaw_bin = os.environ.get("OPENCLAW_BIN") or "/home/tori/.nvm/versions/node/v22.22.0/bin/openclaw"
    return run([
        openclaw_bin, "message", "send",
        "--channel", "signal",
        "--target", SIGNAL_TARGET,
        "--message", message,
    ], timeout=90)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="print message instead of sending")
    ap.add_argument("--send", action="store_true", help="send Signal message")
    args = ap.parse_args()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    msg = build_message()
    STATE_PATH.write_text(msg + "\n", encoding="utf-8")

    if args.dry_run or not args.send:
        print(msg)
        LOG_PATH.write_text(f"{datetime.now().isoformat()} dry-run/generated\n", encoding="utf-8")
        return 0

    rc, out = send_signal(msg)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now().isoformat()} send rc={rc} out={out[-500:]}\n")
    if rc != 0:
        print(out)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
