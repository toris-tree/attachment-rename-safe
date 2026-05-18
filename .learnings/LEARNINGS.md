# Learnings Log

Captured learnings, corrections, and discoveries. Review before major tasks.

---
## [LRN-20260512-003] best_practice

**Logged**: 2026-05-12T17:05:00-04:00
**Priority**: high
**Status**: pending
**Area**: config

### Summary
For low-cost OpenClaw memory, use a local embedding backend for semantic recall and keep durable memory quality high by narrowing indexed content to curated summaries instead of raw logs.

### Details
Zephyrus Ollama with `qwen3-embedding:0.6b` works as a no-hosted-token embedding backend for OpenClaw memory search, and OpenClaw now reports embeddings ready with 1024-dimension vectors. However, config-only narrowing may not fully override the built-in memory source scope; legacy markdown under `memory/` can still be swept into the index. The clean long-term pattern is: tiny root `MEMORY.md`, curated `memory/daily/*.md`, raw JSONL excluded, and migration of old flat memory markdown out of the indexed path when strict scope matters.

### Suggested Action
Keep local embeddings on Ollama with `fallback=none`, maintain strong executive summaries, and later migrate legacy `memory/*.md` files out of the indexed path so semantic recall stays high-signal and low-token.

### Metadata
- Source: conversation | config_validation
- Related Files: TOOLS.md, AGENTS.md, memory/README.md
- Tags: memory, ollama, embeddings, token-efficiency, retrieval

---
## [LRN-20260512-002] best_practice

**Logged**: 2026-05-12T13:20:00-04:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
When MSA classification semantics change, record both the rule change and the audit reason in a dedicated project note so future recalibration does not silently drift back.

### Details
The MSA golden category drifted away from Sam's intended meaning because the system had rule changes, report wording, and internal state behavior without one durable calibration note tying them together. Future reviews need a stable place that explains why specific bars were tightened and what regressions must not be reintroduced.

### Suggested Action
Keep a dated calibration note for major MSA policy changes and update it whenever the actionable-golden bar, discovery scope, or delivery semantics are changed.

### Metadata
- Source: conversation | user_feedback
- Related Files: projects/market-signal-assistant/docs/golden-calibration-2026-05-12.md
- Tags: msa, calibration, documentation, regression-prevention

---
## [LRN-20260512-001] correction

**Logged**: 2026-05-12T12:58:00-04:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
MSA morning radar must never use a golden label unless the setup is truly actionable-golden under the stricter engine.

### Details
The morning report labeled non-actionable momentum names as `GOLDEN_CANDIDATE`, which overstated conviction and violated Sam's intended meaning of the golden category. Sam's rule is that golden is reserved for actual high-conviction actionable setups, not merely strong watchlist names. The morning radar should use neutral watchlist wording and defer all golden labeling to the stricter actionable-golden path.

### Suggested Action
Remove golden labels from `candidate_radar.py`, keep the morning report in watchlist language only, and later review the scoring matrix against stricter institutional-style criteria before trusting high-conviction labels.

### Metadata
- Source: conversation | user_feedback
- Related Files: projects/market-signal-assistant/scripts/candidate_radar.py, projects/market-signal-assistant/scripts/pending_signal_alerts.py, projects/market-signal-assistant/config/extreme_golden_policy.json
- Tags: msa, morning-report, classification, golden, correction

---
## [LRN-20260314-001] best_practice

**Logged**: 2026-03-14T10:15:49-04:00
**Priority**: high
**Status**: promoted
**Area**: infra
**Promoted**: .agents/skills/self-improvement/SKILL.md, .agents/skills/self-improvement/references/backup-maintenance.md

### Summary
Backup maintenance should be one standardized workflow: create/copy archives, verify `/mnt/d/openclaw-backups`, and append a structured daily-memory entry.

### Details
The repo already defines that every backup, manual or automatic, must be verified with `ls -lh` against `/mnt/d/openclaw-backups` and recorded in the daily memory file. That contract is currently split across multiple places: `scripts/openclaw_backup_to_d.sh` creates and copies archives, `scripts/verify_backups.sh` performs a separate verification pass, and the daily memory file records backup activity manually. This is a recurring maintenance pattern, not a one-off task, so it should be standardized behind one reusable runner and one logging format.

