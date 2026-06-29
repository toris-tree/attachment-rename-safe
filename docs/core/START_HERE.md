# Start Here

Purpose: one short entrypoint for routine workspace analysis.

## Architecture And Capability Contracts

Before changing files in this workspace, read:

`/home/tori/.openclaw/workspace/docs/core/ARCHITECTURE_CONTRACT.md`

Before adding, modifying, wiring, or exposing any OpenClaw/Tori capability, also read:

`/home/tori/.openclaw/workspace/docs/core/CAPABILITY_CONTRACT.md`

A capability means any behavior exposed through Tori, Signal, schedulers, agents, tools, host integrations, private-doc workflows, media workflows, infrastructure checks, or automation.

Then read only the files directly related to the requested change.

Do not scan the full workspace unless the task explicitly requires discovery.
Do not reorganize directories unless `ARCHITECTURE_CONTRACT.md` says the current layout is invalid.
Do not create new top-level directories without explicit approval.
Do not create duplicate governance, registry, roadmap, status, or architecture files.

## Agent Token Efficiency Rule

For routine analysis, agents must use this read order:

1. Read this file first.
2. Read `docs/core/ACTIVE_INDEX.md` for compact routing.
3. Read `docs/core/ACTIVE_ARCHITECTURE.md` only if runtime behavior matters.
4. Read only the smallest task-relevant source files.
5. Do not inspect ignored paths unless the user request explicitly requires logs, history, runtime state, private files, or forensic review.

Default rule: prefer targeted file reads over broad `find`, `tree`, `grep`, or full-workspace scans.

If broader discovery is required, state why before doing it and summarize only the relevant findings.

## Workspace Context Policy

- Active files are the default review and search scope.
- Ignored paths are historical, generated, runtime, or otherwise high-noise by default.
- OpenClaw agents should say when they intentionally include ignored paths in a review, search, or analysis pass.

## Active Source Of Truth

Treat these as active by default:

- `docs/core/ACTIVE_ARCHITECTURE.md`
- `docs/core/ACTIVE_INDEX.md`
- `README_LAYOUT.md`
- `hooks/`
- `scripts/`
- `systemd/`
- `automation/`
- `config/`
- `projects/router/`
- `projects/receipts/`
- `projects/ingredients/`
- `projects/market-signal-assistant/`
- `projects/veryfi/`
- `projects/localmodel/`
- `projects/home-ops/` (config + scripts; `projects/home-ops/state/` is ignored runtime state)
- `personal/*.md`
- `personal/index/*.md`
- `recall/`

## Ignore By Default

Do not load these in routine analysis unless the task explicitly needs history, generated artifacts, or runtime forensics:

- `archive/`
- `backups/`
- `projects/incubating/`
- `runtime/local/`
- `out/`
- `logs/`
- `memory/raw/`
- `memory/archive/`
- `personal/private/`
- `personal/private/assets/`
- `personal/private/properties/`
- `personal/inbox/`
- `personal/archive/`
- `/mnt/dropoff/Tori-Drop/`
- `recall/project-shorts/`  (retired project notes)
- `node_modules/`
- `.venv-*`
- `.tmp/`
- `tmp/`
- `__pycache__/`
- `*.sqlite`
- `*.db`
- `*.jsonl`
- `projects/resume/**/*.pdf`
- `**/*tax*`
- `**/*w2*`
- `**/*1099*`
- `**/*paystub*`
- `**/*pay-stub*`
- `**/*income*`
- `**/*ssn*`
- `**/*bank*`
- `**/*statement*`

Within active project roots, also ignore runtime-heavy workflow state by default:

- `projects/router/inbox/`
- `projects/router/done/`
- `projects/router/failed/`
- `projects/router/working/`
- `projects/router/manual/`
- `projects/receipts/inbox/`
- `projects/receipts/pending/`
- `projects/receipts/done/`
- `projects/receipts/failed/`
- `projects/receipts/commit_inbox/`
- `projects/receipts/commit_done/`
- `projects/receipts/commit_failed/`
- `projects/receipts/raw_text/`
- `projects/receipts/pending_by_group.json`
- `projects/receipts/receipt-ingest-state.json`
- `projects/ingredients/inbox/`
- `projects/ingredients/inprogress/`
- `projects/ingredients/done/`
- `projects/ingredients/failed/`
- `projects/ingredients/ingredients-check-state.json`
- `projects/veryfi/inbox/`
- `projects/veryfi/inprogress/`
- `projects/veryfi/done/`
- `projects/veryfi/failed/`
- `projects/veryfi/quarantine/`
- `projects/market-signal-assistant/runtime/`
- `projects/market-signal-assistant/state/`
- `projects/market-signal-assistant/reports/`
- `projects/market-signal-assistant/reviews/`
- `projects/market-signal-assistant/logs/`
- `projects/market-signal-assistant/.morning_brief.out`
- `projects/market-signal-assistant/.morning_brief.err`
- `projects/market-signal-assistant/.morning_brief.pid`

## Runtime Entry Docs

