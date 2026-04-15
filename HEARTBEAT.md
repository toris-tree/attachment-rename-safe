# Heartbeat checklist

Goal: be **silent when nothing is actionable**.

## Time gate (strict)
- Send proactive follow-up messages at most **once in the morning** and **once in the afternoon** (America/New_York).
- Morning window: 8:00 AM–11:59 AM. Afternoon window: 12:00 PM–6:00 PM.
- If a proactive message was already sent in that same window, reply with **only**: HEARTBEAT_OK.
- At all other heartbeat times, reply with **only**: HEARTBEAT_OK (unless there is a truly urgent issue).

## Checks to run when inside the allowed send window
- Check Google Calendar for events starting in the next 2 hours by running:
  'cd ~/.openclaw/workspace/skills/google-calendar-sa/scripts && node ./list_events.mjs --key ~/.openclaw/workspace/.secrets/gcal-sa.json --calendar "014c106e7ff0428ab912f7b4ce1c6f4aecb775138b8a382053cbbfdd730a2cc5@group.calendar.google.com" --from now --to +2h'
  If any events are found, remind me with **title + start time (local)** and include location if present.
- If there are any urgent follow-ups today, list them.
- If nothing needs attention (no upcoming events, no follow-ups), reply with **only**: HEARTBEAT_OK
