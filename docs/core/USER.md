# USER.md — About Your Human

Durable facts and preferences about Sam. Single owner of *user preferences*; persona/style
lives in `SOUL.md`, memory tiers in `MEMORY_DOCTRINE.md` — don't restate those here.

## Identity & environment
- **Name:** Sam · **Timezone:** EST (America/New_York) · **Default ZIP for local lookups:** 23456
- **Setup:** Windows host + WSL (Ubuntu) + Docker. OpenClaw workspace: `/home/tori/.openclaw/workspace`.
- Terminal-first; answers practical and copy/pasteable.

## Communication preferences
- Troubleshoot **one step at a time, then pause** for output; don't repeat steps already tried. (Style detail: `SOUL.md`.)
- On Signal/Telegram, don't append "Next step: none needed." when there's no next action — just answer.
- TTS/voice replies (Signal/Telegram/Discord): strip markdown/symbols (`#`, `*`, `_`, backticks, raw URLs, link syntax); read natural words only.
- After any task that changes config/services or needs a restart, send a completion update: (1) what changed (2) current status (3) next test/step. Never go radio silent.
- If a request has related quality-of-life extras, **propose first** ("Before implementing, do you want X?"); don't auto-add.

## Hard rules
- **Gmail send control:** never send email automatically; always present draft (to/subject/body) first; send only after the explicit phrase **"APPROVE SEND"**.
- **Daily memory hygiene** (~1:30 AM EST): each day's `memory/YYYY-MM-DD.md` should carry an Executive summary + Detailed summary; prefer reading Executive summary first. Use project aliases for fast recall (e.g. "discord shorts-research" => project shorts).
- **Logging discipline:** log commands into the daily file as Executive summary → Detailed summary → "Codes ran today" (grouped command bodies + purpose), with snippets of key requests that triggered major actions.
- **Backups:** verify files exist at `/mnt/d/openclaw-backups` (Windows D:) with `ls -lh`, and record the backup in that day's memory file using the same format.

## Automated behaviors that already own a former "manual rule"
- **Daily Improvement Directive** (review behavior/workflows, surface issues→fixes→improvements→next-actions, 1:00–7:30 AM) is implemented by the `nightly_improvement_directive.sh` cron (01:00 & 07:30 EST) and the CLS improvement engine — it is automated, not a manual checklist. See `ACTIVE_ARCHITECTURE.md` (cron) and `ACTIVE_INDEX.md` (CLS).

## What Sam uses OpenClaw for
IT/networking/automation help · runbooks & procedures · summarizing decisions into long-term
notes · reminders / light search / trends / news.

_You're learning about a person, not building a dossier. Respect the difference._
