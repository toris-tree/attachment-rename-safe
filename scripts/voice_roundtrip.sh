#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 /path/to/audio [model]"
  exit 1
fi

AUDIO_PATH="$1"
PROFILE_FILE="${VOICE_PROFILE_FILE:-$HOME/.openclaw/workspace/.stt_profile.env}"
if [[ -f "$PROFILE_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$PROFILE_FILE"
fi
MODEL="${2:-${WHISPER_MODEL:-small}}"
FAST_MODE="${FAST_MODE:-1}"
BEAM_SIZE="${WHISPER_BEAM_SIZE:-1}"

source "$HOME/.venvs/whisper/bin/activate"

# transcribe.py always normalizes input through ffmpeg now; older --preconvert
# flag was removed from the Python wrapper, so do not pass it here.
python "$HOME/.openclaw/workspace/skills/whisper-stt/scripts/transcribe.py" \
  "$AUDIO_PATH" \
  --model "$MODEL" \
  --beam-size "$BEAM_SIZE"
