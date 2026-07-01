# Learnings Log

Captured learnings, corrections, and discoveries. Review before major tasks.

---
## [LRN-20260604-001] best_practice

**Logged**: 2026-06-04T11:49:06Z
**Priority**: medium
**Status**: pending
**Area**: infra

### Summary
After finishing E*TRADE OAuth, verify quotes sequentially, not in parallel with the token exchange.

### Details
During E*TRADE reauth on 2026-06-04, the `finish` command returned `{"status":"authorized"}`, but a quote command started in parallel still came back `HTTP 401 {"Error":{"message":"oauth_problem=token_expired"}}`. A second quote run after the exchange completed succeeded and updated runtime status to `ok`. The failure was a sequencing artifact from checking the quote too early, not an actual bad verifier or broken token.

### Suggested Action
For future E*TRADE reauth flows, run `scripts/etrade_oauth.py finish <VERIFIER>` first, wait for it to complete, then run `scripts/etrade_oauth.py quote <SYMBOL>` as a separate verification step. Do not interpret a parallel quote failure as a true reauth failure.

### Metadata
- Source: error
- Related Files: /home/tori/.openclaw/workspace/projects/market-signal-assistant/scripts/etrade_oauth.py, /home/tori/.openclaw/workspace/projects/market-signal-assistant/live/providers/etrade.py, /home/tori/.openclaw/workspace/runtime/local/market-signal-assistant/etrade/status.json
- Tags: etrade, oauth, sequencing, verification, msa
- Pattern-Key: verify.etrade_oauth_sequentially

---
## [LRN-20260602-001] best_practice

**Logged**: 2026-06-02T17:10:00-04:00
**Priority**: high
**Status**: pending
**Area**: infra

### Summary
For Zephyrus document summarization, avoid remote Windows shell wrappers around `ollama run`; use an SSH tunnel to the Ollama HTTP API, disable thinking, and chunk large files.

### Details
The original Zephyrus summary attempts failed for three distinct reasons: the remote Windows `pwsh/cmd` wrapper was brittle, `qwen3:4b` consumed tokens in reasoning mode instead of answering, and single-shot summaries of the full Traccar migration runbook could stall or crash the model runner. The reliable path was: open an SSH tunnel from WSL to Zephyrus `127.0.0.1:11434`, call `/api/generate` locally over HTTP, pass `"think": false`, prefer `qwen2.5vl:7b` over `qwen3:4b` for this workflow, and chunk large documents before a final merge pass.

### Suggested Action
Reuse `scripts/zephyrus_summarize_file.py` for future Zephyrus summaries instead of ad hoc remote shell commands. If a request hangs, first clear stale Ollama workers (`ollama ps`, then stop or kill the stuck worker) before retrying.

### Metadata
- Source: simplify-and-harden
- Related Files: /home/tori/.openclaw/workspace/scripts/zephyrus_summarize_file.py
- Tags: zephyrus, ollama, summarization, ssh-tunnel, windows-shell, chunking
- Pattern-Key: harden.zephyrus_summary_pipeline

---
## [LRN-20260529-001] correction

**Logged**: 2026-05-29T13:21:12-04:00
**Priority**: high
**Status**: pending
**Area**: infra

### Summary
When a user says a Signal message was ignored, first prove whether the message reached the Signal agent session before treating it as a reply-decision failure.

### Details
Today the user said an earlier Signal message was ignored. Session inspection showed the Signal agent (`signal-fast52`) only had one direct-message session on 2026-05-29, and its first provable user message arrived at `2026-05-29T14:03:21.792Z`, which did receive a reply. There was no earlier Signal-direct message visible in the Signal agent session logs, and no `openclaw-gateway.service` or `signal-cli-daemon.service` journal entries around `2026-05-29 13:19 EDT`. That means the correct diagnosis is "the earlier message did not reach the agent/session path I can prove," not "the assistant consciously ignored it."

### Suggested Action
For future Signal-missed-message investigations:
1. Check `~/.openclaw/agents/signal-fast52/sessions/*.jsonl` first.
2. If the message is absent there, treat it as intake/routing loss until proven otherwise.
3. Only call it an ignore/decision issue if the user message is present in the session transcript and no reply path followed.

