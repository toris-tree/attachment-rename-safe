# Known Limits

- Only updates links in the current note.
- Only renames attachments that can be resolved safely.
- Basename-only wikilinks are skipped if more than one vault file matches.
- Wikilinks without a file extension are skipped.
- Does not rename `.md` note links.
- Does not batch across multiple notes or the whole vault.
- Undo is a local log for inspection in this MVP, not a full restore command.
