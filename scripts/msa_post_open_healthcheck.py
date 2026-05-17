#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

WORKSPACE = Path(os.environ.get("OPENCLAW_WORKSPACE", "/home/tori/.openclaw/workspace"))
RUNTIME = WORKSPACE / "runtime" / "local" / "msa-market-alerts"
SCAN_LOG = RUNTIME / "scan" / "scan.log"
DELIVERY_LOG = RUNTIME / "delivery" / "delivery.log"
SCANNER_STATE = RUNTIME / "scan" / "scanner_state.json"
LATEST_SCAN = RUNTIME / "latest_scan.json"
HEALTH_DIR = WORKSPACE / "runtime" / "local" / "msa-post-open-healthcheck"
LOG_PATH = HEALTH_DIR / "run.log"
STATE_PATH = HEALTH_DIR / "latest_status.json"
OPENCLAW_BIN = os.environ.get("OPENCLAW_BIN", "/home/tori/.nvm/versions/node/v22.22.0/bin/openclaw")
SIGNAL_TARGET = os.environ.get("MSA_HEALTH_SIGNAL_TARGET", "+17577530396")
MARKET_TZ = ZoneInfo("America/New_York")
POST_OPEN_THRESHOLD = time(9, 25)
MARKET_OPEN = time(9, 30)
OLD_CRON_IDS = {
    "deb3069c-af99-47b1-9cfc-aab0ac02fefa": "MSA live Telegram decision alerts",
    "c158754e-b061-4c21-a7ec-6997540c6a2a": "MSA Golden Telegram alerts",
}
OLD_CRON_NAMES = set(OLD_CRON_IDS.values())
FATAL_RE = re.compile(r"\b(fatal|traceback|exception|scan failed|send-failed|delivery failed|error:)\b", re.IGNORECASE)
STALE_SKIP_RE = re.compile(r"stale-skip\s+symbol=(?P<symbol>[A-Z.\-]+)", re.IGNORECASE)


@dataclass
class Check:
    name: str
    level: str
    detail: str


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_et() -> datetime:
    return datetime.now(MARKET_TZ)


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def log_line(text: str) -> None:
    HEALTH_DIR.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(f"{now_utc().isoformat()} {text}\n")


def parse_line_ts(line: str) -> datetime | None:
    token = line.split(" ", 1)[0].strip()
    if not token:
        return None
    for candidate in (token, token.replace("Z", "+00:00")):
        try:
            return datetime.fromisoformat(candidate)
        except Exception:
            continue
    return None


def market_thresholds() -> tuple[datetime, datetime, datetime]:
    current = now_et()
    day = current.date()
    threshold = datetime.combine(day, POST_OPEN_THRESHOLD, tzinfo=MARKET_TZ)
    market_open = datetime.combine(day, MARKET_OPEN, tzinfo=MARKET_TZ)
    return current, threshold, market_open


def lines_since(path: Path, since_et: datetime) -> list[str]:
    if not path.exists():
        return []
    out: list[str] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        ts = parse_line_ts(raw)
        if ts is None:
            continue
        local = ts.astimezone(MARKET_TZ)
        if local >= since_et:
            out.append(raw)
    return out


def latest_success_check(path: Path, success_fragment: str, since_et: datetime, label: str) -> Check:
    matches = [line for line in lines_since(path, since_et) if success_fragment in line]
    if matches:
        return Check(label, "PASS", matches[-1])
    return Check(label, "FAIL", f"no '{success_fragment}' line after {since_et.strftime('%H:%M %Z')}")


def fatal_log_check(path: Path, since_et: datetime, label: str) -> Check:
    hits = [line for line in lines_since(path, since_et) if FATAL_RE.search(line)]
    if hits:
        return Check(label, "FAIL", hits[-1][:280])
    return Check(label, "PASS", "no fatal error lines")


def latest_scan_check(market_open_et: datetime) -> Check:
    if not LATEST_SCAN.exists():
        return Check("latest_scan", "FAIL", "latest_scan.json missing")
    mtime = datetime.fromtimestamp(LATEST_SCAN.stat().st_mtime, tz=timezone.utc).astimezone(MARKET_TZ)
    if mtime.date() != market_open_et.date():
        return Check("latest_scan", "FAIL", f"mtime {mtime.isoformat()} not today")
    if mtime < market_open_et:
        return Check("latest_scan", "FAIL", f"mtime {mtime.isoformat()} before market open")
    return Check("latest_scan", "PASS", mtime.isoformat())


