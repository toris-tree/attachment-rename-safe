---
name: google-calendar-sa
description: Read Google Calendar via Google Cloud service account JSON key. Lists accessible calendars and fetches upcoming events for heartbeats/briefings.
---

# Google Calendar (Service Account)

Use this skill when the user has:
- enabled **Google Calendar API** in GCP, and
- created a **service account JSON key**, and
- shared a Google Calendar to the service account email.

## What you need from the user (never ask them to paste the JSON)

- The local file path to the downloaded service account key JSON (WSL path is fine).
- Which calendar to read (calendarId). If unknown, list calendars first.

## Quickstart (operator runs commands)

1) Install deps (one-time) inside this skill’s scripts dir:

```bash
cd ~/.openclaw/workspace/skills/google-calendar-sa/scripts
npm i
```

2) Fetch upcoming events:

```bash
node list_events.mjs --key /path/to/service-account.json \
  --calendar "<calendarId>" \
  --from "now" --to "+2h"
```

3) Find free windows for a duration (uses FreeBusy):

```bash
node find_free_windows.mjs --key /path/to/service-account.json \
  --calendar "<calendarId>" \
  --from now --to +7d --duration-min 120 --after 20:00 --tz America/New_York
```

4) Create an event:

```bash
node create_event.mjs --key /path/to/service-account.json \
  --calendar "<calendarId>" \
  --summary "Movie date" \
  --start "2026-02-27T21:00:00-05:00" \
  --end   "2026-02-27T23:30:00-05:00" \
  --location "AMC Lincoln Square" \
  --description "Picked by Tori"
```

## Notes / gotchas

- Service accounts do **not** automatically have access to your personal calendar. You must share the calendar to the service account email.
- Use read-only sharing unless you explicitly want event creation.
- If results are empty, confirm the correct calendarId (often looks like an email address) and that sharing is set to “See all event details”.
