#!/usr/bin/env bash
set -euo pipefail

ROOT="/home/tori/.openclaw/workspace/projects/market-signal-assistant"
STATE_DIR="/home/tori/.openclaw/workspace/runtime/local/msa-market-alerts"
SCAN_DIR="$STATE_DIR/scan"
LOCK="$STATE_DIR/scan.lock"
LOG="$SCAN_DIR/scan.log"
SNAPSHOT="$STATE_DIR/latest_scan.json"
META="$STATE_DIR/latest_scan.meta.json"
TMP_SNAPSHOT="$STATE_DIR/latest_scan.json.tmp"
OUTBOX="$STATE_DIR/standard_alerts_outbox.jsonl"
SCANNER_STATE="$SCAN_DIR/scanner_state.json"
DRY_RUN="${1:-}"

mkdir -p "$STATE_DIR" "$SCAN_DIR"

{
  flock -n 9 || {
    printf '%s skip: scanner already active\n' "$(date -Is)" >> "$LOG"
    exit 0
  }

  cd "$ROOT"
  if ! python3 live/cli.py scan > "$TMP_SNAPSHOT"; then
    printf '%s error: live/cli.py scan failed\n' "$(date -Is)" >> "$LOG"
    rm -f "$TMP_SNAPSHOT"
    exit 1
  fi

  python3 - <<'PY' "$TMP_SNAPSHOT" "$META"
from pathlib import Path
import json, sys
from datetime import datetime, timezone
snap = Path(sys.argv[1])
meta = Path(sys.argv[2])
rows = json.loads(snap.read_text(encoding='utf-8'))
observed = [str(r.get('observed_at') or '') for r in rows if isinstance(r, dict) and r.get('observed_at')]
obj = {
  'saved_at': datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00','Z'),
  'rows': len(rows) if isinstance(rows, list) else 0,
  'observed_min': min(observed) if observed else None,
  'observed_max': max(observed) if observed else None,
}
meta.write_text(json.dumps(obj, indent=2) + '\n', encoding='utf-8')
PY
  mv "$TMP_SNAPSHOT" "$SNAPSHOT"

  BUILD_ARGS=(
    --snapshot "$SNAPSHOT"
    --outbox "$OUTBOX"
    --state "$SCANNER_STATE"
    --log "$LOG"
  )
  if [[ "$DRY_RUN" == "--dry-run" ]]; then
    BUILD_ARGS+=(--dry-run)
  fi
  python3 scripts/build_signal_alert_outbox.py "${BUILD_ARGS[@]}"

  EG_TMP="$(mktemp "$STATE_DIR/extreme_golden_scan.XXXXXX")"
  python3 scripts/extreme_golden_list.py scan "$SNAPSHOT" > "$EG_TMP"
  python3 - <<'PY' "$EG_TMP" "$LOG"
from pathlib import Path
import json, sys
tmp = Path(sys.argv[1])
log = Path(sys.argv[2])
data = json.loads(tmp.read_text(encoding='utf-8'))
line = (
    f"{data.get('alerts_outbox')} "
    f"added={len(data.get('added') or [])} "
    f"deduped={len(data.get('deduped') or [])} "
    f"rejected={len(data.get('rejected') or [])}"
)
with log.open('a', encoding='utf-8') as f:
    f.write(line + '\n')
tmp.unlink(missing_ok=True)
PY

  printf '%s ok: scan cycle complete dry_run=%s\n' "$(date -Is)" "${DRY_RUN#--}" >> "$LOG"
} 9>"$LOCK"
