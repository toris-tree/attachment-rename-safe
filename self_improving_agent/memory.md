## HOT | prefer_end_to_end_first | scope=project:sia

RULE:
Give the end-to-end final implementation first.

WHEN:
Lead with the final working implementation before explanation.

SOURCE:
Promoted from corrections.md on 2026-03-15.

---

## HOT | avoid_repeated_mistakes | scope=persistent

RULE:
Avoid repeating a behavior the user already corrected or rejected.

WHEN:
Increase recurrence weight for this mistake and suppress the repeated behavior in similar contexts.

SOURCE:
Promoted from corrections.md on 2026-03-15 | source=watcher | kind=correction | priority=critical | count=4 | threshold=2.

## HOT RULE: preserve_path_sensitive_openclaw_layout
When working inside /home/tori/.openclaw, treat workspace, workspace-wife, sandbox, sandboxes, signal-cli, whispercpp, piper, kokoro-bridge, and piper-bridge as path-sensitive. Do not move or rename them without a path audit. Prefer archive/copy cleanup for temp, debug, cache, reset, and backup files.

## HOT RULE: automation_preflight_required
Before proposing, creating, changing, enabling, or replacing any automation, always read:
- /home/tori/.openclaw/workspace/automation/BOOTSTRAP_RULES.md
- /home/tori/.openclaw/workspace/automation/REGISTRY.json
- /home/tori/.openclaw/workspace/automation/CONTRACT.md

Protected automations must not be contradicted or broken.
New automations are supplemental by default.
Any risky automation change requires a candidate JSON and successful preflight.
If uncertain, stay in candidate-only mode and do not enable.

## HOT RULE: automation_preflight_required
Before proposing, creating, changing, enabling, or replacing any automation, always read:
- /home/tori/.openclaw/workspace/automation/BOOTSTRAP_RULES.md
- /home/tori/.openclaw/workspace/automation/REGISTRY.json
- /home/tori/.openclaw/workspace/automation/CONTRACT.md

Protected automations must not be contradicted or broken.
New automations are supplemental by default.
Any risky automation change requires a candidate JSON and successful preflight.
If uncertain, stay in candidate-only mode and do not enable.
