#!/usr/bin/env bash
# Verify the known-good Signal/Jarvis owner-DM runtime state.
# Read-only. Does not change Signal transport, gateway config, or music.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

failures=0

check_active() {
  local unit="$1"
  local status
  status="$(systemctl --user is-active "$unit" 2>/dev/null || true)"
  if [ "$status" = "active" ]; then
    printf 'PASS | %s active | %s\n' "$unit" "$status"
  else
    printf 'FAIL | %s active | %s\n' "$unit" "${status:-unknown}"
    failures=$((failures + 1))
  fi
}

check_active "openclaw-gateway.service"
check_active "signal-cli-daemon.service"

health_json="$(scripts/signal_health_check.sh --json 2>/dev/null || true)"
if [ -z "$health_json" ]; then
  printf 'FAIL | signal health json | no output\n'
  failures=$((failures + 1))
else
  if HEALTH_JSON="$health_json" python3 - <<'PY'
import json, os, sys
try:
    data = json.loads(os.environ.get("HEALTH_JSON", ""))
except Exception as exc:
    print(f"FAIL | signal health json | invalid: {exc}")
    raise SystemExit(2)
status = data.get("inbound_status") or "unknown"
last = data.get("last_signal_inbound_log") or "none"
print(f"{'PASS' if data.get('pass') else 'FAIL'} | scripts/signal_health_check.sh --json | inbound_status={status} live={data.get('live_signal_inbound_observed')} last={last}")
raise SystemExit(0 if data.get("pass") else 1)
PY
  then
    :
  else
    failures=$((failures + 1))
  fi
fi

if [ "$failures" -ne 0 ]; then
  printf '\nSignal/Jarvis is not live-good yet. If services are active but inbound proof is missing, Sam should send a fresh phone-originated Signal smoke such as "how are things" or "hello", then rerun this command.\n' >&2
  exit 1
fi

printf '\nSignal/Jarvis owner-DM verification passed. Music was not checked or changed.\n'
