SIA is the self-improving agent at `/home/tori/.openclaw/workspace/self_improving_agent`, and it is not the OpenClaw web chat agent.

Its purpose is to watch for correction, preference, capability-gap, and runtime-failure signals, learn from them automatically, consolidate similar signals into canonical patterns, promote strong repeated patterns into HOT memory, and use those learned rules later through a compact planner/router.

SIA is intentionally optimized around token efficiency. The main agent should avoid large prompts, broad memory dumps, repeated reasoning, excessive tool calls, and verbose output. It should prefer deterministic logic first, bounded HOT-rule selection second, and local-model calls only when genuinely needed.

Current wired components:
- `trigger_rules.py`: detects raw correction/preference/capability/runtime signals
- `watcher.py`: queues detected learning events
- `learning_queue.py`: SQLite-backed event queue
- `pattern_mapper.py`: canonicalizes similar events into shared pattern keys
- `learning_worker.py`: consumes queued events and updates learning state
- `learning.py`: stores patterns, promotion logic, success counts, stats, and reflections
- `memory.md`: readable HOT-memory store
- `planner.py`: bounded planner/router that selects only a few relevant HOT rules and decides deterministic vs local-model path
- `main.py`: CLI entry point and command dispatcher

Core files involved in the memory/planner flow:
- `main.py`
- `learning.py`
- `memory.py`
- `planner.py`

Existing but not yet fully integrated into the real runtime memory loop:
- `llm.py`
- `executor.py`
- `evaluator.py`
- `improver.py`
- `tools.py`

Current storage model:
- `corrections.md` now behaves as JSONL-style machine-written pattern storage, one JSON object per line
- `memory.md` stores promoted HOT rules in readable markdown
- `db.sqlite` supports queue-backed background processing

Current working learning loop:
incoming text -> trigger detection -> queued learning event -> canonical pattern mapping -> pattern count increment -> promotion to HOT memory when threshold is met

Verified working behaviors:
- trigger detection works
- queueing works
- worker processing works
- canonical consolidation works
- repeated corrections increment counts correctly
- automatic HOT promotion works
- `memory-show` reflects promoted rules
- planner uses HOT rules in a bounded way
- planner now routes implementation/design-type work to local-model with compact payloads

Current HOT rules:
- `prefer_end_to_end_first`: give the end-to-end final implementation first
- `avoid_repeated_mistakes`: avoid repeating a behavior the user already corrected or rejected

Current runtime behavior:
- normalize task
- load HOT memory
- select only a few relevant HOT rules
- decide deterministic vs local-model path
- emit a compact routing/runtime payload
- avoid full-memory stuffing

Key architecture constraints:
- deterministic-first
- local-model only when needed
- max small HOT-rule subset, ideally capped at 3
- compact, keys-first local-model payloads
- watcher and learning paths should stay non-LLM where possible
- token efficiency is a hard requirement

Best description of current state:
SIA is a token-bounded autonomous learning and routing system for terminal-first workflows. Phase 1 is effectively complete for watcher learning, canonical promotion, bounded planner routing, and low-token HOT-rule usage. It is not yet a broad autonomous execution agent, and that is intentional.
