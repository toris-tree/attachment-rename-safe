---
name: market-thoughts-hook
description: Deterministic market assistant reply for "thoughts on TICKER".
metadata: { "openclaw": { "events": ["message:preprocessed"] } }
---

# market-thoughts-hook

Observe-only Signal market signal hook.

Guardrails:
- Signal `message:preprocessed` only; non-Signal messages fail closed.
- Trigger phrase: `thoughts on TICKER`.
- Calls the local observe-only market signal scan only.
- No broker actions, no trading execution, no proposal auto-apply.
- Writes an append-only runtime audit line to `runtime/local/market-thoughts-hook/events.jsonl`.
- Suppresses the main agent reply only after the hook handles the request.
