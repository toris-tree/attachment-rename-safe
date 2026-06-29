# Local Model Quickstart (2026-03-02)

## Defaults
- Do NOT use `qwen3.5:122b-a10b` for default handoff.
- Default local lanes:
  - `localmodel/qwen3:30b`
  - `localmodel/qwen3-coder:30b`

## Health check before local handoff
1) `curl http://10.0.0.69:11434/v1/models`
2) Canary: prompt expects exact short output (`LOCAL_OK`).
3) If error contains `model runner has unexpectedly stopped`, treat as local runtime instability.

## News/content workflow
- Main agent fetches web data.
- Local model writes summary/why-it-matters draft.
- Main agent validates format/constraints.
- Then send to target channel.

## Video package workflow (Zephyrus)
- SSH user/key: `hopej@10.0.0.69` + `/home/tori/.ssh/openclaw_zephyrus`
- Use split flow (reliable):
  1) `submit_package_v1.ps1` (returns `ok=true`, `job_id`, `stage=submitted`)
  2) `get_job_status.ps1 -JobId <id>` (poll + aggregate)
- Success only if all present:
  - `artifacts.video`
  - `artifacts.srt`
  - `artifacts.thumbnail`

## Known failure signals
- `model runner has unexpectedly stopped` => local runner churn; use stable lane (`qwen3-coder:30b`) or retry later.
- `cron announce delivery failed` / `Missing Permissions` => Discord delivery/config issue, not generation.
