#!/usr/bin/env bash
set -euo pipefail
if [ -f /home/tori/.openclaw/workspace/memory/EXEC_GUARD_BYPASS ]; then
  echo "EXEC GUARD BYPASS ACTIVE (temporary recovery mode)" >&2
  export OPENCLAW_GUARD_BYPASS=1
fi
# Usage:
#   guarded_exec.sh -- "command ..."
#   guarded_exec.sh --timeout 90 -- "command ..."

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GUARD="$ROOT/scripts/exec_guard.py"
CONFIG="$ROOT/config/exec-guardrails.json"
export OPENCLAW_WORKSPACE_ROOT="$ROOT"
export OPENCLAW_EXEC_GUARD_CONFIG="$CONFIG"
TIMEOUT_SEC=120

while [[ $# -gt 0 ]]; do
  case "$1" in
    --timeout)
      TIMEOUT_SEC="$2"; shift 2 ;;
    --)
      shift; break ;;
    *)
      break ;;
  esac
done

if [[ $# -eq 0 ]]; then
  echo "Usage: guarded_exec.sh [--timeout N] -- \"command\"" >&2
  exit 2
fi

CMD="$*"
CMD_CHARS=${#CMD}
RUN_ID="run-$(date +%s)-$$-$RANDOM"

# 1) Pre-check limits (can be bypassed for approved emergency tasks)
if [[ "${OPENCLAW_GUARD_BYPASS:-0}" != "1" ]]; then
  set +e
  CHECK_OUT="$(python3 "$GUARD" check --config "$CONFIG" --cmd-chars "$CMD_CHARS" --timeout "$TIMEOUT_SEC" 2>&1)"
  CHECK_RC=$?
  set -e

  if [[ $CHECK_RC -ne 0 ]]; then
    # Return policy message only
    DENY_MSG="${CHECK_OUT#DENY: }"
    echo "$DENY_MSG"
    exit 3
  fi
else
  echo "[guard] bypass enabled for this run" >&2
fi

# 2) Mark active start
python3 "$GUARD" begin --config "$CONFIG" --run-id "$RUN_ID" >/dev/null

TMP_OUT="$(mktemp)"
RC=0
cleanup() {
  # 5) Mark active finish always
  python3 "$GUARD" end --config "$CONFIG" --run-id "$RUN_ID" >/dev/null 2>&1 || true
  rm -f "$TMP_OUT"
}
trap cleanup EXIT

# 3) Execute command with timeout and capture output
set +e
timeout "${TIMEOUT_SEC}"s bash -lc "$CMD" >"$TMP_OUT" 2>&1
RC=$?
set -e

# 4) Emit output + record usage counters
cat "$TMP_OUT"
OUT_CHARS=$(wc -c <"$TMP_OUT" | tr -d '[:space:]')
python3 "$GUARD" record --config "$CONFIG" --cmd-chars "$CMD_CHARS" --out-chars "$OUT_CHARS" >/dev/null

MAX_SINGLE_OUT=$(python3 - <<'PY'
import json, os
p=os.environ.get('OPENCLAW_EXEC_GUARD_CONFIG','') or os.path.join(os.environ.get('OPENCLAW_WORKSPACE_ROOT','/home/node/.openclaw/workspace'),'config','exec-guardrails.json')
try:
 d=json.load(open(p,'r',encoding='utf-8'))
 print(int(d.get('limits',{}).get('maxSingleOutputChars',50000)))
except Exception:
 print(50000)
PY
)

if [[ "$OUT_CHARS" -gt "$MAX_SINGLE_OUT" ]]; then
  echo "Output too large (${OUT_CHARS} chars > ${MAX_SINGLE_OUT})." >&2
  exit 4
fi

exit "$RC"
