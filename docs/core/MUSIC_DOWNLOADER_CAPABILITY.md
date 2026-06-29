# Music Downloader Capability Contract

capability_name:
music_downloader

purpose:
Let Sam ask Tori over Signal to add music requests to the existing Zephy1 music download queue, inspect queue health, and run the existing safe queue runner without exposing shell access.

user_facing_intents_or_commands:
- `music add <free text>`
- natural language add intents such as `download <song>`, `get <artist/title>`, `add <artist/title>`
- `music status`
- `music run`
- `music pick <number>`
- `music cancel`
- `music recent`
- `music failures`
- `music partials`

allowed_reads:
- Zephy1 `Z:\music\manifests\download_queue.csv`
- Zephy1 `Z:\music\logs\yt-dlp-mp4-archive.txt`
- Zephy1 `Z:\music\logs\yt-dlp-mp3-archive.txt`
- local `runtime/local/music-downloader/pending.json`
- local `runtime/local/music-downloader/audit.jsonl`
- local `config/music_downloader.json`

allowed_writes:
- append/update Zephy1 `Z:\music\manifests\download_queue.csv` only through `Z:\music\tools\add-download-queue.ps1`
- local pending confirmation state under `runtime/local/music-downloader/pending.json`
- local audit log under `runtime/local/music-downloader/audit.jsonl`
- local config only when intentionally changing kill-switch defaults

allowed_execution_wrappers:
- Zephy1 `Z:\music\tools\add-download-queue.ps1`
- Zephy1 `Z:\music\tools\safe-run-download-queue.ps1`
- read-only Zephy1 PowerShell snippets limited to queue/log/status inspection
- read-only `yt-dlp` metadata/search probes for resolving ambiguous requests

forbidden_actions:
- arbitrary shell or arbitrary PowerShell from Signal
- direct execution of `Z:\music\tools\run-download-queue.ps1`
- deleting, renaming, overwriting, cleaning, or moving downloaded media
- broad filesystem search outside `Z:\music`
- printing cookies, tokens, secrets, or broad private paths
- adding unconfirmed ambiguous requests
- autonomous retries that mutate state after failure

hosts_or_services_touched:
- Zephy1 via SSH alias `zephyrus`
- Signal direct-message hook through the existing Tori DM router

host_class:
Zephy1; managed actions allowed after checks.

signal_access:
Allowed only for Sam's personal Signal DM lane through deterministic music intents. Signal is a scoped intent surface, not an admin shell.

scheduler_access:
No autonomous schedule by default. A future scheduler may call read/status only unless this contract is updated.

confirmation_rules:
- High-confidence artist/title, known-title, or direct-link requests may enqueue.
- Ambiguous candidate sets must be stored durably and require `music pick <number>`.
- Too-vague requests must ask for artist/title/link/lyrics fragment.
- `music run` is allowed only through `safe-run-download-queue.ps1` and only when `allow_run` is enabled.
- Destructive, filesystem cleanup, credential, or non-music requests are refused.

audit_log:
Append one redacted JSONL row per add, pick, cancel, run, status, recent, failures, partials, refusal, and clarification at `runtime/local/music-downloader/audit.jsonl`.

status_command:
`python3 tools/music_downloader.py status --json`

kill_switch:
- config booleans in `config/music_downloader.json`: `enabled`, `allow_signal`, `allow_run`
- file switches:
  - `runtime/local/music-downloader/DISABLE`
  - `runtime/local/music-downloader/DISABLE_SIGNAL`
  - `runtime/local/music-downloader/DISABLE_RUN`

rollback_or_recovery:
- Disable with `runtime/local/music-downloader/DISABLE`.
- Remove pending choices with `music cancel`.
- If Zephy1 script patch fails, restore from the timestamped backup under `Z:\music\tools\backups\`.
- Existing manual queue workflow remains usable directly on Zephy1.

privacy_and_secrets_boundary:
Do not log raw Signal bodies for requests; log hashes, resolved artist/title, action, and status. Do not print or store cookies, tokens, secrets, or broad private paths. Music output paths may be summarized by status only.

manual_workflow_preserved:
Yes. Existing manual edits to `download_queue.csv`, manual `add-download-queue.ps1`, and manual safe runner usage remain valid.

