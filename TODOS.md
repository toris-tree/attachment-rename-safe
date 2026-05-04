# TODOS

## Next session (priority)
- [x] Rotate Telegram bot token (previous token was exposed in chat).
- [x] Update OpenClaw Telegram token config after rotation.
- [x] Restart gateway and validate Telegram send/receive.
- [ ] Confirm market `link H#` replies still work after token rotation.

## Workflow improvements
- [x] Enable balanced live command execution mode (exec approvals prompt-on-miss).
- [x] Run one harmless live exec test from assistant.
- [ ] Save rollback command to return to stricter approval mode.

## Completed today
- [x] Cleared ineffective `gateway.nodes.denyCommands` warning path.
- [x] Fixed credentials directory permissions to `700`.
- [x] Reached clean security audit baseline (0 critical / 0 warn).

## Backup follow-up (next time)
- [ ] After each auto/manual backup, manually verify files exist in `/mnt/d/openclaw-backups` (Windows D:) using `ls -lh`.
- [ ] Ensure every backup event is recorded in the same day’s memory file with:
  - Summary of tasks today
  - Codes ran today (grouped) + why

## Backlog
- [ ] Ingredients checker: currently disabled in hook readiness checks. Park until market signal assistant Sentinel/proposal work is complete; later decide whether to re-enable, retire, or repair it.
