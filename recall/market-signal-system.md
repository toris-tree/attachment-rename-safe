# Market signal system recall

- Project root: `/home/tori/.openclaw/workspace/projects/market-signal-assistant/`
- Registry id: `market-signal-assistant` in `/home/tori/.openclaw/workspace/automation/REGISTRY.json`
- Goal: deterministic, observe-only, append-only, regime-first market signal system that surfaces only high-quality opportunities and safely improves without silent degradation.
- Core flow: price/context → `live/state_machine.py` builds state_vector → `live/state_resolver.py` applies `config/state_priority_matrix.json` → final_state → append-only persistence/snapshots.
- Signal anatomy: setup_state (`GOLDEN`, `CONFIRMED`, `TRIGGERED`, `WATCH`) + regime_state (`RISK_ON`, `TRANSITION`, `CHOP`, `RISK_OFF`) + execution_state → final_state.
- Current known-good behavior: weak setups become `WATCH`/`TRIGGERED`; strong setups in bad regimes are suppressed; strong setups in improving regimes become `CONFIRMED`; repeated strong confirmations promote to `ACTIONABLE_GOLDEN` (RKLB example: `GOLDEN` + `TRANSITION` + `ACCEPTABLE`, confirmed twice).
- Achieved fixes: data_health/state_vector integrity, GOLDEN detection, breakout-vs-exhaustion extended_move_risk, less aggressive CHOP scoring, controlled GOLDEN-in-CHOP override, ACCEPTABLE execution in transition, sticky confirmation counts pending states, stale suppressed_by_regime narrative removed, first Sentinel tests+scan reports.
- Next build target: replace hardcoded Sentinel checks with `config/invariants.json`, then add finding→proposal→test→validate→safe-apply workflow, drift detection, and later outcome feedback loop.
