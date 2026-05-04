# MSA Sentinel V5 Controlled Apply Gate

Adds a separate, narrow apply gate. Sentinel remains observe-only.

Safety model:
- no automatic apply
- controlled apply requires `--allow-controlled-apply`
- requires approved human review
- requires successful history, default N=3
- only `config-only` and `invariant-only` classes are eligible
- `algorithm-change` and `mixed` are always refused
- only JSON replacements for `config/invariants.json` or `config/sentinel_policy.json`
- backs up targets before replacement
- runs tests before and after
- rolls back on post-test failure
- records append-only apply-gate runs and outcomes

This does not change signal logic.