### Metadata
- Source: conversation | user_feedback
- Related Files: /home/tori/.openclaw/agents/signal-fast52/sessions, /home/tori/.openclaw/agents/main/sessions, .learnings/LEARNINGS.md
- Tags: signal, routing, sessions, troubleshooting, correction

---
## [LRN-20260520-002] correction

**Logged**: 2026-05-20T09:05:00-04:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
MSA needs a separate contrarian-catalyst lane so weak momentum does not automatically become either strong entry or strong exit when the real posture should be cautious hold/starter.

### Details
Sam explicitly reframed the decision model: quality growth, momentum, risk, and contrarian catalysts should not be collapsed into one score. BILL was the concrete failure case — the old logic wanted to classify it as a strong exit after previously leaning too bullish, when the better stance was "catalyst still live, but wait for confirmation before full size." The safer pattern is to compute a dedicated contrarian catalyst score, then use lane-based mapping so names with mixed quality-growth plus strong catalysts can land in `CATALYST_HOLD` or `SPECULATIVE_STARTER` instead of oscillating between entry and exit extremes.

### Suggested Action
Keep the contrarian catalyst lane separate from the quality-growth and momentum lanes, preserve hard-risk overrides for confirmed breakdowns, and use manual ticker-specific catalyst inputs when the data provider stack does not yet expose buyback/activist/guide metrics directly.

### Metadata
- Source: conversation | user_feedback
- Related Files: projects/market-signal-assistant/live/candidate_quality.py, projects/market-signal-assistant/live/morning_brief.py, projects/market-signal-assistant/scripts/candidate_radar.py, projects/market-signal-assistant/config/contrarian_catalyst_overrides.json
- Tags: msa, catalysts, bill, classification, correction

---
## [LRN-20260520-001] correction

**Logged**: 2026-05-20T07:55:00-04:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
MSA holding exit alerts must not reuse entry-candidate failure logic as if it were a full-position sell signal.

### Details
Sam flagged that AMZN, C, and GOOGL were reported with 100%/100%/90% strong exit signals even though the underlying evidence did not justify that conviction. The root issue was twofold: candidate-quality `FAILED_BREAKOUT_AVOID` could be triggered merely by being below a rolling pivot while RS weakened, even without a real recent breakout close above that pivot; and the holdings exit score then double-counted that category plus short-term weakness, producing exaggerated sell confidence. Holding exits need a stricter contract than candidate entries: confirmed recent breakout failure, loss of deeper support, weak RS, or structural breakdown — not just "no longer a great new entry."

### Suggested Action
Keep failed-breakout detection tied to an actual recent close above a prior pivot, and keep holding exit scoring focused on structural damage (50d loss, weak RS, confirmed breakdown) instead of generic entry-quality deterioration.

### Metadata
- Source: conversation | user_feedback
- Related Files: projects/market-signal-assistant/live/candidate_quality.py, projects/market-signal-assistant/scripts/candidate_radar.py, projects/market-signal-assistant/tests/test_candidate_quality.py, projects/market-signal-assistant/tests/test_candidate_radar.py
- Tags: msa, exits, holdings, failed-breakout, correction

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
## [LRN-20260617-001] correction

**Logged**: 2026-06-17T09:08:23-04:00
**Priority**: high
**Status**: pending
**Area**: frontend

### Summary
When adapting an existing student game bundle, do not report a copied clone as the finished solution if the user asked for a custom curriculum and UX.

### Details
On the Hasung `player2` work, the first pass leaned too literally on the `player1` clone and described the copy before the app had truly been rebuilt around Hasung's grade-level goals. The user explicitly expected `player1` to be used only for architecture and progress conventions, not as the learning experience itself. The safer pattern is: use the old bundle as scaffolding only, rebuild the content and interface before claiming completion, and make that distinction explicit in status updates.

### Suggested Action
For future student-app or clone-derived tasks, describe the cloned state as temporary scaffolding, verify the required custom content/UI is actually implemented, and only then report the work as done.

