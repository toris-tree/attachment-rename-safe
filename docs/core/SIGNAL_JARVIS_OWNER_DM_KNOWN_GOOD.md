# Signal/Jarvis Owner-DM Known-Good Restore Point

Date recorded: 2026-06-30

Scope: Signal/Jarvis owner-DM only. Music is intentionally excluded from this restore point.

## Anchor

- Git commit: `075bb9e`
- Git tag: `known-good-signal-jarvis-20260630`
- Dropoff archive: `/mnt/dropoff/OpenClaw/known-good/signal-jarvis-known-good-20260630.tar.gz`
- Runtime evidence snapshot: `runtime/local/known-good/signal-jarvis-runtime-20260630/`

## What Restore Covers

The restore helper restores only owner-DM/Jarvis routing files from the known-good tag:

- `hooks/tori-dm-unified-router/index.js`
- `tools/tori_dm_router.py`
- `plugins/tori-dm-claim-router/index.test.js`

It does not restore:

- `tools/music_downloader.py`
- `config/music_downloader.json`
- music runtime files
- Signal daemon transport configuration
- gateway/systemd unit files
- private runtime logs or raw Signal message bodies

Music work must not add music files to the restore helper's owner-DM allowlist. This marker is for Signal/Jarvis owner-DM recovery only.

## Runtime Evidence

The known-good runtime snapshot records:

- Signal daemon active
- OpenClaw gateway active
- fresh phone-originated Signal inbound observed
- `DIRECT_REPLY_SENT` observed
- `scripts/signal_health_check.sh --json` returned `pass:true`
- owner-DM local-context/Jarvis routing worked
- schedule request worked
- attention/status request worked
- recent task follow-up worked
- generic owner messages stayed in the Tori/OpenClaw lane

Evidence files:

- `runtime/local/known-good/signal-jarvis-runtime-20260630/service-status.txt`
- `runtime/local/known-good/signal-jarvis-runtime-20260630/signal_health_check.pass.json`
- `runtime/local/known-good/signal-jarvis-known-good-20260630.md`
- `/mnt/dropoff/OpenClaw/known-good/signal-jarvis-known-good-20260630.tar.gz`

## Restore

Run:

```bash
scripts/restore_known_good_signal_jarvis.sh
```

The helper backs up the current owner-DM diff under `runtime/local/known-good/restore-backups/`, restores the allowlisted files from `known-good-signal-jarvis-20260630`, and refuses any music path.

After restore, restart only the OpenClaw gateway if needed:

```bash
systemctl --user restart openclaw-gateway.service
```

Do not restart or edit Signal transport unless the active issue is explicitly Signal transport.

## Verify

Run:

```bash
scripts/verify_signal_jarvis_known_good.sh
```

The helper checks:

- `scripts/signal_health_check.sh --json`
- `openclaw-gateway.service` is active
- `signal-cli-daemon.service` is active

If live inbound proof is stale or missing, send a fresh phone-originated Signal smoke message such as `how are things` or `hello`, then rerun the verify command.
