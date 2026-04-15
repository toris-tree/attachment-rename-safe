---
name: voice-only-telegram
description: When an inbound Telegram voice note transcript contains the exact phrase "respond in voice", send the assistant reply as a Telegram voice note (Piper TTS) and delete the text reply.
metadata: { "openclaw": { "emoji": "🗣️", "events": ["message:received", "message:sent"], "requires": { "bins": ["ffmpeg"] } } }
---

# Voice-only Telegram replies (trigger phrase)

Trigger:
- Inbound message content contains the exact substring: `respond in voice`

Behavior:
- Next outbound Telegram message in the same conversation is converted to an OGG/Opus voice note via Piper.
- The voice note is sent to the same chat.
- The original text message is deleted (voice-only UX).