### Metadata
- Source: conversation | user_feedback
- Related Files: /home/tori/.openclaw/workspace/projects/stem-games-hub/deploy/player2, /home/tori/.openclaw/workspace/projects/stem-games-hub/deploy/player1
- Tags: correction, ux, cloning, status-reporting, stem-games-hub
- Pattern-Key: clarify.clone_vs_final_delivery

---
## [LRN-20260617-002] best_practice

**Logged**: 2026-06-17T10:12:29-04:00
**Priority**: medium
**Status**: pending
**Area**: infra

### Summary
Cloudflare Pages deploys from a non-interactive shell need a configured `CLOUDFLARE_API_TOKEN`; local artifact rebuild alone does not publish.

### Details
While updating `lostark.cepcar.top`, Wrangler was present but unauthenticated and reported that non-interactive use requires `CLOUDFLARE_API_TOKEN`. Rebuilding the local static bundle and the `/mnt/dropoff/lostark-raid-bot-site.zip` upload artifact succeeded, but the live URL still returned the HTML fallback rather than the new image because no authenticated publish path was available from this shell.

### Suggested Action
For future Cloudflare static-site updates, either keep a workspace-approved deploy token available to Wrangler or document the exact manual upload handoff so “rebuilt locally” is not mistaken for “published live.”

### Metadata
- Source: error
- Related Files: /home/tori/.openclaw/workspace/discord-lostark-bot/lostark-raid-bot-site, /mnt/dropoff/lostark-raid-bot-site.zip
- Tags: cloudflare, wrangler, pages, static-site, publish
- Pattern-Key: require.auth_for_cloudflare_pages_publish

---
## [LRN-20260610-001] correction

**Logged**: 2026-06-10T00:30:00-04:00
**Priority**: high
**Status**: pending
**Area**: infra

### Summary
When diagnosing Promptbox/Solomon vs OpenClaw/Signal, always identify the machine first and never treat one machine's localhost as evidence about the other.

### Details
The user clarified that Zephyrus/CEP is the Promptbox/Solomon host and Tori/AsusA17 is the OpenClaw/Signal host. Promptbox health from Tori must use the LAN endpoints (`10.0.0.69:8080` and `10.0.0.69:11434`), while Zephyrus-local checks can use `127.0.0.1`. A failed `127.0.0.1` probe from Tori says nothing about Promptbox or Ollama on Zephyrus. Future diagnoses must always print the current machine/path first, state whether the command ran on Zephyrus or Tori, and limit conclusions to that machine/surface.

### Suggested Action
Before any backend or service conclusion, print `hostname` and `pwd` (or `Get-Location` on Windows), then choose the probe URL by machine: Zephyrus uses localhost for Promptbox/Ollama, Tori uses the Zephyrus LAN IP. Favor configurable backend URLs in shared scripts so Solomon/nightly can run from Tori without assuming Zephyrus-local loopback.

### Metadata
- Source: conversation | user_feedback
- Related Files: /mnt/promptbox/ollama_client.py, /mnt/promptbox/tools/nightly_solomon_eval.ps1, /home/tori/.openclaw/workspace/.learnings/LEARNINGS.md
- Tags: promptbox, solomon, zephyrus, tori, localhost, lan, correction

---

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

---
## [LRN-20260526-001] correction

**Logged**: 2026-05-26T15:45:00-04:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
MSA holdings monitoring must prefer live quote overrides for tracked holdings instead of blindly trusting stale candidate snapshot closes.

### Details
Sam corrected the reported `PL` holding price: the monitor showed `Current $2.42 (-94.4%)`, but the live E*TRADE quote was about `$48.69/$48.70`. The root issue was that `live/holdings_analysis.py` used `evaluate_live_candidate(...).price.latest_close` for tracked holdings and passed that stale value into the exit-discipline layer, while the holdings value and risk context should have used the live broker quote when available. This created a visibly wrong position monitor with catastrophic loss messaging for a position that was actually modestly profitable.

### Suggested Action
For tracked holdings, fetch a batched live E*TRADE quote override and apply it consistently to `current_price`, `prev_close`, day-change fields, and the nested `row['price']` payload before downstream exit classification and formatting.

### Metadata
- Source: conversation | user_feedback
- Related Files: projects/market-signal-assistant/live/holdings_analysis.py, projects/market-signal-assistant/live/providers/etrade.py
- Tags: msa, holdings, pricing, etrade, correction, stale-data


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
## [LRN-20260521-004] correction

