#!/usr/bin/env bash
set -euo pipefail

TS="$(date +%Y%m%d_%H%M%S)"
DST_BASE="/mnt/d/openclaw-backups"
TMP_BASE="/home/tori/openclaw-backups"
mkdir -p "$TMP_BASE"

CFG_OUT="$TMP_BASE/openclaw-config.auto.$TS.tar.gz"
WS_OUT="$TMP_BASE/openclaw-workspace.auto.$TS.tar.gz"

tar -czf "$CFG_OUT" -C /home/tori .openclaw
tar -czf "$WS_OUT" -C /home/tori/.openclaw workspace

if [ ! -d /mnt/d ]; then
  echo "ERROR: /mnt/d not available (Windows D: not mounted)." >&2
  exit 1
fi

mkdir -p "$DST_BASE"
cp -f "$CFG_OUT" "$DST_BASE/"
cp -f "$WS_OUT" "$DST_BASE/"

echo "Saved backups to $DST_BASE"
ls -lh "$DST_BASE"/openclaw-config.auto.$TS.tar.gz "$DST_BASE"/openclaw-workspace.auto.$TS.tar.gz
