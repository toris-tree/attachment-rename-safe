# Memory layout

## Keep this small
- Root `MEMORY.md` stays at the workspace root and should remain short.
- Treat root `MEMORY.md` as the durable executive memory only.

## Structure
- `memory/daily/YYYY-MM-DD.md` — human-readable daily memory with a short executive summary at the top
- `memory/raw/YYYY-MM-DD.jsonl` — append-only raw event log (commands, execs, notable chats, checkpoints)
- `memory/archive/` — older migrated or compressed memory artifacts

## Semantic index scope
Current intended semantic index scope:
- root `MEMORY.md`
- root `TOOLS.md`
- `memory/daily/`

Not indexed:
- `memory/raw/`
- legacy markdown elsewhere under `memory/` unless explicitly migrated into `memory/daily/`

## Daily file shape
Each daily file should look like:

```md
# YYYY-MM-DD Memory

## Executive Summary
- ...

## Durable Decisions
- ...

## Current State
- ...

## Open Questions
- ...

## Pointers to Raw Log
- raw/YYYY-MM-DD.jsonl lines 120-188: Zephyrus model routing
```

## Policy
- Read the executive summary first.
- Only read lower sections when needed.
- Use raw logs for detail, not for prompt injection.
- Promote only durable facts into root `MEMORY.md`.