### Suggested Action
Create one backup-maintenance workflow that owns archive creation/copy, verification, and memory append, then document that contract in the local self-improvement skill.

### Metadata
- Source: simplify-and-harden
- Related Files: USER.md, scripts/openclaw_backup_to_d.sh, scripts/verify_backups.sh, memory/2026-02-24.md, memory/2026-03-13.md
- Tags: backups, maintenance, automation, memory
- Pattern-Key: maintenance.backup_contract
- Recurrence-Count: 3
- First-Seen: 2026-02-24
- Last-Seen: 2026-03-14

### Resolution
- **Resolved**: 2026-03-14T10:20:35-04:00
- **Commit/PR**: uncommitted workspace changes
- **Notes**: Standardized the workflow in `scripts/backup_maintenance.sh`, kept wrapper entrypoints stable, and promoted the contract into the local self-improvement skill reference.

---

## [LRN-20260327-001] correction

**Logged**: 2026-03-27T22:29:00.039335+00:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
Bill email detector must prioritize due-labeled amounts and ignore policy/limit dollar figures.

### Details
Parser previously captured first dollar value in HTML emails, causing false amount extraction (e.g., $500 card limit instead of Balance Due $123.10).

### Suggested Action
Use context-aware extraction: prefer amounts near 'Balance Due/Amount Due/Total Due'; penalize contexts like 'maximum payment' and 'fee'.

### Metadata
- Source: user_feedback
- Related Files: scripts/bill_email_detector.py
- Tags: parsing, bills, gmail, sheets

---
## [LRN-20260329-001] correction

**Logged**: 2026-03-29T07:49:35-04:00
**Priority**: high
**Status**: pending
**Area**: config

### Summary
When the user previously assigned a background task, do not later answer status questions as if no investigation was done; either do the work proactively or clearly report real progress.

### Details
User expected ongoing investigation of the Signal double-message issue from an earlier instruction loop. In this session, I answered a status question with a generic runtime status and then admitted I had not investigated the issue. That broke trust because the expected task ownership was to continue or check the assigned work before replying.

### Suggested Action
For status questions in control/admin contexts, first verify whether there is a pending user-requested investigation and report concrete progress on that task before giving generic session/runtime status.

### Metadata
- Source: conversation | user_feedback
- Related Files: AGENTS.md, MEMORY.md
- Tags: status, task-tracking, follow-through

---
## [LRN-20260329-004] correction

**Logged**: 2026-03-29T08:46:08-04:00
**Priority**: high
**Status**: pending
**Area**: config

### Summary
Do not implement speculative routing/policy changes on the Signal voice path without first proving the target ownership path; a bad "lean fast mode" change reintroduced duplicate responses.

### Details
User reported that after my recent change, Signal voice replies went back to two responses on different topics. The earlier duplicate fix had likely worked, but my later unproven change broke behavior again. For this issue, I must validate the exact path and expected effect before changing live behavior.

### Suggested Action
Freeze speculative changes, revert the last risky Signal agent policy change, and only proceed with fixes that are directly tied to verified runtime evidence.

### Metadata
- Source: conversation | user_feedback
- Related Files: /home/tori/.openclaw/openclaw.json
- Tags: signal, regression, troubleshooting, change-control

---
## [LRN-20260415-001] correction

**Logged**: 2026-04-15T15:18:09.570632-04:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
When fixing the Lost Ark bot, verify the actual runtime entrypoint and deployment path before assuming edits to one duplicate file are live.

### Details
The user reported /raids still showed duplicate Serca entries after a logic fix. The repo contains both `index.js` and `src/index.js`. I patched `src/index.js` based on `package.json`, but the running bot may still be using `index.js` or may not have been restarted. I should verify the active process/runtime path before claiming the fix is live.

### Suggested Action
Patch both relevant entrypoints or confirm the running process command, then restart/redeploy and verify behavior against the live bot.

### Metadata
- Source: user_feedback
- Related Files: discord-lostark-bot/package.json, discord-lostark-bot/index.js, discord-lostark-bot/src/index.js
- Tags: correction, runtime, deployment

---

## [LRN-20260421-001] correction

**Logged**: 2026-04-21T19:29:07.441617+00:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
Lost Ark `/toonedit` had drifted from expected UX: case-sensitive lookup, no toon autocomplete, and live raids panel not reliably refreshed after edits.