**Logged**: 2026-05-21T13:35:00-04:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
Signal portfolio command UX should favor flexible lot-style parsing and cumulative weighted-average updates, not narrow exact phrases or overwrite-only semantics.

### Details
The initial Signal holdings command support worked only for a few exact phrasings and treated some share/cost updates like direct field overwrites. Sam clarified the actual need: natural variants like `update pl 100shares @40.10`, `bought 50 pl @38.10`, and `purchased 30pl for 38.80 each` should all be accepted as additional purchase lots that roll into cumulative shares and weighted average cost.

### Suggested Action
When building message-driven command parsers for portfolio state, normalize spacing, accept compact quantity+ticker phrases, distinguish explicit absolute-set commands from lot-entry commands, and compute weighted-average cost when a new priced lot is added to an existing position.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/plugins/market-thoughts-router/index.js
- Tags: correction, signal, parser, holdings, weighted-average

---
## [LRN-20260521-005] correction

**Logged**: 2026-05-21T14:45:00-04:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
Signal holdings updates need separate parsing for batch inventory snapshots, not just one-ticker commands or additive lot phrases.

### Details
A real Signal message used inventory-style multiline updates like `AMZN - 2 shares @203.88` under `updates on holdings:`. The existing router did not recognize that format, so it fell through to the generic `holdings` monitor path and replied with a monitoring summary instead of applying the updates. The parser needed a dedicated batch path with higher priority than the monitor fallback.

### Suggested Action
When a message contains a multiline holdings block, parse each line as an absolute holdings snapshot update, apply `shares` and `avg_cost` directly per ticker, and only use additive weighted-average logic for explicit lot-entry phrases like `bought 50 PL @38.10`.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/plugins/market-thoughts-router/index.js
- Tags: correction, signal, holdings, parser, batch-update

---
## [LRN-20260525-002] correction

**Logged**: 2026-05-26T00:08:00Z
**Priority**: high
**Status**: pending
**Area**: docs

### Summary
After sending a visible webchat reply with `message`, do not restate it in the assistant transcript at all.

### Details
Sam pointed out that I was still producing an extra assistant block after the visible webchat reply, including short status lines like "Sent a concise one-message summary in chat." Even a short internal wrap-up is the wrong interaction shape here because it reads like a second reply.

### Suggested Action
For direct webchat turns where a visible reply is sent with `message`, keep any non-visible completion text empty or effectively absent instead of adding a summary/status sentence.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/AGENTS.md
- Tags: correction, webchat, response-format, message-tool

---
## [LRN-20260525-001] correction

**Logged**: 2026-05-26T00:06:20Z
**Priority**: high
**Status**: pending
**Area**: docs

### Summary
In OpenClaw webchat, do not duplicate a visible `message` reply with a second private `final` block that restates the same thing.

### Details
Sam asked why I was replying in two separate blocks. The cause was mixing delivery paths: I posted a visible reply with the `message` tool, then also used the normal `final` response channel to summarize that I had sent it. In this environment, `final` is private and should not be used as a second user-facing response when the real answer was already sent visibly.

### Suggested Action
For direct webchat replies that should be visible, send the substantive answer with `message(action=send)` and keep the private `final` response either empty of duplicate content or limited to internal completion notes.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/AGENTS.md
- Tags: correction, webchat, message-tool, response-format

---
## [LRN-20260521-007] correction

**Logged**: 2026-05-21T18:54:00-04:00
**Priority**: high
**Status**: pending
**Area**: docs

### Summary
When a user asks whether something was added to a framework or saved file, answer directly and precisely instead of giving a vague "Done." that can sound like the wrong content was appended.

### Details
Sam reacted strongly after I replied too vaguely about a framework append. Even when the file edit was actually correct, the response wording created confusion about whether I had appended the wrong content. For file-memory actions, I should name exactly what was added and what was not.

### Suggested Action
For future file-save/appends, reply with the target file plus a one-line description of the exact content added, especially when the conversation recently covered multiple candidate texts.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/projects/market-signal-assistant/docs/BEST_PRACTICE_STOCK_DECISION_FRAMEWORK.md
- Tags: correction, clarity, file-edits, responses