- Compact navigation index: [ACTIVE_INDEX.md](/home/tori/.openclaw/workspace/docs/core/ACTIVE_INDEX.md)
- Active runtime map: [ACTIVE_ARCHITECTURE.md](/home/tori/.openclaw/workspace/docs/core/ACTIVE_ARCHITECTURE.md)
- Layout and stable roots: [README_LAYOUT.md](/home/tori/.openclaw/workspace/README_LAYOUT.md)
- Agent quick pointer: [OPENCLAW.md](/home/tori/.openclaw/workspace/OPENCLAW.md)
- Music downloader capability contract: [MUSIC_DOWNLOADER_CAPABILITY.md](/home/tori/.openclaw/workspace/docs/core/MUSIC_DOWNLOADER_CAPABILITY.md)
- Private Docs v2 north-star: [PRIVATE_DOCS_V2_GOAL.md](/home/tori/.openclaw/workspace/docs/projects/private-docs-v2/PRIVATE_DOCS_V2_GOAL.md)

When files/dirs are added, moved, retired, archived, or generated, update this file,
`ACTIVE_INDEX.md`, `README_LAYOUT.md`, and the ignore files (`.gitignore`, `.ignore`, `.rgignore`).

## Governance Enforcement

These rules are checked, not just documented. Before completing any task that
adds/moves/retires directories or touches governance, read-order, or ignore
files, run the read-only audit:

`python3 tools/workspace_audit/workspace_audit.py`

It verifies the three ignore files stay in sync, the doc ignore lists are
represented in them, there are no duplicate governance docs, no undocumented
top-level directories, no broken path references in the routing docs, and that
`ARCHITECTURE_CONTRACT.md` still documents the required postflight fields.
`FAIL` must be resolved before completion; `WARN` is advisory drift. Add
`--verbose` for the full item list or `--json` for machine output.

`workspace_audit.py` is a **drift detector, not an architecture approval tool**.
A clean audit only means the known governance/path/reference checks pass — it
does **not** authorize broad cleanup, directory moves, runtime changes, or new
top-level directories. Any behavior/config/runtime change still follows
`ARCHITECTURE_CONTRACT.md` and the risky-change workflow.

When a new system/tool adds operator commands, status commands, pause/resume
commands, or runbook commands Sam may ask Tori about, update the existing
deterministic Tori/Signal operator command registry
(`tools/operator/operator_commands.py`) before completion. Do not leave command
knowledge only in README files, memory notes, or final reports.

For personal knowledge:
- use `personal/*.md` for routine recall
- use `personal/index/personal_index.md` first, then only the relevant summary file for assets/properties/personal recall
- use `personal/*.md` only when the user asks about resume, career, certifications, taxes, income, benefits, personal admin info, or profile/background
- use `personal/ASSETS.md` for diamond ring / jewelry appraisal / ring certificate questions
- use `personal/PROPERTIES.md` for 911 Fluvanna Rd / 2660 Annapolis Cir / property-document questions
- do not use personal recall for normal workspace questions
- treat `personal/inbox/`, `personal/private/`, `personal/archive/`, and `/mnt/dropoff/Tori-Drop/` as ignored by default
- inspect `personal/private/` only when a user explicitly asks for a task that requires private files, and say when private files are being used
- the normal personal recall path is: `Signal request -> personal/*.md summaries`
- `/mnt/dropoff/Tori-Drop/` document files route through Private Docs v2 with `projects/private-docs-v2/scripts/tori_drop_operator.py`; do not move document files into `personal/inbox/` for old processing.

## Canonical Runtime Paths

- Signal group receipt + ingredients ingress:
  [hooks/signal-group-router-enqueue/index.js](/home/tori/.openclaw/workspace/hooks/signal-group-router-enqueue/index.js)
- Receipt consumer:
  [scripts/receipt_ingest_worker.mjs](/home/tori/.openclaw/workspace/scripts/receipt_ingest_worker.mjs)
  via `openclaw-receipt-worker.service`
- Ingredients consumer:
  [scripts/ingredients_worker.mjs](/home/tori/.openclaw/workspace/scripts/ingredients_worker.mjs)
  via `openclaw-ingredients-worker.service`
- DM image router:
  [hooks/dm-image-router-enqueue/index.js](/home/tori/.openclaw/workspace/hooks/dm-image-router-enqueue/index.js)
  -> [scripts/router_worker.py](/home/tori/.openclaw/workspace/scripts/router_worker.py)

## Project Shorts — mixed status (read before touching anything "shorts")

- **Runtime/controller is ACTIVE/PROTECTED.** `shorts-workflow-controller` is a registered
  *protected* automation (`automation/REGISTRY.json`) with a live hook and script.
- **Only the old recall notes are retired** — relocated to `recall/project-shorts/` (ignored).
- **Do NOT archive or move** `shorts/`, `hooks/shorts-workflow-controller/`, or
  `scripts/shorts_lobster.sh` unless the protected automation is **explicitly retired first**.
- Seeing "retired shorts notes" does not mean the shorts runtime is retired. Verify
  `automation/REGISTRY.json` before relocating any shorts runtime piece.

## Quick Rule

If a task is about what actually runs, start with `docs/core/ACTIVE_ARCHITECTURE.md` and only descend into runtime/history trees when the active source trees are not enough.

If a file inside the active scope is clearly historical, generated, backup, or inactive and is safe to relocate, move it under `archive/runtime-cleanup/` instead of leaving it in the active trees.
