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

## Local model roles

- `qwen3:4b` → memory summarizing, memory writing, recall cleanup
- `qwen2.5vl:7b` → screenshots / visual desktop control
- `qwen-local-default-64k:latest` → fallback for long context or if `qwen3:4b` fails
- `qwen-local-default:latest` → avoid unless needed

## OpenAI OAuth seat shortcuts

Use these shell shortcuts to launch OpenClaw under a specific OAuth profile if the active seat hits usage/depletion/API-limit errors:

- `oc1` → `openclaw --profile seat1` → newadsforsam@gmail.com
- `oc2` → `openclaw --profile seat2` → hopejoycep@proton.me
- `oc3` → `openclaw --profile seat3` → viplee2012@gmail.com

Current default observed 2026-05-07: seat2 / `oc2` / hopejoycep@proton.me.

Priority order on depletion: `oc2` → `oc3` → `oc1`. If a model/API usage-depletion error occurs, try the same OpenClaw command/session launch under the next available shortcut rather than repeatedly retrying the depleted seat. Do not rotate seats for normal failures; only for provider quota/usage/auth-limit depletion.