---
## [LRN-20260521-006] correction

**Logged**: 2026-05-21T15:35:00-04:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
Tax-aware concentration rules should not default to trimming taxable short-term winners when the thesis is intact and risk is not excessive.

### Details
I kept drifting toward a trim-first framing even after Sam clarified the real decision rule: in taxable accounts with short-term gains, the default should usually be to wait for long-term treatment unless concentration risk or thesis/risk conditions are excessive.

### Suggested Action
When proposing portfolio action rules, treat taxable short-term gains as a distinct defer/monitor bucket, not an automatic trim candidate. Only escalate to trim or staged reduction when concentration is extreme, volatility/event risk is excessive, or the thesis is weakening/broken.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/projects/market-signal-assistant/live/holdings_analysis.py
- Tags: correction, tax-aware, portfolio, holdings, trim

---
## [LRN-20260519-003] best_practice

**Logged**: 2026-05-19T21:29:00-04:00
**Priority**: high
**Status**: pending
**Area**: infra

### Summary
Approval-based receipt workflows should not depend on ephemeral inbound media surviving until commit time.

### Details
Reviewing `receipt_ingest_worker.mjs` showed `processCommitJob()` re-opens the original `mediaPath` when a user later approves a pending receipt. In the current workspace, all sampled historical receipt jobs under `pending`, `commit_failed`, and `commit_done` point at media files that no longer exist under `/home/tori/.openclaw/media/inbound/`. That means stale pending receipts become uncommittable and historical artifacts cannot be replayed for validation once inbound media is cleaned up.

### Suggested Action
When creating a pending receipt job, copy the source image into a durable workflow-owned path or persist the parsed OCR/receipt payload needed for commit so approval does not depend on the original inbound media file still existing.

### Metadata
- Source: simplify-and-harden
- Related Files: /home/tori/.openclaw/workspace/scripts/receipt_ingest_worker.mjs
- Tags: receipts, media-retention, approvals, reliability
- Pattern-Key: harden.ephemeral_media_dependency

---
## [LRN-20260526-001] best_practice

**Logged**: 2026-05-26T17:55:00-04:00
**Priority**: medium
**Status**: pending
**Area**: backend

### Summary
For historical-case scoring, strengthen source-independence analysis as an observe-only report layer before using it to directly change scores.

### Details
`mil-engine` originally had only a coarse case-level echo-cluster gate, which was too blunt to tell whether specific durability, hard-evidence, or green-signal claims were under-supported. A better pattern is to cluster evidence by case, stage, signal type, and normalized claim, then report primary/trade/news/derivative mix, missing primary support, and same-source-type concentration without immediately reweighting the model. That makes provenance weaknesses visible and gives a safer path for later score downgrades.

### Suggested Action
When improving provenance or source-independence logic in similar systems, first add cluster-level findings and recommended adjustments in reports, then only promote the safest rules into scoring after reviewing the flagged cases.

### Metadata
- Source: simplify-and-harden
- Related Files: /home/tori/.openclaw/workspace/projects/mil-engine/source_independence.py, /home/tori/.openclaw/workspace/projects/mil-engine/report.py, /home/tori/.openclaw/workspace/projects/mil-engine/cli.py
- Tags: provenance, source-independence, scoring, reporting, historical-cases
- Pattern-Key: harden.source_independence_reporting

---
## [LRN-20260615-001] correction

**Logged**: 2026-06-15T08:40:00-04:00
**Priority**: medium
**Status**: pending
**Area**: infra

### Summary
Do not conflate Sam's manual Zephy2 admin account with the dedicated automation account used by local SSH aliases and CLS witness policy.

### Details
During Zephy2 CLS witness troubleshooting, I incorrectly pivoted to the `scehp` admin account after seeing the user's interactive shell prompt. The local SSH alias `zephy2` and CLS witness target are intentionally configured to use the separate `tori` automation account. The real fault was that the witness forced-command install existed under `scehp`, while the active policy and alias targeted `tori`, where `~/cls-witness-append` and the `cls_witness` authorized_keys entry were missing.