### Details
The user expected `/toonedit` toon matching to be case-insensitive and to offer autocomplete from their toon list. The command still used an exact-case DB lookup and lacked autocomplete on the `toon` option. Also, after iLevel edits, the already-open `/raids` panel did not reliably reflect the updated toon state in the user's flow.

### Suggested Action
For user-facing name selectors, keep lookup case-insensitive and wire autocomplete anywhere toon names are typed. After roster mutations, refresh tracked raids messages immediately.

### Metadata
- Source: user_feedback
- Related Files: discord-lostark-bot/src/commands.js, discord-lostark-bot/src/db.js, discord-lostark-bot/src/index.js
- Tags: lostark, discord, autocomplete, case-insensitive, live-refresh

---

## [LRN-20260422-001] correction

**Logged**: 2026-04-23T02:02:53+00:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
When a user asks to fix a single Lost Ark toon display issue, avoid changing global raid ordering without explicit approval.

### Details
A global raid-ordering change was applied while investigating Jubaall showing A3 instead of A4. The user only wanted the single affected toon fixed, and the global change altered everyone else's raid display.

### Suggested Action
Prefer the narrowest-scope fix first for user-specific bot display issues; confirm before changing shared ordering logic.

### Metadata
- Source: user_feedback
- Related Files: discord-lostark-bot/src/index.js
- Tags: lostark, scope-control, regressions

---
## [LRN-20260504-001] best_practice

**Logged**: 2026-05-04T20:16:00Z
**Priority**: medium
**Status**: pending
**Area**: automation

### Summary
Recall anchor sync should collapse project trees to a few stable top-level/context pointers, not enumerate generated archives, backup directories, databases, or every source file.

### Details
During the recall anchors cron run, a broad path scan initially added too many market-signal-assistant bullets, including backup copies and Zone.Identifier files. The README contract is pointer-level and terse.

### Suggested Action
For recurring sync automation, filter out `*:Zone.Identifier`, archives, backup directories, SQLite/state files, and prefer root README/report/install/CLI entrypoints for projects.

### Metadata
- Source: error
- Related Files: recall/README.md, recall/.anchors-sync.json
- Tags: recall, cron, anchors, dedupe
- Pattern-Key: recall.anchor_sync_terse
- Recurrence-Count: 1
- First-Seen: 2026-05-04
- Last-Seen: 2026-05-04

---

## [LRN-20260504-001] knowledge_gap

**Logged**: 2026-05-04T22:10:00Z
**Priority**: high
**Status**: pending
**Area**: automation/plugins

### Summary
OpenClaw internal `message:preprocessed` hooks are observation/preprocess only and do not suppress the normal agent reply.

### Details
A Signal market command (`thoughts on TICKER`) was implemented with an internal hook using `event.context.reply(output)`, but the main LLM still replied. The suppressing path needs an in-process plugin claiming hook such as `before_dispatch`/`reply_dispatch` returning `{ handled: true, text }`; installing a local plugin may also require avoiding dangerous-code install scans (e.g. `child_process`).

### Suggested Action
For future channel command routers, use plugin claiming hooks and verify `openclaw plugins inspect <id>` shows `Status: loaded` before asking the user to retest.

### Metadata
- Source: user_feedback
- Related Files: plugins/market-thoughts-router/index.js, hooks/market-thoughts-hook/index.js
- Tags: openclaw, hooks, plugins, signal, duplicate-replies

---

## [LRN-20260504-telegram-group-id-from-migration-log] best_practice

**Logged**: 2026-05-04T20:22:00-04:00
**Priority**: medium
**Status**: pending
**Area**: ops

### Summary
New Telegram group IDs can appear in gateway journal logs as migration events even when the group is not yet allowlisted.

### Details
When Sam created `MSA Alerts`, OpenClaw did not surface a chat session because the new group was not configured. `journalctl --user -u openclaw-gateway.service --since ...` showed: `Group migrated: "MSA Alerts" -5286633074 → -1003410264430`, which revealed the usable supergroup chat ID.

### Suggested Action
When a Telegram group mention is not reaching Tori, check gateway journal logs for `Group migrated` and use the `-100...` migrated ID in `channels.telegram.groups` and outgoing message targets.

