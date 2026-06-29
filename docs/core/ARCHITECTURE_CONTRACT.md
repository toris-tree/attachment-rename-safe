# OpenClaw Architecture Contract

Purpose:
Prevent directory drift, unnecessary rewrites, repeated architecture rediscovery, and token waste.

Canonical workspace entrypoint:
- /home/tori/.openclaw/workspace/docs/core/START_HERE.md

Canonical maintenance blueprint:
- /home/tori/.openclaw-maint/blueprint/docs/README.md

Canonical component registry:
- /home/tori/.openclaw-maint/blueprint/registry/components.v1.json

Canonical status/governance files:
- /home/tori/.openclaw-maint/blueprint/docs/current_status.v1.json
- /home/tori/.openclaw-maint/blueprint/docs/next_session_resume.v1.json
- /home/tori/.openclaw-maint/blueprint/orchestrator/recommended_actions.v1.json

Core rules:
1. Read this contract before coding.
2. After this contract, read only files directly relevant to the requested change.
3. Do not scan the full workspace unless the task explicitly requires discovery.
4. Prefer modifying existing canonical files over creating new structures.
5. Do not create new top-level directories unless explicitly approved.
6. Do not rename, move, or reorganize canonical directories unless explicitly approved.
7. Do not create duplicate governance, registry, roadmap, status, or architecture files.
8. If behavior, component status, next action, or tool/component metadata changes, update the relevant maintenance JSON.
9. If cross-project architecture or governance changes, update the maintenance blueprint README.
10. Protected paths remain observe-only unless explicitly approved.

Default coding flow:
1. Read /home/tori/.openclaw/workspace/docs/core/ARCHITECTURE_CONTRACT.md.
2. Read only task-relevant files.
3. Make the smallest architecture-compatible change.
4. Update governance files only if the change requires it.
5. Avoid broad discovery and directory overhaul unless explicitly requested.

Postflight required at the end of every coding task:
- files changed:
- architecture contract followed: yes/no
- registry/status updated: yes/no/not needed
- architecture updated: yes/no/not needed
- unnecessary discovery avoided: yes/no
- protected mutation: yes/no
- next recommended action:
