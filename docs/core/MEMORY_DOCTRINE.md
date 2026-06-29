# Memory Doctrine

Authority order (top wins): measured reality > ARCHITECTURE_CONTRACT.md >
registries (components/systems/automation) > project docs (AGENTS > README >
TODOS) > MEMORY.md > generated status (fresh <=14d only) > daily notes >
reports/Obsidian/agent outputs (never authoritative).

Tiers and single writers:
- SOUL.md = persona only. No config, no facts, no procedures. (main agent, announced)
- MEMORY.md = durable cross-project facts, <=200 lines. (main agent)
- memory/YYYY-MM-DD.md = append-only daily evidence; never edited later. (main agent)
- Project README/AGENTS/TODOS = scope/behavior/next-actions; TODOS <=5 open, delete done. (task agents)
- Generated status (maint JSONs, briefs) = pipeline-written only; hand-editing is forbidden;
  stale >14d = historical, not truth. (tools/pipelines)
- registry/logs/*.jsonl = append-only. (tools)
- Research ledgers (mil-engine cases, MSA outcomes) = versioned, score-before-outcome,
  never overwrite history. (project engines)
- Obsidian/dropoff/reports = human notes and transfer artifacts; promote findings
  into the owning file above, then treat as disposable.

Rules:
1. State a fact in exactly one tier; everywhere else, link or reference it.
2. Before trusting any status, check its date; before asserting runtime state, measure it
   (openclaw_status / openclaw_drift).
3. Conflicts: measure, apply authority order, fix the loser or file a TODO - never leave
   two live contradicting claims.
4. Promotion: daily -> MEMORY.md (distilled), report -> owning doc/registry, done TODO -> deleted.
5. If you cannot verify, write "unknown" - an honest gap beats a confident guess.

Startup read order: CONTRACT -> this file -> SOUL -> MEMORY.md -> today+yesterday daily ->
run status/next tools -> task-relevant project docs only.
