# Music Downloader Capability Contract

capability_name:
music_downloader

purpose:
Let Sam ask Tori over Signal to add music requests to the existing Zephy1 music download queue, inspect queue health, and run the existing safe queue runner without exposing shell access.

user_facing_intents_or_commands:
- `music add <free text>`
- natural language add intents such as `download <song>`, `get <artist/title>`, `add <artist/title>`
- broad/playlist preview intents such as `download this week's top kpop hits`, `download top 10 kpop hits`, and `download playlist <url>`
- `music status`
- `music run`
- `music last`
- `music retry <queue_id>` / `music retry last`
- `music alternatives <artist/title>`
- `music pick <number>`
- `music cancel`
- `music recent`
- `music failures`
- `music partials`

allowed_reads:
- Zephy1 `Z:\music\manifests\download_queue.csv`
- Zephy1 `Z:\music\logs\yt-dlp-mp4-archive.txt`
- Zephy1 `Z:\music\logs\yt-dlp-mp3-archive.txt`
- read-only `yt-dlp` search/playlist metadata for previewing individual music candidates
- local `runtime/local/music-downloader/pending.json`
- local `runtime/local/music-downloader/audit.jsonl`
- local `config/music_downloader.json`

allowed_writes:
- append/update Zephy1 `Z:\music\manifests\download_queue.csv` only through `Z:\music\tools\add-download-queue.ps1`
- local pending confirmation state under `runtime/local/music-downloader/pending.json`
- local last-queued batch state under `runtime/local/music-downloader/last_batch.json`
- local active run target state under `runtime/local/music-downloader/active_run_target.json`
- local terminal run result under `runtime/local/music-downloader/last_terminal_result.json`
- last failed Signal delivery copy under `runtime/local/music-downloader/last_failed_reply.json`
- local audit log under `runtime/local/music-downloader/audit.jsonl`
- copy completed downloaded files to `/mnt/dropoff/music/`
- local config only when intentionally changing kill-switch defaults

allowed_execution_wrappers:
- Zephy1 `Z:\music\tools\add-download-queue.ps1`
- Zephy1 `Z:\music\tools\safe-run-download-queue.ps1`
- read-only Zephy1 PowerShell snippets limited to queue/log/status inspection
- read-only `yt-dlp` metadata/search probes for resolving ambiguous requests
- SSH stdout byte-stream copy from completed Zephy1 queue paths to `/mnt/dropoff/music/`

