#!/usr/bin/env bash
set -euo pipefail

WINDOW_MIN=15
THRESH=150
TARGET="-5180476946"

WS="/home/node/.openclaw/workspace"
STATE_FILE="$WS/state/gcal_runs.log"

NOW=$(date +%s)
CUTOFF=$((NOW - WINDOW_MIN*60))

if [[ ! -f "$STATE_FILE" ]]; then
  exit 0
fi

COUNT=$(awk -v c="$CUTOFF" '$1>=c {n++} END{print n+0}' "$STATE_FILE")

if (( COUNT >= THRESH )); then
  MSG=$'OpenClaw Calendar spike detected\n'\
$'Window: last 15 min\n'\
$'Runs: '"$COUNT"$' (threshold 150)\n\n'\
$'Suggested fixes:\n'\
$'- Look for runaway heartbeat/cron repeatedly calling list_events\n'\
$'- Add caching / reduce polling frequency\n'\
$'- Ensure only one gateway instance is running\n'\
$'- Add backoff and guardrails around retries\n'
  openclaw message send --channel telegram --target "$TARGET" --message "$MSG"
fi

# keep last 7 days
SEVEN_DAYS_AGO=$((NOW - 7*24*3600))
tmp="$(mktemp)"
awk -v c="$SEVEN_DAYS_AGO" '$1>=c' "$STATE_FILE" > "$tmp"
mv "$tmp" "$STATE_FILE"
