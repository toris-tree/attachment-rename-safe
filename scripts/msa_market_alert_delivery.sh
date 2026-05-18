#!/usr/bin/env bash
set -euo pipefail

ROOT="/home/tori/.openclaw/workspace/projects/market-signal-assistant"
STATE_DIR="/home/tori/.openclaw/workspace/runtime/local/msa-market-alerts"
DELIVERY_DIR="$STATE_DIR/delivery"
DELIVERY_LOCK="$DELIVERY_DIR/delivery.lock"
SCAN_LOCK="$STATE_DIR/scan.lock"
LOG="$DELIVERY_DIR/delivery.log"
OPENCLAW_BIN="${OPENCLAW_BIN:-/home/tori/.nvm/versions/node/v22.22.0/bin/openclaw}"
PHASE2_STATE_DIR="$ROOT/state"
DRY_RUN="${1:-}"
SCAN_LOCK_WAIT_SECONDS="${MSA_DELIVERY_SCAN_LOCK_WAIT_SECONDS:-600}"

mkdir -p "$STATE_DIR" "$DELIVERY_DIR"
: > "$SCAN_LOCK"

{
  flock -n 9 || {
    printf '%s skip: delivery already active\n' "$(date -Is)" >> "$LOG"
    exit 0
  }

  exec 8>"$SCAN_LOCK"
  if ! flock -w "$SCAN_LOCK_WAIT_SECONDS" 8; then
    printf '%s skip: scanner lock active after wait_seconds=%s\n' "$(date -Is)" "$SCAN_LOCK_WAIT_SECONDS" >> "$LOG"
    exit 0
  fi

  cd "$ROOT"
  ARGS=(
    --standard-outbox "$STATE_DIR/standard_alerts_outbox.jsonl"
    --extreme-outbox "$ROOT/data/extreme-golden/alerts_outbox.jsonl"
    --state "$DELIVERY_DIR/delivery_state.json"
    --log "$LOG"
    --openclaw-bin "$OPENCLAW_BIN"
  )
  if [[ "$DRY_RUN" == "--dry-run" ]]; then
    ARGS+=(--dry-run)
  fi
  python3 scripts/deliver_pending_market_alerts.py "${ARGS[@]}"
  python3 scripts/alert_outcomes.py seed-from-delivered-alerts \
    --state-path "$PHASE2_STATE_DIR/alert_outcomes.jsonl" \
    --delivery-state "$DELIVERY_DIR/delivery_state.json"
  python3 scripts/alert_outcomes.py update-due \
    --state-path "$PHASE2_STATE_DIR/alert_outcomes.jsonl"
  printf '%s ok: delivery cycle complete dry_run=%s\n' "$(date -Is)" "${DRY_RUN#--}" >> "$LOG"
} 9>"$DELIVERY_LOCK"
