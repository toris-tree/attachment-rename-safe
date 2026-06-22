# Attachment Rename Safe 0.1.0 Beta

Tiny free Obsidian plugin for one job:

Rename attachments referenced in the current note, preview the file changes first, update the links in that note, and skip ambiguous cases instead of guessing.

Validation status:

- automated tests passed
- packaged plugin smoke-tested in a local vault
- manual Obsidian desktop GUI click-through is still pending

## Download

- `attachment-rename-safe-0.1.0.zip`

## What it supports

- Wikilinks with file extensions:
  - `![[image.png]]`
  - `[[files/doc.pdf]]`
  - `![[folder/photo.jpg|Cover]]`
- Markdown image/file links:
  - `![Alt](images/photo.png)`
  - `[PDF](files/doc.pdf)`

## What it does not do

- No batch vault cleanup
- No folder rules
- No vault-wide rewrite
- No telemetry
- No cloud sync
- No account
- No Pro/license system

## Known limits

- Only updates links in the current note.
- Skips ambiguous basename-only wikilinks.
- Skips wikilinks without a file extension.
- Skips missing files.
- Skips `.md` note links.
- Undo is a local log only in this beta.

## Install

1. Unzip into `.obsidian/plugins/attachment-rename-safe`
2. Enable **Attachment Rename Safe** in Obsidian community plugins
3. Run `Rename attachments referenced in the current note`

## Bug reports

Please include:

- Obsidian version
- OS
- exact link format used
- whether it was a wikilink or markdown link
- what the preview showed
- what you expected instead

Docs included in the package:

- `README.md`
- `PRIVACY.md`
- `KNOWN_LIMITS.md`
- `DEMO_SCRIPT.md`
- `RELEASE_CHECKLIST.md`
