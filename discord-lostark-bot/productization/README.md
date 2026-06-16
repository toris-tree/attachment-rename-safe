# Lost Ark Bot — Productization Track (MERGED into the live bot)

This track has been **merged into the live guild bot**. The config / lib / ops /
migrations were promoted from `productization/` into `../src/` and are now
imported by `../src/index.js`. The current guild bot is the **production canary**:
it runs the future public-product architecture (versioned UI, error IDs,
diagnostics, backups, safer migrations) with every paid/public capability
**disabled by default**, so current user behavior is unchanged.

## Where the code lives now

| Now in `src/` | Purpose |
|---------------|---------|
| `src/config.js` | Deployment profile (`guild` default / `public`) + feature flags. |
| `src/lib/customid.js` | Versioned `custom_id` codec + stale-view detection (self-heal). |
| `src/lib/entitlements.js` | Plan/subscription abstraction; Discord Premium Apps-ready (off). |
| `src/lib/toonlimits.js` | Plan limits that **lock** overflow toons (never delete). |
| `src/lib/logger.js` / `src/lib/errors.js` | JSON logging + per-failure error IDs. |
| `src/ops/backup.js` | Online `.backup()` snapshots (safe while the bot is live). |
| `src/ops/restore.js` | Guarded restore (safety snapshot, won't clobber a running DB). |
| `src/ops/migrate.js` | Versioned, transactional migrations w/ auto-backup + dry-run. |
| `src/ops/diagnostics.js` | Read-only health snapshot + per-user data export. |
| `src/migrations/*.sql` | `0001` = faithful baseline, `0002` = productization columns. |
| `src/staging-db.js` | Staging/public data layer (separate from `../src/db.js`). |
| `src/staging-bot.js` | Runnable staging/public bot prototype. |
| `../test/*.test.js` | 37 node:test tests (run from the bot root). |

What's left here: this README, `docs/MATURITY.md`, and the (uninstalled)
`systemd/lostark-bot-staging.service` template.

## Feature flags (all default to the SAFE value — see `src/config.js`)

| Flag | Default | Effect when ON |
|------|---------|----------------|
| `FLAG_PREMIUM_ENABLED` | `false` | Look up Discord entitlements for a SKU; otherwise everyone is FREE. |
| `FLAG_TOON_LIMIT_ENFORCED` | `false` | Cap toons per plan (locks overflow, never deletes). Off ⇒ unlimited. |
| `FLAG_STALE_VIEW_HEALING` | `true` | Re-render a fresh panel when a stale/old-version button fails. |
| `FLAG_DIAGNOSTICS_ENABLED` | `false` | Register `/botinfo`, `/diag`, `/exportmydata`. Off ⇒ not registered. |
| `FLAG_STRUCTURED_LOGGING` | `true` | One JSON log line per event. |

## Ops against the LIVE bot (run from the bot root)

```bash
npm run backup:live     # read-only consistent snapshot of lostark.db -> backups/
npm run health:live     # read-only health snapshot (counts, integrity, schema)
npm run migrate:dry     # preview pending migrations on lostark.db (no writes)
# A real prod migration is GATED and auto-backs-up first. STOP the bot first:
#   systemctl --user stop lostark-bot.service
#   npm run migrate:live           # applies 0001+0002 to lostark.db
#   systemctl --user start lostark-bot.service
npm test                # 37 tests, throwaway temp DBs only
```

## Stand up staging / a public beta WITHOUT touching production

1. Create a **second** Discord application + bot. That gives a staging token
   different from production.
2. `cp .env.staging.example .env.staging` and fill in the staging token +
   client id. Keep `BOT_PROFILE=public` (or point `guild` at a private test
   guild — never the live one).
3. Run the staging bot (separate lock + DB; migrations run on open):
   ```bash
   node src/staging-bot.js --deploy --deploy-only   # register staging commands
   node src/staging-bot.js                            # start staging bot
   ```

The staging bot **aborts on startup** if it would touch production (same token,
the prod DB, or the live guild). See `docs/MATURITY.md` for launch-stage status.
