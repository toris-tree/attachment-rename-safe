# Launch Post Draft

Built a tiny free Obsidian plugin called **Attachment Rename Safe**.

It does one job: rename attachments referenced in the current note, show a preview first, update the links in that note, and skip ambiguous cases instead of guessing.

Current beta scope:

- supports attachment wikilinks with file extensions
- supports markdown image/file links
- current note only
- no telemetry, no cloud, no account
- automated tests and packaged local-vault smoke test passed
- manual Obsidian desktop GUI click-through is still pending on my side

I’m specifically looking for feedback on:

- weird link formats
- collision cases
- whether current-note-only feels right
- whether people actually want batch/rules later

If you try it, please include your Obsidian version, OS, and the exact link format that failed.
