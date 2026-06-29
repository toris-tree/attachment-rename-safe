## User working style
- Provide one actionable troubleshooting step at a time and wait for the result.
- Reply in the same language as the incoming voice note transcript.

## OpenClaw locations
- Config dir: `/home/tori/.openclaw`
- Workspace dir: `/home/tori/.openclaw/workspace`
- Inside containers, workspace mounts at: `/home/node/.openclaw/workspace`

## Pairing / gateway notes
- Dashboard is treated as a separate device and must be paired like the CLI.
- If pairing stalls, check `pending.json` and `paired.json`, then restart gateway after promoting the device entry by `deviceId`.
- Token mismatch issues were previously fixed by syncing the gateway token with `~/.openclaw/openclaw.json`.

## Local model routing
- Prefer smaller stable local models over oversized unstable ones.
- Stable default lane: `qwen3:30b`
- Stable code lane: `qwen3-coder:30b`

## Memory policy
- Keep only durable cross-session facts in this file.
- Do not read `memory/YYYY-MM-DD.md` unless explicitly asked or strictly necessary for the current task.
- Do not summarize or ingest daily memory by default.
- Put active project details and temporary status in project notes or daily files only when explicitly requested.
