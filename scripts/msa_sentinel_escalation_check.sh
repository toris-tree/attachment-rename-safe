#!/usr/bin/env bash
set -euo pipefail

ROOT="/home/tori/.openclaw/workspace/projects/market-signal-assistant"
STATE_DIR="/home/tori/.openclaw/workspace/runtime/local/msa-sentinel-escalation-check"
LOG="$STATE_DIR/check.log"
LOCK="$STATE_DIR/lock"
TELEGRAM_TARGET="-5180476946"
OPENCLAW_BIN="${OPENCLAW_BIN:-openclaw}"

mkdir -p "$STATE_DIR"

{
  flock -n 9 || {
    printf '%s skip: previous run still active\n' "$(date -Is)" >> "$LOG"
    exit 0
  }

  cd "$ROOT"
  tmp="$(mktemp "$STATE_DIR/output.XXXXXX")"
  trap 'rm -f "$tmp"' EXIT

  if ! python3 scripts/pending_sentinel_escalations.py >"$tmp" 2>>"$LOG"; then
    printf '%s error: pending_sentinel_escalations.py failed\n' "$(date -Is)" >> "$LOG"
    exit 1
  fi

  if [[ ! -s "$tmp" ]]; then
    printf '%s ok: no sentinel escalation\n' "$(date -Is)" >> "$LOG"
    exit 0
  fi

  msg="$(cat "$tmp")"
  printf '%s escalation: sending Telegram notification (%s bytes)\n' "$(date -Is)" "${#msg}" >> "$LOG"
  "$OPENCLAW_BIN" message send --channel telegram --target "$TELEGRAM_TARGET" --message "$msg" --silent >>"$LOG" 2>&1
} 9>"$LOCK"
