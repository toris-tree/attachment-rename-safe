# Active Architecture Map

Purpose: show what actually runs in this workspace, what receives external events, what
writes queues/state, what consumes those queues, and which files are historical-only.

## How to read this doc (measured vs historical)

Sections are tagged so an agent knows what to trust:

- **[MEASURED <date>]** — regenerated from live system state with the exact command
  shown. Trust it as of that date; re-measure before asserting current runtime state.
- **[DESIGN]** — the intended data-flow/architecture. Stable, but verify the named
  hook/script/service still exists before relying on it for a change.
- **[HISTORICAL]** — kept for context; not the current architecture.

Authority reminder (`MEMORY_DOCTRINE.md`): measured reality beats this doc. If live
state and this doc disagree, **the system is right and this doc is stale** — fix the doc.

---

## What Actually Runs — [MEASURED 2026-06-27]

Regenerated from:
`crontab -l` · `systemctl --user list-unit-files '*.service' --state=enabled` ·
`systemctl --user list-units '*.service' --state=running` ·
`systemctl --user list-timers --all`

### User crontab (TZ America/New_York)

- `0 1 * * *` and `30 7 * * *` -> `scripts/nightly_improvement_directive.sh`
- `15 8 * * *` -> `scripts/run_bill_email_detector.sh`
- `*/5 * * * *` -> `scripts/immich_tcp_watchdog.sh`
- `*/30 * * * *` -> `runtime/local/sia-low-token-bridge/sia_low_token_bridge.py --max=20`
- `0-59 22 * * *` -> `scripts/solomon_nightly_monitor.py --send`
- `@reboot` -> `projects/stem-games-hub/bin/ensure-stem-progress-server.sh`
- `@reboot` -> `projects/stem-games-hub/bin/ensure-hajin-progress-server.sh`

### Enabled + running user services

Core OpenClaw runtime:
- `openclaw-gateway.service` · `signal-cli-daemon.service`
- `openclaw-router-worker.service` · `openclaw-receipt-worker.service`
  · `openclaw-ingredients-worker.service` · `openclaw-veryfi-worker.service`

TTS bridges: `kokoro-tts-bridge.service` · `piper-tts-bridge.service`

Other live services:
- `lostark-bot.service` · `lostark-support-ingest.service` (Lost Ark bot = production canary)
- `sia-learning-worker.service` · `sia-watcher.service`
- `stem-games-player2.service`
- `session-migration.service` (enabled; oneshot — not continuously running)

### Enabled user timers (grouped; cadence in America/New_York)

**MSA — trading signal assistant**
- `market-signal-sentinel` (~5 min) · `msa-sentinel-escalation-check` (~5 min)
- `msa-alpha-simulation-worker-1` / `-2` (top of hour) · `msa-replay-autoloop` (~4 h) · `msa-alpha-nightly` (03:25)
- `msa-candidate-radar` (weekday 08:45) · `msa-market-alert-scan` (09:30) · `msa-market-alert-delivery` (09:38) · `msa-post-open-healthcheck` (09:45)
- `msa-universe-refresh` (16:50) · `msa-advisory` (17:15) · `msa-outcome-backfill` (17:30) · `msa-backfill-watchdog` (17:45)
- `msa-golden-timing-score` (18:30) · `msa-daily-operator-digest` (19:00) · `msa-pead-backfill` (20:20)
- `msa-monthly-review` (monthly) · `msa-etrade-reauth` (weekday 06:00, headed)

**Ops / maintenance / watchdogs**
- `openclaw-service-watchdog` (~3 min) · `openclaw-maint-daily-check` (00:07)
- `nightops-audit` (07:35) · `launchpadlib-cache-clean` (22:40) · `tori-comfort-backup` (weekly, Sun 03:17)

**Learning / proactive / improvement**
- `cls-loop` (06:30) · `pic-autoloop` (hourly) · `interaction-outcome-loop` (08:00) · `proactive-utility` (08:30)
- `ambient-followup-tick` (every 2 min) — delivers Sam's *punctual* reminders (exact-time / "in N min") on time via `tools/ambient_followup_tick.py --send`; soft day-part reminders stay on the heartbeat

**Ingestion / personal / calendar**
- `private-docs-v2-tori-drop-ingest` (02:40) · `gcal-spike-check` (~5 min)

**Home / host / location**
- `home-ops-probe` (~10 min) · `traccarpi-healthcheck` (~4 h) · `traccar-device-staleness-watchdog` (~30 min)

**Products / experiments**
- `lostark-support-worker` (~5 min) · `lostark-na-online` (weekly, Wed 06:30)
- `promo-engine-run-cycle` (18:10) · `lead-intake-run-cycle` (18:20)
- `dist-measure-daily-check` (09:00) · `dist-measure-day7` · `dist-measure-day14`

### Present on disk but DISABLED (not running)

- `cls-post-run-tldr` · `daily-9am-no-model-report` · `daily-briefing`
- `market-briefing-am` · `market-briefing-pm` · `openclaw-gateway-watchdog`
- `promptbox-nightly-signal-delivery` · `msa-alert-check` · `msa-alpha-snapshot-collector`
- `openclaw-guardrail` · `signal-group-enqueue-watchdog` · `signal-group-watchdog`

### Host healthcheck notes

- `traccarpi-healthcheck` -> `traccarpi-healthcheck.service`. Live target `cep@142.93.85.86:12311`; unattended SSH via `~/.ssh/id_ed25519_homeops`.

---