### Metadata
- Source: conversation
- Related Files: /home/tori/.openclaw/openclaw.json
- Tags: telegram, group-id, openclaw

---

## [LRN-20260504-TRADABILITY-STATUS] correction

**Logged**: 2026-05-04T22:27:00-04:00
**Priority**: high
**Status**: applied
**Area**: backend

### Summary
MSA top-level `state_vector.tradability_status` must be sourced from `contexts.tradability.status`, not hardcoded.

### Details
Sam caught a contradiction where top-level `tradability_status` could say `TRADABLE` while the nested tradability context said `BLOCKED`. This risks downstream resolver/brief/alert code treating blocked symbols as tradable.

### Suggested Action
Keep derived top-level state fields synchronized with canonical context fields, and add verification assertions when touching state-vector code.

### Metadata
- Source: user_feedback
- Related Files: projects/market-signal-assistant/live/state_machine.py
- Tags: msa, signal-policy, state-vector, consistency

---

## [LRN-20260504-TRADABILITY-UNKNOWN] correction

**Logged**: 2026-05-04T22:45:00-04:00
**Priority**: high
**Status**: applied
**Area**: backend

### Summary
Missing tradability reference data must be `UNKNOWN`, not `BLOCKED`.

### Details
Sam caught tests where obvious mega-cap tickers like AMD/NVDA/MSFT/AMZN were marked `BLOCKED (TRADABILITY_BLOCKED)` because missing exchange/market-cap/average-volume metadata was coerced to `None/0` and compared against thresholds. Missing data is not evidence of low liquidity, OTC, or microcap status.

### Suggested Action
Only use `TRADABILITY_BLOCKED` for confirmed bad tradability. Treat missing exchange/market-cap/volume as `UNKNOWN` and expose `TRADABILITY_UNKNOWN` as uncertainty.

### Metadata
- Source: user_feedback
- Related Files: projects/market-signal-assistant/discovery/tradability_filter.py, projects/market-signal-assistant/config/state_priority_matrix.json, projects/market-signal-assistant/live/signal_policy.py
- Tags: msa, tradability, missing-data, fail-closed

---

## [LRN-20260504-BRIEF-NOISE] correction

**Logged**: 2026-05-04T22:50:00-04:00
**Priority**: medium
**Status**: applied
**Area**: UX

### Summary
MSA briefs should separate data uncertainty from decision reasons and avoid legacy-state noise.

### Details
Sam clarified that `Tradability Unknown` should not appear in Reasons; it belongs under `Data note`. Briefs should deduplicate equivalent reason meanings and should not show confusing labels like `BLOCKED (TRIGGERED)`.

### Suggested Action
Use canonical `signal_state` as the header, map raw reason keys/codes to one human phrase per concept, and keep metadata/data-quality caveats in a dedicated `Data note` section.

### Metadata
- Source: user_feedback
- Related Files: projects/market-signal-assistant/live/brief_formatter.py
- Tags: msa, ux, brief-formatting, signal-reasons

---

## [LRN-20260506-001] best_practice

**Logged**: 2026-05-06T08:20:00Z
**Priority**: medium
**Status**: pending
**Area**: automation

### Summary
Recall anchor sync must exclude generated runtime/report artifacts and normalize relative paths before appending bullets.

### Details
A broad workspace scan can mistake generated files like `projects/.../reports/cycle-*.json` and `runtime/local/*` for stable context anchors. It can also duplicate existing bullets by mixing relative paths with `~/.openclaw/workspace/...` paths.

### Suggested Action
For future recall anchor syncs, canonicalize paths first, filter out reports/runtime/cache/log artifacts, and only then compare against existing canonical bullets.

### Metadata
- Source: error
- Related Files: recall/README.md, recall/.anchors-sync.json
- Tags: recall, anchors, automation, cleanup
- Pattern-Key: recall.anchor_sync_filtering
- Recurrence-Count: 1
- First-Seen: 2026-05-06
- Last-Seen: 2026-05-06

---

## [LRN-20260506-001] best_practice

**Logged**: 2026-05-06T14:20:00Z
**Priority**: medium
**Status**: pending
**Area**: docs

### Summary
Recall anchor sync should dedupe by canonical anchor path/command, not by full bullet text.