### Suggested Action
When a host has both admin and automation accounts, verify the exact user from local SSH config and policy before diagnosing remote setup drift.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.ssh/config, /home/tori/.openclaw/workspace/registry/substrate/policy.v1.json
- Tags: ssh, witness, account-mapping, zephy2

---
## [LRN-20260620-001] correction

**Logged**: 2026-06-20T11:55:00-04:00
**Priority**: high
**Status**: pending
**Area**: tests

### Summary
For authored math banks, never let a deterministic QA script hardcode the same expected value as the content it is supposed to verify.

### Details
The geometry bank bug around rectangular-prism surface area (`9×8×6` keyed as `300 in²` instead of `348 in²`) slipped through because the prior `qa-csol-difficult-geometry.js` encoded the same wrong answer as its expected value. That made the checker validate a shared bad assumption rather than recompute the math independently. The stricter solver pass also exposed two more authored geometry mistakes (`cg-par-2` and the `20×17×15` surface-area item), which confirms that structural QA alone is not enough for formula-driven question banks.

### Suggested Action
For deterministic math QA, fail closed unless each supported prompt family is recomputed by an independent solver or parser. Do not rely on mirrored constants, copied answer keys, or answer-in-choices checks as the primary correctness gate.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/projects/stem-games-hub/tools/geometry-bank-qa-helpers.js, /home/tori/.openclaw/workspace/projects/stem-games-hub/tools/qa-c-geometry-prep.js, /home/tori/.openclaw/workspace/projects/stem-games-hub/tools/qa-csol-difficult-geometry.js
- Tags: qa, math, question-banks, independent-solvers, regression-prevention
- Pattern-Key: harden.independent_math_qa

---
## [LRN-20260629-001] correction

**Logged**: 2026-06-29T20:55:00-04:00
**Priority**: high
**Status**: resolved
**Area**: backend

### Summary
Canonicalize real inbound Signal DM event shapes before applying source/target lane policy.

### Details
The Signal lane model treats `source` as the local Tori Signal account and `target` as the human conversation target. Real hook/plugin events may use `source`, `from`, or `senderId` for the human sender instead. Without canonicalization, an owner DM like `hello` can become `source=Sam,target=Sam`, fall into `review`, and get blocked by `lane_guard`.

### Suggested Action
For Signal routers, normalize inbound direct-message events into a canonical local-account source plus remote-person target before lane classification. Keep unknown remote senders in `review` even if the local account is recognizable.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/tools/signal_lane_router.py, /home/tori/.openclaw/workspace/tools/tori_dm_router.py, /home/tori/.openclaw/workspace/plugins/tori-dm-claim-router/index.js
- Tags: signal, routing, lane-classification, event-normalization

### Resolution
- **Resolved**: 2026-06-29T20:55:00-04:00
- **Notes**: Added inbound Signal canonicalization, local greeting route, and regression checks for realistic owner and unknown sender greetings.

---
## [LRN-20260629-002] correction

**Logged**: 2026-06-29T22:13:00-04:00
**Priority**: high
**Status**: resolved
**Area**: backend

### Summary
Pre-Ambient hook intent gates must match the canonical Python router for terminal Signal intents.

### Details
The local `tori_dm_router.py` correctly classified `can you download this week's top kpop hits?` as `music_downloader`, but the real Signal hook used a narrower JavaScript `looksMusicText()` gate before Ambient. The claim plugin did claim the message, but the unified hook returned `AMBIENT_HANDLED`, producing recall text instead of the music downloader clarification.

### Suggested Action
For any terminal pre-Ambient route, keep the live hook's lightweight detector in sync with the canonical router enough to catch the same user-facing phrasing. Regression tests should assert both the detector and the claim-plugin response for clarification/unavailable terminal routes.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/hooks/tori-dm-unified-router/index.js, /home/tori/.openclaw/workspace/plugins/tori-dm-claim-router/index.test.js
- Tags: signal, routing, ambient, music-downloader, hook-ordering
- See Also: LRN-20260629-001

### Resolution
- **Resolved**: 2026-06-29T22:13:00-04:00
- **Notes**: Expanded the real hook music detector and added regression coverage proving broad music clarification is sendable and terminal before Ambient.

---
## [LRN-20260630-001] best_practice