## External Event Entry Points — [DESIGN]

### Signal group ingress
- Canonical receipt + ingredients group ingress: `hooks/signal-group-router-enqueue/index.js`
- Group hard-suppression guard: `hooks/zz-signal-group-automation-only/index.js`

### Signal DM ingress
- DM image enqueue: `hooks/dm-image-router-enqueue/index.js`
- DM voice reply fast/legacy path: `hooks/signal-dm-voice-reply/index.js`
- Sam personal Tori DM router: `hooks/tori-dm-unified-router/index.js` ->
  `tools/tori_dm_router.py`. Music requests are handled by the scoped
  `tools/music_downloader.py` Zephy1 adapter, which may add/read/run only through
  the contracted queue wrappers; direct `run-download-queue.ps1` execution remains
  forbidden.

### Other external hooks
- Market link reply: `hooks/market-link-reply/index.ts`
- Owner calendar: `hooks/owner-calendar/index.js`
- Market assistant: `hooks/openclaw-market-assistant/index.js`
- Market thoughts: `hooks/market-thoughts-hook/index.js`
- Signal operator (read-only, deterministic) — `before_dispatch` priority 104:
  `plugins/operator-router/index.js` -> `tools/operator/operator_router.py`
  (+ `tools/operator/operator_commands.py`). NL status/health/reports + command discovery
  + allowlisted `run <system> <command>`; mutating commands fail closed. Live replies gated
  by BOTH `runtime/local/operator-router/ENABLE_LIVE_REPLIES` AND gateway env
  `OPERATOR_ROUTER_LIVE_CONFIRM=read-only-ok`; otherwise dry-run logs only.
  Regression gate: `tools/operator/acceptance_replay.py`.

---

## Canonical Signal Receipt Path — [DESIGN]

1. Signal group image arrives.
2. `hooks/signal-group-router-enqueue/index.js` writes a job into `projects/receipts/inbox/`.
3. Consumer: `scripts/receipt_ingest_worker.mjs` via `openclaw-receipt-worker.service`.
4. Review/commit state: `projects/receipts/pending/`, `pending_by_group.json`, `commit_inbox/`.
5. Commit consumer is also `scripts/receipt_ingest_worker.mjs`.

DM image path: `hooks/dm-image-router-enqueue/index.js` -> `projects/router/inbox/` ->
`scripts/router_worker.py` (`openclaw-router-worker.service`) -> classifies into
`projects/receipts/inbox/` or `projects/ingredients/inbox/`.

Legacy/overlap (not canonical): `hooks/receipt-ingest/`, `hooks/receipt-approve/`,
`hooks/receipt-total-override/`.

## Canonical Signal Ingredients Path — [DESIGN]

1. Signal group image -> `hooks/signal-group-router-enqueue/index.js` -> `projects/ingredients/inbox/`.
2. Consumer: `scripts/ingredients_worker.mjs` via `openclaw-ingredients-worker.service`.
3. OCR + ingredient check moves through `inprogress/` -> `done/` / `failed/`.

Legacy/overlap (not canonical): `hooks/ingredients-checker/index.js`.

## Queue and State Writers / Consumers — [DESIGN]

- Writers: `signal-group-router-enqueue` -> receipts/ingredients/commit inboxes;
  `dm-image-router-enqueue` -> `projects/router/inbox/`.
- State writers: `receipt_ingest_worker.mjs` (receipts pending/done/failed/commit_*),
  `ingredients_worker.mjs` (ingredients inprogress/done/failed), `router_worker.py`
  (downstream queues).
- Consumers: `openclaw-router-worker`, `openclaw-ingredients-worker`,
  `openclaw-receipt-worker`, `openclaw-veryfi-worker` (all enabled+running, measured above).
- `promptbox-nightly-signal-delivery.service` bridges Solomon/Promptbox nightly summaries
  to the Signal send path — **its timer is currently DISABLED** (see disabled list).

---

## Historical-Only or Non-Canonical Files — [HISTORICAL]

- Backup variants now under `archive/runtime-cleanup/`:
  `signal-dm-voice-reply.bak.*`, `ingredients-checker/index.js.bak`,
  `zz-signal-group-automation-only/index.js.bak`.
- Registry-historical automations (in `automation/REGISTRY.json` for history, not current):
  `daily-9am-no-model-report`, `daily-briefing`, `gateway-watchdog`, `market-briefing-am/pm`,
  `market-holdings-assistant`, `market-thoughts-hook`, `msa-extreme-golden-telegram-alerts`,
  `msa-live-signal-alerts`.

## Workspace Scope Notes

- `projects/router/`, `projects/receipts/`, `projects/ingredients/`, `projects/veryfi/`
  are active workflow roots, but most children are queue/result state, not source.
- `projects/market-signal-assistant/` is an active source root, but `runtime/`, `state/`,
  `reports/`, `reviews/`, `logs/`, `.morning_brief.*` are generated/runtime — ignore in
  routine review unless the task is operational or forensic.

## Quick Interpretation

- Receipt + ingredients workflows are queue-based; the shared router hook is the canonical
  group ingress, not the older per-workflow hooks. Both pipelines are live.
- The run-state above is large and MSA-heavy: ~40 enabled timers, most under MSA. When a
  task is "what runs / why did X fire", start here; when it's "how is X wired", use the
  [DESIGN] sections; for "why was X built this way", use the Claude memory index.
- This map's run-state was last measured 2026-06-27. Re-measure (don't trust) for any
  operational decision after that date.
