#!/usr/bin/env bash
set -euo pipefail

TZ="America/New_York"
TARGET="-5180476946"
ZIP="23456"

WS="/home/tori/.openclaw/workspace"
GCAL_KEY="$WS/.secrets/gcal-sa.json"
CAL_ID="014c106e7ff0428ab912f7b4ce1c6f4aecb775138b8a382053cbbfdd730a2cc5@group.calendar.google.com"
TODAY_FILE="$WS/TODAY.md"

# Weather (no key)
WEATHER="$(/usr/bin/curl -fsSL "https://wttr.in/${ZIP}?format=3" || true)"

# Calendar JSON (next 24h)
CAL_JSON="$(
  cd "$WS/skills/google-calendar-sa/scripts" && \
  node ./list_events.mjs \
    --key "$GCAL_KEY" \
    --calendar "$CAL_ID" \
    --from now --to +24h
)"

# Format calendar lines from JSON using python (available on Ubuntu)
CAL_LINES="$(
  /usr/bin/python3 - <<'PY'
import json, os, sys
from datetime import datetime
import re

data = json.loads(sys.stdin.read())
events = data.get("events", []) or []

def fmt_time(s):
    # s may be RFC3339 with offset; datetime.fromisoformat handles ±HH:MM
    s = s.replace("Z","+00:00")
    dt = datetime.fromisoformat(s)
    # print in local tz via system TZ env handled by `date`, but here we just show dt time as-is
    # We'll let the shell prepend TZ label and keep the ISO time readable:
    return dt.strftime("%I:%M %p").lstrip("0")

if not events:
    print("(no events)")
    sys.exit(0)

for e in events:
    start = e.get("start")
    summary = e.get("summary","(no title)")
    loc = e.get("location")
    if start:
        t = fmt_time(start)
    else:
        t = "??"
    line = f"- {t} — {summary}"
    if loc:
        line += f" ({loc})"
    print(line)
PY
  <<<"$CAL_JSON"
)"

# Todos from TODAY.md
TODOS="$(if [[ -f "$TODAY_FILE" ]]; then
  /usr/bin/awk '
    /^[[:space:]]*([-*]|\\[[ xX]\\])[[:space:]]+/ {print}
  ' "$TODAY_FILE" | head -n 20
fi)"

NOW_LOCAL="$(TZ="$TZ" /usr/bin/date '+%a %b %d, %Y %I:%M %p %Z')"

MSG="Daily briefing — ${NOW_LOCAL}

Weather: ${WEATHER}

Calendar (next 24h):
${CAL_LINES}

To dos:
${TODOS:-"(none found)"}
"

openclaw message send --channel telegram --target "$TARGET" --message "$MSG"