### Details
A recall sync pass extracted path references from changed workspace files and initially appended semantic duplicates because existing bullets used different descriptions. Future syncs should keep a canonical set of anchors (the backticked path/command), skip broad workspace/memory/data pointers unless explicitly stable and new, and exclude provider/cache/generated paths before writing.

### Suggested Action
Update future recall-anchor sync scripts to dedupe by the backticked anchor value and maintain a strict allowlist for new anchors.

### Metadata
- Source: error
- Related Files: recall/README.md, recall/.anchors-sync.json
- Tags: recall, dedupe, cron
- Pattern-Key: recall.anchor_canonical_dedupe
- Recurrence-Count: 1
- First-Seen: 2026-05-06
- Last-Seen: 2026-05-06

---

## [LRN-20260507-001] correction

**Logged**: 2026-05-07T08:08:00-04:00
**Priority**: high
**Status**: pending
**Area**: reliability

### Summary
MSA must surface missing required signal data as a reliability/data-gap alert, not bury it behind normal signal language.

### Details
Sam correctly pointed out that perfect signal logic is useless if MSA lacks required inputs. The holdings report showed every active holding as `ENTRY_BLOCKED` because bid/ask quote metadata was missing, while the report still used normal `Caution` / `Risk signal detected` wording. Missing bid/ask is not evidence of a true entry block; it is an unassessed execution-data gap.

### Suggested Action
For MSA and similar systems, explicitly track required inputs, label missing inputs as `DATA_INCOMPLETE`, notify on recurring/source-wide gaps, and avoid confident-looking setup/entry labels until the data source is fixed or intentionally waived.

### Metadata
- Source: user_feedback
- Related Files: projects/market-signal-assistant/live/execution_context.py, projects/market-signal-assistant/live/state_machine.py, projects/market-signal-assistant/scripts/pending_signal_alerts.py
- Tags: msa, data-quality, fail-closed, alerts

---

## [LRN-20260508-001] correction

**Logged**: 2026-05-08T08:23:00-04:00
**Priority**: high
**Status**: pending
**Area**: automation/reports

### Summary
Sam corrected that the MSA morning report is not useful enough: after 4 days it has produced zero useful tickers.

### Details
MSA was described/evaluated as partially useful, but Sam's actual outcome measure is whether it surfaces strong actionable ticker candidates. Inspection showed current 15-minute MSA alert scans only cover `watchlist + active_holdings` (11 symbols: 3 watchlist + 8 holdings), not a broad market opportunity universe. Morning report content therefore cannot reliably produce new useful tickers.

### Suggested Action
Treat “report usefulness” as candidate discovery quality. Fix MSA by adding a broader discovery universe/screener and making morning reports rank fresh actionable candidates with evidence, not just holdings status/data gaps.

### Metadata
- Source: user_feedback
- Related Files: projects/market-signal-assistant/live/market_signal.py, projects/market-signal-assistant/config/watchlist.json, projects/market-signal-assistant/scripts/pending_signal_alerts.py
- Tags: msa, morning-report, market-scanner, usefulness

## [LRN-20260510-001] correction

**Logged**: 2026-05-10T19:52:00-04:00
**Priority**: high
**Status**: pending
**Area**: config

### Summary
OpenAI OAuth seat shortcuts are not the same as Gateway auth-profile failover.

### Details
Sam expected the `oc2 -> oc3 -> oc1` instruction to automatically switch seats before oc2 depleted. Investigation showed the instruction was recorded in USER/TOOLS/MEMORY as operational guidance, but the running Gateway uses auth profiles in `~/.openclaw/agents/main/agent/auth-profiles.json` and config `auth.profiles`/`auth.order`. The `oc3` shell shortcut (`openclaw --profile seat3`) launches isolated OpenClaw state and does not automatically add that OAuth account to the already-running main Gateway. On 2026-05-10 19:14 EDT, oc2 (`hopejoycep@proton.me`) hit a ChatGPT usage limit and the Gateway surfaced a rate-limit error. The oc3 config entry was only added later around 19:36 EDT, so pre-depletion handoff could not have happened.

### Suggested Action
If Sam wants automated seat preference inside the running Gateway, configure explicit `auth.order.openai-codex` with Gateway auth profile IDs and/or add a proactive usage monitor. Do not describe `oc1/oc2/oc3` shell shortcuts as sufficient for automatic Gateway failover.

