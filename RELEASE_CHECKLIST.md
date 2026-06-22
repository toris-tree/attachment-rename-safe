# Release Checklist

## Install steps

1. Download the release zip.
2. Unzip into `.obsidian/plugins/attachment-rename-safe`
3. Enable **Attachment Rename Safe** in Obsidian community plugins.
4. Run `Rename attachments referenced in the current note` from the command palette.

## Supported link formats

- `![[image.png]]`
- `[[files/doc.pdf]]`
- `![[folder/photo.jpg|Cover]]`
- `![Alt](images/photo.png)`
- `[PDF](files/doc.pdf)`

## Known limits

- Only updates links in the current note.
- Skips ambiguous basename-only wikilinks.
- Skips wikilinks without a file extension.
- Skips missing files.
- Skips `.md` note links.
- Undo is a local log only in this beta.

## How to report bugs

Please include:

- Obsidian version
- OS
- sample link format
- whether the file existed and where
- what preview was shown
- what result you expected

## What not to expect

- No batch vault cleanup
- No folder rules
- No Pro/license features
- No vault-wide rename pass
- No cloud sync or telemetry
