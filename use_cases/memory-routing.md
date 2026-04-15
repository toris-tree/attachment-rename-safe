# Use Case: Memory Routing (Daily vs Long-Term)

## Goal
Keep MEMORY.md small and useful, and push day-to-day details into memory/YYYY-MM-DD.md.

## Rules
### Write to daily note (memory/YYYY-MM-DD.md) when:
- It happened today / this week (setup steps, logs, troubleshooting, experiments)
- It might change soon (ports, versions, temporary workarounds)
- It includes long command outputs, errors, stack traces, or raw logs
- It’s a “running thread” not yet finalized

### Promote to MEMORY.md when:
- A problem is resolved and the solution is stable/reusable
- It’s a durable preference or environment fact
- It’s a repeated workflow/runbook I’ll use again
- It’s a “gotcha” I’ll forget and regret later

## Promotion format (keep it short)
- What: <one line>
- Fix/Decision: <one line>
- Where: <file paths / key settings>
- Date: <YYYY-MM-DD> (optional link to daily note)

## Never store
- Tokens, passwords, private keys, API secrets
