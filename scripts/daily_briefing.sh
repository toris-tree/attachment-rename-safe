#!/usr/bin/env bash
set -euo pipefail

TZ="America/New_York"
TARGET="-5180476946"
ZIP="23456"

WS="/home/tori/.openclaw/workspace"
GCAL_KEY="$WS/.secrets/gcal-sa.json"
CAL_ID="014c106e7ff0428ab912f7b4ce1c6f4aecb775138b8a382053cbbfdd730a2cc5@group.calendar.google.com"
TODAY_FILE="$WS/TODAY.md"

# Weather (no key) — wttr.in can return empty on this host; fallback to Open-Meteo
WEATHER="$(/usr/bin/curl -fsSL "https://wttr.in/${ZIP}?format=3" 2>/dev/null || true)"
if [[ -z "${WEATHER// }" ]]; then
  WEATHER="$(
    ZIP="$ZIP" /usr/bin/python3 - <<'PY'
import json, os, urllib.parse, urllib.request
zip_code = os.environ.get("ZIP", "23456")

def jget(url):
    req = urllib.request.Request(url, headers={"User-Agent":"openclaw-daily-brief/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))

geo = jget("https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode({"name": zip_code, "count": 1, "language": "en", "format": "json"}))
res = (geo.get("results") or [None])[0]
if not res:
    print("(weather unavailable)")
    raise SystemExit(0)
lat, lon = res["latitude"], res["longitude"]
name = res.get("name", zip_code)
wx = jget("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
    "latitude": lat,
    "longitude": lon,
    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,precipitation_probability",
    "timezone": "America/New_York"
}))
cur = wx.get("current", {})
if not cur:
    print("(weather unavailable)")
    raise SystemExit(0)
cf = cur.get("temperature_2m", 0) * 9/5 + 32
ff = cur.get("apparent_temperature", 0) * 9/5 + 32
wind = cur.get("wind_speed_10m", 0) * 0.621371
hum = cur.get("relative_humidity_2m", "?")
pop = cur.get("precipitation_probability", "?")
print(f"{name}: {cf:.0f}°F (feels {ff:.0f}°F), wind {wind:.1f} mph, humidity {hum}%, precip chance {pop}%")
PY
  )" || WEATHER="(weather unavailable)"
fi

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
  CAL_JSON="$CAL_JSON" /usr/bin/python3 - <<'PY'
import json, os, sys
from datetime import datetime

data = json.loads(os.environ.get("CAL_JSON", "{}"))
events = data.get("events", []) or []

def fmt_time(s):
    s = s.replace("Z","+00:00")
    dt = datetime.fromisoformat(s)
    return dt.strftime("%I:%M %p").lstrip("0")

if not events:
    print("(no events)")
    sys.exit(0)

for e in events:
    start = e.get("start")
    summary = e.get("summary","(no title)")
    loc = e.get("location")
    t = fmt_time(start) if start else "??"
    line = f"- {t} — {summary}"
    if loc:
        line += f" ({loc})"
    print(line)
PY
)"

# Todos from TODAY.md
TODOS="$(if [[ -f "$TODAY_FILE" ]]; then
  /usr/bin/awk '
    /^[[:space:]]*[-*][[:space:]]*\[[ xX]\][[:space:]]+/ {print}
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
