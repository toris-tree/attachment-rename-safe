---
name: signal-dm-voice-reply
description: When an inbound Signal direct message includes audio media, send the next assistant reply in the same DM as a voice note using Piper TTS.
metadata:
  openclaw:
    emoji: "🎙️"
    events:
      - "message:preprocessed"
      - "message:sent"
    requires:
      bins:
        - "ffmpeg"
---

# Signal DM voice reply

Scope:
- Signal only
- Direct messages only
- Inbound audio/voice media only

Behavior:
- On inbound `message:preprocessed` with Signal DM audio media, mark the conversation `voiceNext=true`.
- On next outbound `message:sent` in the same Signal DM, synthesize a voice note with Piper and send it back to the same conversation.
- v1 does not delete or suppress the text reply; it adds the voice reply safely.


Unified fast path (scoped):
- For Signal DM `+17577530396` only, the hook dispatches a dedicated unified voice runner on inbound audio.
- The runner performs STT -> agent reply (`signal-fast52`) -> Piper TTS -> Signal voice send in one lifecycle.
- The legacy post-send voice reply path is skipped for that line to avoid duplicate voice notes.
- Other Signal DMs remain on the legacy path unchanged.

Timing markers written to `runtime/local/signal-dm-voice-reply/events.jsonl`:
- `ARMED`
- `UNIFIED_DISPATCHED`
- `UNIFIED_PIPELINE_START`
- `STT_DONE` / `STT_FAIL`
- `LLM_DONE` / `LLM_FAIL`
- `TTS_DONE` / `TTS_FAIL`
- `UNIFIED_VOICE_SENT`
- `LEGACY_SENT_SKIPPED_UNIFIED`
- `VOICE_SENT` / `VOICE_SEND_FAIL`
