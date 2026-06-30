#!/usr/bin/env bash
# Restore the known-good Signal/Jarvis owner-DM code paths only.
# Guardrail for future music work: do not add music downloader/config/runtime
# paths here. Music is explicitly excluded from this restore point.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

TAG="known-good-signal-jarvis-20260630"
COMMIT="075bb9e"
BACKUP_DIR="runtime/local/known-good/restore-backups"
CHECK_ONLY=0

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

if [ "${1:-}" = "--check" ]; then
  CHECK_ONLY=1
elif [ "${1:-}" != "" ]; then
  fail "usage: $0 [--check]"
fi

OWNER_DM_PATHS=(
  "hooks/tori-dm-unified-router/index.js"
  "tools/tori_dm_router.py"
  "plugins/tori-dm-claim-router/index.test.js"
)

FORBIDDEN_RE='(^|/)(music_downloader|music-downloader|MUSIC_DOWNLOADER)(/|$)|^tools/music_downloader\.py$|^config/music_downloader\.json$'

git rev-parse --verify "$TAG^{commit}" >/dev/null 2>&1 || fail "missing known-good tag: $TAG"

tag_commit="$(git rev-parse --short "$TAG^{commit}")"
if [ "$tag_commit" != "$COMMIT" ]; then
  fail "tag $TAG points to $tag_commit, expected $COMMIT"
fi

for path in "${OWNER_DM_PATHS[@]}"; do
  if printf '%s\n' "$path" | grep -Eq "$FORBIDDEN_RE"; then
    fail "refusing to restore music path from Signal/Jarvis restore set: $path"
  fi
  git cat-file -e "$TAG:$path" 2>/dev/null || fail "known-good tag does not contain $path"
done

if [ "$CHECK_ONLY" = "1" ]; then
  printf 'Restore contract OK for %s (%s).\n' "$TAG" "$COMMIT"
  printf 'Music files are excluded by allowlist and deny guard.\n'
  exit 0
fi

mkdir -p "$BACKUP_DIR"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
backup_patch="$BACKUP_DIR/signal-jarvis-owner-dm-before-restore-$stamp.patch"

git diff -- "${OWNER_DM_PATHS[@]}" > "$backup_patch"
if [ ! -s "$backup_patch" ]; then
  rm -f "$backup_patch"
  backup_patch="none-needed"
fi

git restore --source "$TAG" -- "${OWNER_DM_PATHS[@]}"

printf 'Restored Signal/Jarvis owner-DM files from %s (%s).\n' "$TAG" "$COMMIT"
printf 'Music files were not restored or modified.\n'
printf 'Backup patch: %s\n' "$backup_patch"
printf 'Next: systemctl --user restart openclaw-gateway.service && scripts/verify_signal_jarvis_known_good.sh\n'