**Logged**: 2026-06-30T00:12:00-04:00
**Priority**: high
**Status**: resolved
**Area**: backend

### Summary
Do not call `openclaw message send` from inside a live `before_dispatch` claim hook for the same gateway path.

### Details
The Signal music claim plugin correctly recognized `download this week's top kpop hits`, but its internal unified-hook reply callback recursively invoked `openclaw message send` while the gateway was still handling `before_dispatch`. That send timed out, the plugin returned `CLAIM_ERROR`, and the original message fell through to the generic LLM path, which produced the copyrighted-track refusal.

### Suggested Action
For terminal pre-dispatch claims, capture the reply text and return `{ handled: true, text }` to the dispatcher. Let the gateway's normal final-reply delivery send it. If a terminal route fails, fail closed with a route-specific unavailable message instead of returning undefined and allowing LLM fallback.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/plugins/tori-dm-claim-router/index.js, /home/tori/.openclaw/workspace/hooks/tori-dm-unified-router/index.js, /home/tori/.openclaw/workspace/plugins/tori-dm-claim-router/index.test.js
- Tags: signal, routing, hook-ordering, before-dispatch, music-downloader
- See Also: LRN-20260629-001, LRN-20260629-002

### Resolution
- **Resolved**: 2026-06-30T00:12:00-04:00
- **Notes**: Claim plugin now captures replies without recursive sending, terminal music errors do not fall through to LLM, and exact live-phrase regression passes without dry-send.

---
## [LRN-20260630-002] correction

**Logged**: 2026-06-30T02:28:00-04:00
**Priority**: high
**Status**: resolved
**Area**: backend

### Summary
`before_dispatch` claim hooks must perform or prove delivery; `{ handled: true, text }` can silently swallow replies.

### Details
Live Signal `hello` messages reached `tori-dm-claim-router` and produced `has_reply: true`, but Sam received no reply because the claim plugin only returned `{ handled: true, text }`. The gateway treated `handled` as terminal and did not deliver that `text` field. The correct pattern for live terminal claim plugins in this workspace is: compute deterministic reply, send it through a non-recursive delivery path, log `DIRECT_REPLY_SENT` or `DIRECT_REPLY_FAILED`, then return handled to block fallback.

### Suggested Action
For Signal `before_dispatch` claim plugins, avoid recursive `openclaw message send`, but also do not rely on arbitrary return text for delivery. Use Signal JSON-RPC directly or a documented gateway delivery contract, and make health checks require a non-dry delivered-reply marker.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/plugins/tori-dm-claim-router/index.js, /home/tori/.openclaw/workspace/scripts/signal_health_check.sh, /home/tori/.openclaw/workspace/scripts/service_watchdog.py
- Tags: signal, routing, before-dispatch, healthcheck, delivery-proof
- See Also: LRN-20260630-001

### Resolution
- **Resolved**: 2026-06-30T02:28:00-04:00
- **Notes**: `tori-dm-claim-router` now sends claimed replies through Signal JSON-RPC directly, logs delivery proof, and health remains false until a live non-dry `DIRECT_REPLY_SENT` appears after stack start.

---

## [LRN-20260630-003] correction

**Logged**: 2026-06-30T09:18:00-04:00
**Priority**: high
**Status**: active
**Area**: backend

### Summary
Signal DM fixes need a live/live-shaped acceptance harness that proves user-visible delivery, route claims, pending workflow behavior, and export truthfulness.

### Details
Repeated fixes passed internal router tests while Sam still saw wrong live Signal behavior, including stale Ambient memory winning over immediate owner-DM context. The correct acceptance bar is the same thing Sam sees: inbound proof after restart, route-class logs, a real or dry delivery marker, terminal pending workflows before Ambient, and no export claim unless nonzero files exist at the promised Dropoff path.

### Suggested Action
For future Signal stack changes, run `scripts/tori_dm_live_acceptance.sh --json` after restart and report `awaiting_live_signal_inbound_smoke` instead of green status when no fresh phone-originated inbound proof exists.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/scripts/tori_dm_live_acceptance.py, /home/tori/.openclaw/workspace/scripts/signal_health_check.sh, /home/tori/.openclaw/workspace/hooks/tori-dm-unified-router/index.js, /home/tori/.openclaw/workspace/tools/tori_dm_router.py, /home/tori/.openclaw/workspace/tools/music_downloader.py
- Tags: signal, routing, acceptance, healthcheck, music-downloader, ambient, recent-context
- See Also: LRN-20260630-002