### Metadata
- Source: user_feedback
- Related Files: USER.md, TOOLS.md, MEMORY.md, ~/.openclaw/openclaw.json, ~/.openclaw/agents/main/agent/auth-profiles.json
- Tags: openclaw, oauth, auth-profiles, seat-rotation, quota

---

## [LRN-20260510-001] correction

**Logged**: 2026-05-10T21:16:00-04:00
**Priority**: high
**Status**: pending
**Area**: automation

### Summary
When creating or converting automations, run the workspace automation candidate/preflight/register path before enabling timers/services, not after.

### Details
I converted two model-waking OpenClaw cron workflows into systemd no-model timers first, then checked the automation protocol after Sam asked. The correction was to create candidate JSON files, run `scripts/new_automation.sh check/apply`, fix preflight blockers, and register the supplemental automations in `automation/REGISTRY.json` plus `automation/CHANGELOG.jsonl`.

### Suggested Action
Before future automation changes: read `automation/BOOTSTRAP_RULES.md` / use `scripts/new_automation.sh template <id>`, fill candidate JSON, run `check`, then `apply`, and only then enable runtime schedules.

### Metadata
- Source: user_feedback
- Related Files: automation/daily-9am-no-model-report.json, automation/msa-sentinel-escalation-check.json, scripts/new_automation.sh
- Tags: automation-protocol, preflight, systemd, cron

---

## [LRN-20260511-001] best_practice

**Logged**: 2026-05-11T14:45:00-04:00
**Priority**: high
**Status**: pending
**Area**: automation

### Summary
Expiring third-party OAuth used by deterministic automations should write a local status file and surface one cooldowned reminder instead of silently degrading data quality.

### Details
MSA's E*TRADE quote token expired a few days after auth, but the quote helper just returned HTTP 401/token_expired and the normal scan path degraded into missing bid/ask without a clear proactive reminder. That made the problem visible only after signal quality had already suffered. For low-token automations, the right pattern is deterministic status persistence (`runtime/local/.../status.json`) plus a single cooldowned alert or morning-report note, not an agent/model review loop.

### Suggested Action
When a provider auth or integration can expire, persist machine-readable status on success/failure/expiry and let existing no-model alert/report jobs surface it once per cooldown window.

### Metadata
- Source: simplify-and-harden
- Related Files: projects/market-signal-assistant/live/providers/etrade.py, projects/market-signal-assistant/scripts/pending_signal_alerts.py, scripts/daily_9am_no_model_report.py
- Tags: oauth, msa, deterministic-alerts, low-token
- Pattern-Key: harden.expiring_oauth_status_reminder
- Recurrence-Count: 1
- First-Seen: 2026-05-11
- Last-Seen: 2026-05-11

---
## [LRN-20260518-001] correction

**Logged**: 2026-05-18T10:28:30-04:00
**Priority**: medium
**Status**: pending
**Area**: infra

### Summary
When a user references a report by time window, verify the exact service name before investigating; "post-open 9:45" and "PM market briefing" are distinct flows.

### Details
I initially checked the PM market briefing path when Sam meant the 9:45 AM post-open healthcheck. The correct target was `msa-post-open-healthcheck.service`, not `market-briefing@pm.service`.

### Suggested Action
For report-failure requests, confirm the exact timer/service from the user’s wording and nearby schedule before diagnosing cause.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/scripts/msa_post_open_healthcheck.py
- Tags: correction, service-identification, msa

---
## [LRN-20260518-002] correction

**Logged**: 2026-05-18T12:09:30-04:00
**Priority**: high
**Status**: pending
**Area**: infra

### Summary
When I identify an automation race that can recur, I should fix it immediately if the user has asked for operational recovery, not just report it as a future cleanup item.

### Details
MSA delivery repeatedly skipped because it collided with the scan lock. I summarized it as “next cleanup” even though it was an obvious production automation defect. Sam correctly called out that it should have been fixed as common sense.

### Suggested Action
For live automation incidents, after confirming the root cause, apply a small safe hardening change in the same turn when the user has authorized recovery: adjust schedules, add timeouts, or convert skip-on-lock to bounded wait as appropriate.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/scripts/msa_market_alert_delivery.sh, /home/tori/.openclaw/workspace/scripts/msa_market_alert_scan.sh
- Tags: correction, automation, incident-response, msa

---
