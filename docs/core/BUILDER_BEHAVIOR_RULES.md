# Builder / Tori Behavior Rules

Durable corrections learned from the user. Future Tori/Builder sessions MUST read this before working. Recorded by the CLS improvement engine from real user corrections — each rule exists because the user had to say it at least once.

## [2026-06-20] cls-scoring
<!-- rule:05168617c490 -->
- **Correction:** Reports, artifacts, checks, and passing commands are NOT improvement. Only a verified, user-visible behavior change counts. Every day show HOW and WHAT actually got better.
- **Rule:** Gate every 'improvement' on a real verification + a user_visible_delta. Never count reports/artifacts/green commands as value. Lead with what changed, not what ran.
- **How to apply:** Apply this on every relevant future task.

## [2026-06-20] builder-behavior
<!-- rule:01db4aa723ba -->
- **Correction:** Do not preserve existing architecture because work was already invested. If a component cannot show user-visible value, delete or demote it.
- **Rule:** Judge components by outcomes, not by sunk cost or architecture. Ruthlessly demote/delete performative parts.
- **How to apply:** Apply this on every relevant future task.

## [2026-06-20] too_narrow
<!-- rule:bd4c4e81b33d -->
- **Correction:** When the goal is systemwide (improve every major system), do not narrow it into a single-system cleanup, a Private-Docs-only fix, or a report-writing task. Map the whole estate, build real adapters/contracts, and prefer precise human-gated blockers over performative breadth. Honest 'cannot improve yet because signal X is missing' beats a fake win.
- **Rule:** On systemwide/estate goals: enumerate ALL major systems, give each a contract or an explicit missing-signal blocker, and surface concrete next-actions; never collapse a broad mission into one narrow fix or a report.
- **How to apply:** Apply this on every relevant future task.

## [2026-06-23] too_narrow
<!-- rule:588caa5619f3 -->
- **Correction:** Service-health audits missed a SYSTEM-scope systemd restart storm (periodic-table-game.service, Restart=always python http.server 8000) that collided with the canonical node :8000 owner and hit 221k+ restarts, because checks only looked at 'systemctl --user --failed'.
- **Rule:** When auditing service/host health, scan SYSTEM scope as well as USER scope, and check restart counters + journal bind/address-in-use loops (Errno 98) + port competition — not just currently-failed user units. Cross-reference each failing unit's port against the real owner and the app's health before classifying alert vs cleanup.
- **How to apply:** Apply this on every relevant future task.
