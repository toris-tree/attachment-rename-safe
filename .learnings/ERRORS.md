# Errors Log

Command failures, exceptions, and unexpected behaviors.

---
## [ERR-20260314-001] backup_verification_contract

**Logged**: 2026-03-14T10:15:49-04:00
**Priority**: high
**Status**: resolved
**Area**: infra

### Summary
Backup verification can miss automated backups because archive naming and verification rules are inconsistent across the backup scripts.

### Error
```text
scripts/openclaw_backup_to_d.sh writes:
- openclaw-config.auto.$TS.tar.gz
- openclaw-workspace.auto.$TS.tar.gz

scripts/verify_backups.sh searches only:
- find "$BACKUP_DIR" -name '*.tgz'
```

### Context
- `USER.md` requires every backup to be verified with `ls -lh /mnt/d/openclaw-backups` and recorded in the daily memory file.
- `scripts/openclaw_backup_to_d.sh` creates `.tar.gz` archives and copies them to `/mnt/d/openclaw-backups`, but does not append the required memory entry.
- `scripts/verify_backups.sh` only looks for `*.tgz`, so weekly verification can ignore the automated backups produced by the repo itself.
- Existing memory entries show manual backup logging and separate weekly verification notes instead of one reusable flow.

### Suggested Fix
Unify backup archive detection (`*.tgz` and `*.tar.gz`), then move create/copy, verification, and daily-memory append into a single reusable backup-maintenance command or shared helper.

### Metadata
- Reproducible: yes
- Related Files: USER.md, scripts/openclaw_backup_to_d.sh, scripts/verify_backups.sh, memory/2026-03-13.md

### Resolution
- **Resolved**: 2026-03-14T10:20:35-04:00
- **Commit/PR**: uncommitted workspace changes
- **Notes**: `scripts/verify_backups.sh` now routes through the shared backup workflow, which detects both `*.tgz` and `*.tar.gz` and uses the same verification path as backup creation.

---

## [ERR-20260317-001] gog auth list

**Logged**: 2026-03-17T19:02:18Z
**Priority**: medium
**Status**: pending
**Area**: config

### Summary
`gog auth list` failed in non-interactive mode because the keyring backend requested a password via TTY.

### Error
```
read token for tori.oc2660@gmail.com: read token: no TTY available for keyring file backend password prompt; set GOG_KEYRING_PASSWORD
```

### Context
- Command attempted: `gog auth list`
- Environment: OpenClaw exec without TTY
- Goal: inspect configured Google accounts before guiding account linking

### Suggested Fix
Run gog auth commands in an interactive shell with the keyring password available, or configure `GOG_KEYRING_PASSWORD` for non-interactive access.

### Metadata
- Reproducible: unknown
- Related Files: .learnings/ERRORS.md

---

## [ERR-20260317-002] discovery printf header

**Logged**: 2026-03-17T21:12:41Z
**Priority**: low
**Status**: pending
**Area**: config

### Summary
A read-only discovery shell command failed because `printf` parsed a leading `---` as an invalid option in this shell context.

### Error
```
/bin/bash: line 2: printf: --: invalid option
printf: usage: printf [-v var] format [arguments]
```

### Context
- Command attempted: multi-step discovery command using `printf '--- ...'`
- Environment: bash under OpenClaw exec
- Goal: inspect existing Gmail/automation-related files without changing anything

### Suggested Fix
Use `printf '%s
' '--- header ---'` or `echo` when the format string begins with `-`.

### Metadata
- Reproducible: yes
- Related Files: .learnings/ERRORS.md

---

## [ERR-20260319-003] gog sheets token revoked

**Logged**: 2026-03-19T22:11:49.552711+00:00
**Priority**: high
**Status**: pending
**Area**: config

### Summary
Bill email automation setup hit a Google Sheets OAuth failure because the stored token for `tori.oc2660@gmail.com` is expired or revoked.

