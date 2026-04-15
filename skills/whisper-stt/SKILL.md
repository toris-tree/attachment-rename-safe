---
name: whisper-stt
description: Local speech-to-text in WSL using faster-whisper (GPU) for transcribing Telegram voice notes or audio files.
---

# Whisper STT (local)

Use when the user wants voice notes (e.g., Telegram) transcribed locally.

## Prereqs
- WSL Ubuntu with NVIDIA GPU passthrough working
- `ffmpeg`
- Python venv with `faster-whisper`

## Script

Transcribe an audio/voice-note file (ogg/opus/mp3/wav):

```bash
source ~/.venvs/whisper/bin/activate
python ~/.openclaw/workspace/skills/whisper-stt/scripts/transcribe.py /path/to/audio.ogg
```

Options:
- `--model` (default: `small`)
- `--language` (optional; e.g. `en`)

## Telegram wiring (manual)

1) Download the voice note file to disk (OpenClaw logs/UI can show attachment path).
2) Run the transcribe script.
3) Paste transcript back to the agent.

(Automation: once we confirm where OpenClaw stores incoming Telegram voice notes, we can add a command/skill wrapper.)
