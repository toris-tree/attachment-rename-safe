#!/usr/bin/env python3
import argparse
import json
import os
import sys
import tempfile
import subprocess
from faster_whisper import WhisperModel


def to_wav(input_path: str) -> str:
    # Convert to 16k mono wav for consistent decoding.
    out = tempfile.mktemp(suffix=".wav")
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        input_path,
        "-ac",
        "1",
        "-ar",
        "16000",
        out,
    ]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + p.stderr.decode("utf-8", errors="ignore"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path", help="Path to audio file (ogg/opus/mp3/wav/etc)")
    ap.add_argument("--model", default=os.environ.get("WHISPER_MODEL", "small"))
    ap.add_argument("--language", default=os.environ.get("WHISPER_LANGUAGE"))
    ap.add_argument("--device", default=os.environ.get("WHISPER_DEVICE", "cuda"), choices=["cuda", "cpu", "auto"])
    ap.add_argument("--compute-type", default=os.environ.get("WHISPER_COMPUTE_TYPE", "float16"))
    ap.add_argument("--beam-size", type=int, default=int(os.environ.get("WHISPER_BEAM_SIZE", "5")))
    args = ap.parse_args()

    in_path = args.path
    if not os.path.exists(in_path):
        print(f"File not found: {in_path}", file=sys.stderr)
        sys.exit(2)

    wav = None
    try:
        wav = to_wav(in_path)
        device = args.device
        if device == "auto":
            device = "cuda" if os.environ.get("NVIDIA_VISIBLE_DEVICES") else "cpu"

        model = WhisperModel(args.model, device=device, compute_type=args.compute_type)
        segments, info = model.transcribe(
            wav,
            language=args.language,
            beam_size=args.beam_size,
            vad_filter=True,
        )

        text_parts = []
        segs = []
        for s in segments:
            text_parts.append(s.text)
            segs.append({"start": s.start, "end": s.end, "text": s.text})

        out = {
            "model": args.model,
            "language": info.language,
            "language_probability": info.language_probability,
            "text": "".join(text_parts).strip(),
            "segments": segs,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    finally:
        if wav and os.path.exists(wav):
            try:
                os.remove(wav)
            except Exception:
                pass


if __name__ == "__main__":
    main()
