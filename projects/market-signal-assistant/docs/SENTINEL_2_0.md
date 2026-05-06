# Sentinel 2.0 — Review-First Self-Improvement

Sentinel 2.0 is not an auto-coder and must not auto-apply MSA logic changes.

Its job is to make MSA better by closing the **observe → classify → persist-check → evidence packet → assistant review → human-approved change** loop.

## Principles

- **No auto-apply:** `auto_apply_enabled` remains false.
- **Review first:** Sentinel escalates to the assistant, not directly to Sam, unless the assistant decides user attention is needed.
- **Noise control:** single-cycle drift is captured as evidence but does not necessarily page anyone.
- **Evidence over vibes:** every escalation names the report, finding, persistence, timeline, and next commands.
- **Safe self-improvement:** Sentinel may propose investigation plans and safe config/invariant candidates, but code/algorithm changes require manual review.

## Files

- `config/sentinel_v2_policy.json` — persistence and escalation policy.
- `sentinel/v2_review.py` — review-first analyzer and packet formatter.
- `scripts/pending_sentinel_escalations.py` — cron-facing Sentinel-only checker.
- `sentinel/escalations/packet-*.json` — generated evidence packets when actionable findings pass the gate.
- `tests/test_sentinel_v2_review.py` — local tests for persistence and escalation behavior.

## Commands

```bash
# Raw Sentinel cycle
python3 sentinel/run_cycle.py

# Sentinel 2.0 review state as JSON
python3 sentinel/cli.py review-v2 --json

# Human-readable review result
python3 sentinel/cli.py review-v2

# Write a packet if latest report has findings
python3 sentinel/cli.py review-v2 --write-packet

# Cron-facing quiet checker; prints only when escalation is needed
python3 scripts/pending_sentinel_escalations.py
```

## Escalation behavior

Immediate escalation:
- `tests_failed`
- `scan_failed`

Persistence-gated escalation:
- `blocker_spike` is evidence-only by default unless made actionable in policy.
- `golden_disappeared` requires persistence before escalation.
- `suppression_spike` requires persistence before escalation.

## What “self-improving” means here

Realistic self-improvement is not “Sentinel edits strategy code by itself.”

It means Sentinel:
1. Detects failures and drifts.
2. Distinguishes transient market/data churn from persistent system issues.
3. Produces an evidence packet and suggested verification commands.
4. Routes the packet to the assistant for diagnosis.
5. Produces proposals only after evidence supports a fix.
6. Requires review/approval before any config or code change.

That is useful and safe. Fully autonomous algorithm mutation is intentionally out of scope.
