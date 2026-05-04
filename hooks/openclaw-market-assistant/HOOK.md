# OpenClaw Market Assistant Hook

Triggers:
- i bought TICKER
- i sold TICKER
- holdings

Safety:
- Signal `message:preprocessed` only.
- `thoughts on TICKER` is owned by `market-thoughts-hook` to avoid duplicate replies.
- Holdings commands only update the local holdings monitor file.
- observe-only
- no trading
- no auto-sell
- no proposal auto-apply