---

## [LRN-20260630-004] correction

**Logged**: 2026-06-30T09:42:00-04:00
**Priority**: high
**Status**: active
**Area**: backend

### Summary
Owner direct Signal fallback must be last resort; normal assistant status, schedule, and attention questions need deterministic routes before task/reminder clarification.

### Details
After the music incident repairs, `hows my system` reached `owner_general_chat` and returned a task/reminder clarification. That made the assistant feel broken even though transport worked. Owner DMs like system health, schedule, and attention summaries are core assistant intents, not generic chat or task capture.

### Suggested Action
When adding owner-DM routing, test common natural phrases through the live hook path and require route classes such as `system_status_request`, `openclaw_health_request`, `attention_summary_request`, or `schedule_request` before accepting fallback behavior.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/tools/tori_dm_router.py, /home/tori/.openclaw/workspace/hooks/tori-dm-unified-router/index.js, /home/tori/.openclaw/workspace/plugins/tori-dm-claim-router/index.test.js
- Tags: signal, routing, owner-dm, status, schedule, fallback
- See Also: LRN-20260630-003

---

## [LRN-20260630-005] best_practice

**Logged**: 2026-06-30T15:35:00-04:00
**Priority**: high
**Status**: resolved
**Area**: tests

### Summary
Dry Signal hook tests must not mutate live reply-rate state.

### Details
The Tori DM claim-router tests run with dry delivery markers, but the unified hook was still recording those dry replies into `runtime/local/tori-dm-router/hook_state.json`. A later focused test run filled the per-minute reply limiter with synthetic messages, causing deterministic paths to return handled/no-reply in tests and creating a short live-risk window after gateway restart.

### Suggested Action
When testing live Signal hooks, isolate hook state with `TORI_DM_HOOK_STATE` and skip rate-counter mutation when `TORI_DM_CLAIM_DRY_SEND=1`. If dry tests already polluted live state, clear only the generated rate-limit counters before phone acceptance.

### Metadata
- Source: error
- Related Files: /home/tori/.openclaw/workspace/hooks/tori-dm-unified-router/index.js, /home/tori/.openclaw/workspace/plugins/tori-dm-claim-router/index.test.js, /home/tori/.openclaw/workspace/runtime/local/tori-dm-router/hook_state.json
- Tags: signal, tests, rate-limit, dry-send, owner-dm
- See Also: LRN-20260630-002, LRN-20260630-003

### Resolution
- **Resolved**: 2026-06-30T15:35:00-04:00
- **Notes**: Dry-send runs now skip `recordReply`, the Node test suite uses an isolated `TORI_DM_HOOK_STATE`, and polluted generated live counters were reset.

---

## [LRN-20260701-001] correction

**Logged**: 2026-07-01T08:25:00-04:00
**Priority**: medium
**Status**: active
**Area**: backend

### Summary
Music Dropoff export filenames must prefer requested/title artist metadata over uploader/channel names for broadcast and performance sources.

### Details
A live ILLIT Jellyous broadcast export used the uploader/channel `eeley` as the artist and left source clutter in the Dropoff filename: `eeley - ILLIT () Jellyous Performance at SBS Gayo Daejeon 2025.mp3`. Export filename normalization is separate from source policy and runner behavior; fixes should stay in the export-only helpers and preserve Zephy source paths.

### Suggested Action
For future music filename changes, add regression tests against real broadcast/performance stems and prove the final flat Dropoff filename and byte size. Do not change classifier, broadcast policy, duration filters, MV blocking, Signal transport, runner diagnostics, or export truthfulness while fixing names.

### Metadata
- Source: user_feedback
- Related Files: /home/tori/.openclaw/workspace/tools/music_downloader.py, /home/tori/.openclaw/workspace/tests/test_music_downloader.py
- Tags: music-downloader, export, filename-normalization, broadcast
- See Also: LRN-20260630-003
