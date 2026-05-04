# BACKLOG

## Imported from active to-do
- [ ] Dedicated Signal agents setup (manager + per-person routing)
  - [ ] Define agent map (`main-manager`, `agent-wife`, etc.)
  - [ ] Add `agents.list` entries + per-agent workspace/session stores
  - [ ] Add Signal bindings by direct peer phone → target `agentId`
  - [ ] Lock down access (allowlist/pairing)
  - [ ] Define escalation path person-agent → manager-agent
  - [ ] Run test matrix + write rollback runbook

- [ ] Discord Lost Ark bot MVP continuation
  - [ ] Resume implementation + testing pass

## System-scan generated
- [ ] OpenClaw audit cleanup from 2026-05-04 MSA/preflight review:
  - [ ] Remove or fix stale `plugins.entries.brave` config entry (`plugin not found: brave`).
  - [ ] Resolve old lost cron task `healthcheck:traccarpi` / task `8ad37f93-3fa9-4c36-ac6c-2e58d171ef12` if safe.
  - [x] Disable tech-trend Discord cron(s) with unsupported Discord delivery and rejected model alias (`openai-codex/gpt-5.3-codex`). Disabled `Tech trend digest` cron `8e8621fb-7906-4a54-99cf-ec690a91ec59` on 2026-05-04 at Sam's request; preserve for possible future reactivation.
  - [ ] Clean automation registry naming/path overlaps so MSA-related entries have clear ownership boundaries and less noisy `path_dependency_overlap` warnings.
  - [ ] Consider narrowing broad existing registry paths like `/home/tori/.openclaw/workspace` on unrelated automations; current broad dependencies cause false-positive overlap noise.
- [ ] Confirm market `link H#` replies still work after Telegram token rotation (`TODOS.md`).
- [ ] Save rollback command to return to stricter approval mode (`TODOS.md`).
- [ ] Enforce backup verification discipline after each backup:
  - [ ] Run `ls -lh /mnt/d/openclaw-backups`
  - [ ] Log backup event in daily memory using summary + grouped commands format

- [ ] Clean repository hygiene:
  - [ ] Stop tracking vendored dependencies in `skills/google-calendar-sa/scripts/node_modules/`
  - [ ] Add/update `.gitignore` rules for `node_modules/` and `.venv/` in workspace-owned projects
  - [ ] Review large untracked trees (`data/`, `tools/`, `discord-lostark-bot/`, `runbooks/`) and decide what should be committed vs ignored

- [ ] Calendar skill dependency sanity check:
  - [ ] Verify `skills/google-calendar-sa/scripts/package.json` uses minimal dependencies (avoid pulling full Google API surface if unnecessary)
  - [ ] Reinstall clean deps and validate scripts still run
