#!/usr/bin/env python3
"""GCP Calendar API spike watchdog.

Goal: free-ish spike detection without BigQuery billing export.
We monitor request volume (proxy for cost) using Cloud Monitoring.

Auth:
- Uses ADC (GOOGLE_APPLICATION_CREDENTIALS), suitable for a service account JSON.

Alerting:
- Prints a one-line JSON payload by default for scripting.
- Optionally sends message via OpenClaw CLI if --send-telegram-target is provided.

Note: This detects *usage spikes*, not dollars.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone


def rfc3339(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def run(cmd: list[str], env: dict[str, str] | None = None) -> str:
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    if p.returncode != 0:
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(cmd)}\n{p.stderr.strip()}")
    return p.stdout


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True, help="GCP project id")
    ap.add_argument("--minutes", type=int, default=15, help="Window size in minutes")
    ap.add_argument("--threshold", type=int, required=True, help="Alert if total requests in window >= threshold")
    ap.add_argument(
        "--service",
        default="calendar-json.googleapis.com",
        help="Monitored service name (default: calendar-json.googleapis.com)",
    )
    ap.add_argument("--creds", required=True, help="Path to service account JSON (sets GOOGLE_APPLICATION_CREDENTIALS)")
    ap.add_argument("--state", required=True, help="Path to state JSON file")
    ap.add_argument("--send-telegram-target", default=None, help="Telegram target id (e.g. -5180...) to send alert")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    now = datetime.now(timezone.utc)
    start = now - timedelta(minutes=args.minutes)

    # Cloud Monitoring MQL via gcloud (no extra python deps)
    # We query request_count for the service.
    # Resource: consumed_api
    # Metric: serviceruntime.googleapis.com/api/request_count
    # Filter by service name.
    mql = f"""
fetch consumed_api
| metric 'serviceruntime.googleapis.com/api/request_count'
| filter (resource.project_id == '{args.project}' && metric.service == '{args.service}')
| align rate(1m)
| every 1m
| group_by [], [sum(value.request_count)]
| within {args.minutes}m
""".strip()

    env = os.environ.copy()
    env["GOOGLE_APPLICATION_CREDENTIALS"] = args.creds

    # gcloud alpha monitoring query mql ... output as json
    # Different gcloud versions support slightly different flags; we try the most common.
    cmd = [
        "gcloud",
        "alpha",
        "monitoring",
        "query",
        "mql",
        mql,
        "--project",
        args.project,
        "--format=json",
    ]

    try:
        out = run(cmd, env=env)
    except Exception as e:
        payload = {
            "ok": False,
            "error": str(e),
            "project": args.project,
            "service": args.service,
            "windowMinutes": args.minutes,
            "time": rfc3339(now),
        }
        print(json.dumps(payload))
        return 2

    data = json.loads(out) if out.strip() else []

    # Parse summed time series. The output shape can vary; we attempt to sum all points in all series.
    total = 0.0
    points = 0
    for series in data:
        # Common shapes: series["points"] or series["pointData"]
        pts = series.get("points") or series.get("pointData") or []
        for pt in pts:
            # value can be in different keys
            v = None
            if isinstance(pt, dict):
                if "value" in pt and isinstance(pt["value"], (int, float)):
                    v = pt["value"]
                elif "values" in pt and pt["values"]:
                    # sometimes values is list of dicts
                    vv = pt["values"][0]
                    if isinstance(vv, dict):
                        v = vv.get("doubleValue") or vv.get("int64Value")
                elif "value" in pt and isinstance(pt["value"], dict):
                    v = pt["value"].get("doubleValue") or pt["value"].get("int64Value")
            if v is None:
                continue
            try:
                total += float(v)
                points += 1
            except Exception:
                pass

    # Load and update state (simple dedupe)
    state = {"lastAlertAt": None, "lastTotal": None}
    try:
        if os.path.exists(args.state):
            with open(args.state, "r", encoding="utf-8") as f:
                state = json.load(f) or state
    except Exception:
        pass

    should_alert = total >= args.threshold

    # Dedupe: don't alert if we already alerted in the last window.
    last_alert_at = state.get("lastAlertAt")
    if should_alert and last_alert_at:
        try:
            last_dt = datetime.fromisoformat(last_alert_at.replace("Z", "+00:00"))
            if now - last_dt < timedelta(minutes=args.minutes):
                should_alert = False
        except Exception:
            pass

    state["lastTotal"] = total
    if should_alert:
        state["lastAlertAt"] = rfc3339(now)

    os.makedirs(os.path.dirname(args.state), exist_ok=True)
    with open(args.state, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, sort_keys=True)

    payload = {
        "ok": True,
        "project": args.project,
        "service": args.service,
        "windowMinutes": args.minutes,
        "start": rfc3339(start),
        "end": rfc3339(now),
        "totalRequests": total,
        "threshold": args.threshold,
        "alert": bool(should_alert),
        "points": points,
    }

    if should_alert and args.send_telegram_target:
        msg = (
            f"GCP API spike detected ({args.service})\n"
            f"Project: {args.project}\n"
            f"Window: last {args.minutes} min\n"
            f"Requests: {int(total)} (threshold {args.threshold})\n\n"
            "Suggested fixes:\n"
            "- Check for runaway cron/loops calling Calendar\n"
            "- Add caching + exponential backoff on 429/5xx\n"
            "- Reduce polling frequency (prefer push/webhooks where possible)\n"
            "- Audit recent deploys/agents for repeated calendar reads\n"
        )
        if args.dry_run:
            payload["wouldSend"] = {"telegramTarget": args.send_telegram_target, "message": msg}
        else:
            # Use OpenClaw message send through gateway
            try:
                run(
                    [
                        "openclaw",
                        "message",
                        "send",
                        "--channel",
                        "telegram",
                        "--target",
                        str(args.send_telegram_target),
                        "--message",
                        msg,
                    ]
                )
                payload["sent"] = True
            except Exception as e:
                payload["sent"] = False
                payload["sendError"] = str(e)

    print(json.dumps(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
