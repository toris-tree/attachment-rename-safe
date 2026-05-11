---
name: dm-image-router-enqueue
description: "Signal DMs: enqueue image attachments to router worker (receipt vs ingredients)."
metadata: { "openclaw": { "events": ["message:preprocessed"] } }
---

# dm-image-router-enqueue

Enqueues Signal DM image messages (from allowlisted senders) into:
- `projects/router/inbox/<messageId>.json`

The router worker then OCRs + classifies and forwards to:
- `projects/receipts/inbox/` (receipt)
- `projects/ingredients/inbox/` (ingredients)

Also includes `reply` metadata so downstream workers can reply in the same DM using the correct Signal account.