forbidden_actions:
- arbitrary shell or arbitrary PowerShell from Signal
- direct execution of `Z:\music\tools\run-download-queue.ps1`
- deleting, renaming, overwriting, cleaning, or moving downloaded media
- broad filesystem search outside `Z:\music`
- printing cookies, tokens, secrets, or broad private paths
- adding unconfirmed ambiguous requests
- silently queueing broad/top-hit or playlist requests without a preview
- prioritizing official MVs over clean released audio by default
- queueing Shorts, snippets, previews, reactions, fan edits, long mixes, nonstop videos, hour-long compilations, or single-video top-hit mixes by default
- using `scp`/`sftp` against Windows `Z:` paths for export
- autonomous retries that mutate state after failure
- deleting, moving, or corrupting Zephy's source copy during Dropoff export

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
- Broad/top-hit and playlist requests must first produce a preview with accepted/skipped candidates and reasons.
- Default broad cap is 30 tracks. Sam may reply `10`, `30`, `all`, `confirm`, `cancel`, `MV ok`, or `broadcast ok`.
- Clean released audio, topic tracks, album/single tracks, and official lyric/audio uploads rank above official MVs.
- Audio-only title searches must classify search results before offering picker choices. MV, broadcast/stage/performance, dance-practice, STUDIO CHOOM, Shorts, and untrusted lyric/fan uploads are not preferred MP3 candidates. The word `live` alone is not a title-based reject reason; active livestream metadata is still filtered by `!is_live`.
- If no trusted audio-safe source is visible, Tori must say that clearly and ask whether Sam wants to allow MV/video/performance sources or search a different source/query. Do not queue blocked video/performance sources as MP3 picks by default.
- Official MV sources require explicit `MV ok` or similar approval. Trusted broadcast/live/stage variants require explicit `broadcast ok`, `performance ok`, or `live ok`; dance practice remains blocked.
- `MV ok` authorizes showing/selecting official MV sources, but it does not authorize MP3 extraction from MVs. Audio-only official MV selections must say that MP3 extraction from MV is blocked by runner policy and must not claim or start an export.
- `broadcast ok` authorizes trusted broadcast/stage/performance sources from SBS, MBC, KBS, STUDIO CHOOM, or artist-linked/official uploaders for MP3 attempts. It does not authorize dance practice, concert, fancam, cover, reaction, untrusted fan uploads, or plain official MV/music-video MP3 extraction.
- Approved broadcast/live/stage sources are last-resort MP3 candidates. Picker replies must warn that Zephy's safe runner may still skip them on title or duration policy, and a skipped row must surface the short yt-dlp reason when available.
- Trusted broadcast/live/stage MP3 attempts use the narrower approved-source duration filter `!is_live & duration >= 135 & duration <= 330`; normal/default MP3 attempts keep the stricter `duration >= 180` lower bound. Title reject patterns must not reject solely on the word `live`.
- Short authorization replies such as `MV ok`, `broadcast ok`, `performance ok`, and `live ok` are music follow-ups when a pending music authorization decision exists. They must be claimed before owner-general/status/Ambient routes and must resume the exact pending request.
- If such an authorization reply arrives with no pending music decision, return a neutral music response saying no authorization is waiting; do not route it to system status.
- Too-vague requests must ask for artist/title/link/lyrics fragment.
- `music run` is allowed only through `safe-run-download-queue.ps1` and only when `allow_run` is enabled.
- Destructive, filesystem cleanup, credential, or non-music requests are refused.

dropoff_export:
- After `music run` completes successfully, completed single-track files are copied flat under `/mnt/dropoff/music/`; multi-track batch/playlist exports may use `/mnt/dropoff/music/<safe-folder>/`.
- Exported filenames must be normalized to `Artist - Song Title.mp3` for MP3 output. Preserve Korean/Mandarin Unicode, remove date/broadcast/source/quality clutter, and suffix collisions with a short queue ID.
- Export attribution must use persisted batch/queue row IDs from the active run target, not mutable `last_batch.json` artist/title guesses. `last_batch.json` is historical/status context only and must not drive a fresh export claim by itself.
- If a selected track is already in the queue, resolve and persist the matching queue row ID as the active run target before telling Sam to run it.
- If a completed file is already present in Dropoff with the same size, report `already_exported` with filename, byte size, and queue ID instead of claiming a new export.
- If no active run target exists and the historical last batch is already exported, `music run` must say so explicitly and must not run or claim fresh export work from that stale batch.
- `music run` must tolerate undecodable SSH/safe-runner output, record a terminal result, and never rerun just because reply delivery failed.
- If Signal delivery fails after a terminal music result is built, the reply text is persisted to `last_failed_reply.json`.
- `music last` returns the last terminal music result without touching the queue or runner.
- Skipped rows must include a user-visible reason when the adapter can infer one, such as missing query, runner source policy, yt-dlp filter/title rejection, yt-dlp no-output, or explicit row error.
- `music retry <queue_id>` is explicit only. It may reset an exact retryable row, but must not silently rerun policy-skipped rows that would be rejected again.
- Broad K-pop requests use a dated folder such as `/mnt/dropoff/music/kpop-hits-YYYY-MM-DD/`.
- Direct song requests export flat, such as `/mnt/dropoff/music/IU - Good Day.mp3`.
- Export is copy/sync only, not a destructive move. Each copied file must exist locally and have nonzero size before reporting success.
- If export fails, keep Zephy's source copy intact and report a clear unavailable/failure reason without shell or PowerShell internals.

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