### Error
```
RuntimeError: Put "https://sheets.googleapis.com/v4/spreadsheets/1W5R1kjA7vuao5Og_Fifk-1nHPtQzDYC7-PTVJt0w3P8/values/Bills%21A1%3AE1?alt=json&prettyPrint=false&valueInputOption=USER_ENTERED": round trip: oauth2: "invalid_grant" "Token has been expired or revoked."
```

### Context
- Operation: running the new bill email detector wrapper during automation setup
- Gmail reads for `scehpa@gmail.com` still work with `gog`
- Earlier Sheets access worked, but the current token for `tori.oc2660@gmail.com` failed during a later write path
- The spreadsheet is owned by `tori.oc2660@gmail.com`, and `scehpa@gmail.com` has editor access

### Suggested Fix
Re-auth Sheets for `tori.oc2660@gmail.com`, or switch the bill automation's Sheets account to `scehpa@gmail.com` since that account already has editor access to the target spreadsheet.

### Metadata
- Reproducible: yes
- Related Files: scripts/bill_email_detector.py, automation/bill-email-detector.json, .secrets/bill-email-detector.env

---
## [ERR-20260329-002] git_commit_missing_identity

**Logged**: 2026-03-29T08:16:20-04:00
**Priority**: medium
**Status**: pending
**Area**: config

### Summary
Git commit failed in workspace because user.name/user.email are not configured for this repo/session environment.

### Error
```
Author identity unknown
fatal: empty ident name (for <tori@AsusA17.localdomain>) not allowed
```

### Context
- Operation attempted: commit memory update after recording Signal voice-pipeline troubleshooting context
- Command: git -C /home/tori/.openclaw/workspace commit -m "docs: record signal voice pipeline troubleshooting context"

### Suggested Fix
Set repo-local or global git user.name and user.email before committing, or have user provide preferred commit identity.

### Metadata
- Reproducible: yes
- Related Files: /home/tori/.openclaw/workspace/memory/2026-03-29.md

---
## [ERR-20260329-003] signal_instrumentation_runtime_scope_breakage

**Logged**: 2026-03-29T08:22:34-04:00
**Priority**: high
**Status**: pending
**Area**: config

### Summary
Low-level Signal transport instrumentation patch broke live Signal replies with ReferenceError: runtime is not defined.

### Error
```
[signal] final reply failed: ReferenceError: runtime is not defined
```

### Context
- Operation attempted: instrument absolute lowest-level Signal send call for forensic logging
- Result: inbound Signal from +17577530396 was received, but final reply path crashed before send
- Cause: inserted runtime.log in a low-level sendMessageSignal implementation where runtime is not in scope

### Suggested Fix
Use console.log or another in-scope logger at low-level transport layer; verify with node --check and immediate live restart.

### Metadata
- Reproducible: yes
- Related Files: /home/tori/.nvm/versions/node/v22.22.0/lib/node_modules/openclaw/dist/*.js
- See Also: ERR-20260329-002

---
## [ERR-20260418-001] lostark-theme-command-schema-drift

**Logged**: 2026-04-18T16:18:00-04:00
**Priority**: high
**Status**: pending
**Area**: backend

### Summary
Discord slash command payloads for `/theme` were observed arriving with legacy option name `name` even after command changes to `style`, causing theme failures and stale fallback behavior.

### Error
```
TypeError [CommandInteractionOptionNotFound]: Required option "name" not found.
DiscordAPIError[10062]: Unknown interaction
```

### Context
- Operation attempted: `/theme` and `/raids` after theme refactor
- The bot source expected `style`, but users still hit old command schema/state in Discord
- Added compatibility to accept both `style` and `name`

### Suggested Fix
For slash command migrations, keep handlers backward-compatible for renamed option fields until Discord clients and registrations settle.

### Metadata
- Reproducible: yes
- Related Files: discord-lostark-bot/src/index.js

---
