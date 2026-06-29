# Heartbeat checklist

Goal: be **silent when nothing is actionable**.

## Time gate (strict)
- Send proactive follow-up messages at most **twice per day** (America/New_York):
  - **11:00 AM**
  - **10:00 PM**
- At all other heartbeat times, reply with **only**: HEARTBEAT_OK (unless there is a truly urgent issue).

## Checks to run at heartbeat times above
- Check Google Calendar for events starting in the next 2 hours by running:
  'python3 ~/.openclaw/workspace/scripts/gcal_events_today_all.py --key ~/.openclaw/workspace/.secrets/gcal-sa.json --extra-calendars-file ~/.openclaw/workspace/config/gcal_extra_calendars.txt'
  If any events are found, remind me with **title + start time (local)** and include location if present.
- If there are any urgent follow-ups today, list them.
- If nothing needs attention (no upcoming events, no follow-ups), reply with **only**: HEARTBEAT_OK
