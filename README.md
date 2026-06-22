# Attachment Rename Safe

Rename attachments referenced in the current note with a preview first.

Status: packaged beta, automated tests passed, packaged local-vault smoke test passed, manual Obsidian desktop GUI click-through still pending.

## What it does

- Adds one command: `Rename attachments referenced in the current note`
- Previews `old filename -> new filename` before applying changes
- Renames only files that can be resolved safely
- Updates links in the current note only
- Stores a local undo log in the plugin data file

## Supported links

- Wikilinks with an extension: `![[image.png]]`, `[[docs/file.pdf]]`, `![[folder/photo.jpg|Cover]]`
- Markdown links: `![Alt](images/photo.png)`, `[PDF](files/doc.pdf)`

## Safety rules

- Skips missing files
- Skips basename-only wikilinks that match multiple files in the vault
- Skips wikilinks without a file extension
- Skips markdown links to `.md` notes
- Never sends file content anywhere

## Install

1. Download the release package.
2. Unzip it into your vault plugins directory as:
   `.obsidian/plugins/attachment-rename-safe`
3. Enable **Attachment Rename Safe** in Obsidian community plugins.
4. Open a note with local attachment links.
5. Run the command palette action:
   `Rename attachments referenced in the current note`

## Naming behavior

- If one attachment is renamed: `Note Title - Attachment.ext`
- If multiple attachments are renamed: `Note Title - 01.ext`, `Note Title - 02.ext`, ...
- If a target name already exists, the plugin adds ` (2)`, ` (3)`, and so on.

## Local undo log

The plugin stores the last 20 rename operations in its local plugin data file so you can inspect what changed.

## Report a bug

Please include:

- Obsidian version
- OS
- the exact link format used
- whether the link was a wikilink or markdown link
- what you expected to be renamed
- what the plugin preview showed instead

## Development

```bash
npm test
npm run check
```
