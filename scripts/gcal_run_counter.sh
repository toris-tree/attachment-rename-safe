#!/usr/bin/env bash
set -euo pipefail

WS_HOST="/home/tori/.openclaw/workspace"
STATE_DIR_HOST="$WS_HOST/state"
STATE_FILE_HOST="$STATE_DIR_HOST/gcal_runs.log"
mkdir -p "$STATE_DIR_HOST"
date +%s >> "$STATE_FILE_HOST"

cd "$WS_HOST/skills/google-calendar-sa/scripts"
node ./list_events.mjs "$@"