def old_crons_disabled_check() -> Check:
    try:
        proc = subprocess.run(
            [OPENCLAW_BIN, "cron", "list", "--all", "--json"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=60,
            check=False,
        )
    except Exception as exc:
        return Check("old_crons_disabled", "FAIL", f"cron list failed: {exc}")
    if proc.returncode != 0:
        return Check("old_crons_disabled", "FAIL", f"cron list rc={proc.returncode}: {proc.stdout[-240:]}")
    raw = proc.stdout.strip()
    json_start = raw.find("{")
    if json_start >= 0:
        raw = raw[json_start:]
    try:
        data = json.loads(raw)
    except Exception as exc:
        return Check("old_crons_disabled", "FAIL", f"cron json parse failed: {exc}")
    jobs = data.get("jobs", []) if isinstance(data, dict) else []
    found = {}
    enabled = []
    missing = []
    for job_id, job_name in OLD_CRON_IDS.items():
        job = next((j for j in jobs if j.get("id") == job_id or j.get("name") == job_name), None)
        if not job:
            missing.append(job_name)
            continue
        found[job_name] = bool(job.get("enabled"))
        if bool(job.get("enabled")):
            enabled.append(job_name)
    if enabled:
        return Check("old_crons_disabled", "FAIL", "enabled: " + ", ".join(enabled))
    if missing:
        return Check("old_crons_disabled", "WARN", "missing from cron list: " + ", ".join(missing))
    return Check("old_crons_disabled", "PASS", "all expected legacy crons disabled")


def stale_data_check(since_et: datetime) -> Check:
    state = read_json(SCANNER_STATE, {})
    stale_rows = state.get("stale_data_skips", []) if isinstance(state, dict) else []
    matched_symbols: list[str] = []
    for row in stale_rows:
        if not isinstance(row, dict):
            continue
        ts_raw = str(row.get("observed_at") or "")
        try:
            ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00")).astimezone(MARKET_TZ)
        except Exception:
            continue
        if ts >= since_et:
            symbol = str(row.get("symbol") or "?").upper()
            matched_symbols.append(symbol)
    if not matched_symbols:
        for line in lines_since(SCAN_LOG, since_et):
            m = STALE_SKIP_RE.search(line)
            if m:
                matched_symbols.append(m.group("symbol").upper())
    if matched_symbols:
        uniq = sorted(set(matched_symbols))
        return Check("stale_data_blocks", "WARN", f"count={len(matched_symbols)} symbols={','.join(uniq[:6])}")
    return Check("stale_data_blocks", "PASS", "none")


def summarize(checks: list[Check]) -> tuple[str, list[Check]]:
    if any(c.level == "FAIL" for c in checks):
        status = "FAIL"
    elif any(c.level == "WARN" for c in checks):
        status = "WARN"
    else:
        status = "PASS"
    interesting = [c for c in checks if c.level != "PASS"]
    return status, interesting


def build_message(status: str, checks: list[Check]) -> str:
    parts = [f"{c.name}={c.detail}" for c in checks]
    return f"MSA post-open health {status} — " + "; ".join(parts)


def send_signal(message: str) -> tuple[int, str]:
    proc = subprocess.run(
        [OPENCLAW_BIN, "message", "send", "--channel", "signal", "--target", SIGNAL_TARGET, "--message", message],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=90,
        check=False,
    )
    return proc.returncode, proc.stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic MSA post-open health verification")
    ap.add_argument("--send", action="store_true", help="send Signal only on WARN/FAIL")
    ap.add_argument("--dry-run", action="store_true", help="print status and skip sends")
    args = ap.parse_args()

    current_et, threshold_et, market_open_et = market_thresholds()
    checks = [
        latest_success_check(SCAN_LOG, "ok: scan cycle complete", threshold_et, "scan_service"),
        latest_success_check(DELIVERY_LOG, "ok: delivery cycle complete", threshold_et, "delivery_service"),
        latest_scan_check(market_open_et),
        fatal_log_check(SCAN_LOG, threshold_et, "scan_log_fatal"),
        fatal_log_check(DELIVERY_LOG, threshold_et, "delivery_log_fatal"),
        old_crons_disabled_check(),
        stale_data_check(threshold_et),
    ]
    status, interesting = summarize(checks)
    payload = {
        "checked_at": now_utc().replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "checked_at_et": current_et.replace(microsecond=0).isoformat(),
        "status": status,
        "threshold_et": threshold_et.replace(microsecond=0).isoformat(),
        "checks": [c.__dict__ for c in checks],
    }
    HEALTH_DIR.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    log_line(f"status={status} details=" + json.dumps([c.__dict__ for c in interesting or checks], ensure_ascii=False))

    if args.dry_run or not args.send or status == "PASS":
        print(json.dumps(payload, indent=2))
        return 0 if status != "FAIL" else 1

    msg = build_message(status, interesting)
    rc, out = send_signal(msg)
    log_line(f"signal_send rc={rc} out={out[-240:]}")
    print(json.dumps({"status": status, "message": msg, "send_rc": rc, "send_out": out[-240:]}, indent=2))
    return 0 if rc == 0 else rc


if __name__ == "__main__":
    raise SystemExit(main())
