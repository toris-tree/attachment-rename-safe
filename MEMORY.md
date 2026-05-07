## OpenClaw setup (Windows + WSL + Docker)
- Config dir (host): `/home/tori/.openclaw`
- Workspace dir (host): `/home/tori/.openclaw/workspace`
- Inside containers, workspace mounts at: `/home/node/.openclaw/workspace`

## Pairing / gateway notes
- Dashboard is treated as a separate device and must be paired like the CLI.
- Pairing can involve promoting a device entry from `pending.json` to `paired.json` keyed by `deviceId`, then restarting gateway.
- Token mismatch issues were resolved by ensuring gateway token matches the one in `~/.openclaw/openclaw.json`.

## Personal interaction preference
- Provide one actionable troubleshooting step at a time and wait for my result.
- Keep a running daily log of what we did in `memory/YYYY-MM-DD.md` so setup details are easy to recall.

## OpenAI OAuth seats
- Sam has three OpenAI OAuth seats available via shell shortcuts:
  - `oc1` / profile `seat1` / newadsforsam@gmail.com
  - `oc2` / profile `seat2` / hopejoycep@proton.me
  - `oc3` / profile `seat3` / viplee2012@gmail.com
- Current observed default on 2026-05-07 was `oc2` / seat2. If provider usage is depleted, switch/launch in priority order `oc2` → `oc3` → `oc1` rather than retrying the depleted profile.
