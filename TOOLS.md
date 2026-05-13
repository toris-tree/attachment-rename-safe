# TOOLS.md - Local Notes

Skills define _how_ tools work. This file is for _your_ specifics — the stuff that's unique to your setup.

## What Goes Here

Things like:

- Camera names and locations
- SSH hosts and aliases
- Preferred voices for TTS
- Speaker/room names
- Device nicknames
- Anything environment-specific

## Examples

```markdown
### Cameras

- living-room → Main area, 180° wide angle
- front-door → Entrance, motion-triggered

### SSH

- home-server → 192.168.1.100, user: admin

### TTS

- Preferred voice: "Nova" (warm, slightly British)
- Default speaker: Kitchen HomePod
```

## Why Separate?

Skills are shared. Your setup is yours. Keeping them apart means you can update skills without losing your notes, and share skills without leaking your infrastructure.

---

Add whatever helps you do your job. This is your cheat sheet.

## OpenClaw local memory models on Zephyrus

```bash
MEMORY_SUMMARIZER_MODEL=qwen3:4b
MEMORY_EMBEDDING_MODEL=qwen3-embedding:0.6b
VISION_MODEL=qwen2.5vl:7b
LONG_CONTEXT_FALLBACK_MODEL=qwen-local-default-64k:latest
```

Rules:
- Read `MEMORY.md` first.
- Read daily executive summaries second.
- Use `qwen3-embedding:0.6b` only when semantic search is needed.
- Use raw JSONL logs only via explicit pointers or retrieval hits.
- Keep `qwen-local-default-64k:latest` for long-context fallback only.

Routing intent:
- `qwen3:4b` → memory writing, memory summarizing, executive summaries, durable rule extraction
- `qwen3-embedding:0.6b` → local semantic memory indexing/search and retrieval over `MEMORY.md`, daily summaries, and selected raw-log chunks
- `qwen2.5vl:7b` → screenshots / vision
- `qwen-local-default-64k:latest` → long-context fallback

Memory QA:
- Do not trust local-model summaries blindly.
- Validate structure, length, sources, and retrieval scope deterministically.
- Use `qwen-local-default-64k:latest` only for important or suspicious memory reviews.
- Never spend extra tokens QAing routine raw-log summaries unless they are being promoted into root `MEMORY.md`.
- For all memory writes, use deterministic checks for: structure, size, secret scan, duplicate scan, pointer existence, index scope, and embedding backend status.
- Use `qwen3:4b` only to classify candidate promotions into root `MEMORY.md`.
- Never send full raw logs to QA.
- Never use hosted QA.
- Never use Gemini for memory QA.
- Never use `qwen-local-default-64k:latest` unless explicitly requested for a major memory repair.
- Abort promotion to root `MEMORY.md` if QA fails.
- Daily summaries may remain in daily memory if they pass deterministic checks.

## OpenAI OAuth seat shortcuts

Use these shell shortcuts to launch OpenClaw under a specific OAuth profile if the active seat hits usage/depletion/API-limit errors:

- `oc1` → `openclaw --profile seat1` → newadsforsam@gmail.com
- `oc2` → `openclaw --profile seat2` → hopejoycep@proton.me
- `oc3` → `openclaw --profile seat3` → viplee2012@gmail.com

Current default observed 2026-05-07: seat2 / `oc2` / hopejoycep@proton.me.

Priority order on depletion: `oc2` → `oc3` → `oc1`. If a model/API usage-depletion error occurs, try the same OpenClaw command/session launch under the next available shortcut rather than repeatedly retrying the depleted seat. Do not rotate seats for normal failures; only for provider quota/usage/auth-limit depletion.
