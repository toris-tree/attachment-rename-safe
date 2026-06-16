# Lost Ark Bot — Productization Track

An **isolated** staging / publish-readiness layer for the Lost Ark Discord bot.
Nothing here is imported or executed by the live guild bot (`../src/index.js`),
so it cannot change production behavior. It is a parallel track you adopt
deliberately.

## The golden rule

> The live bot is `lostark-bot.service` → `../src/index.js`, guild-scoped to
> `1061408200840200292`, using `../lostark.db`. **None of that is touched here.**

Every tool in this track:

- defaults its database to `lostark.staging.db` (never `lostark.db`);
- refuses to **write** to `lostark.db` without `--allow-production`;
- uses a separate single-instance lock (`.bot-instance.staging.lock`);
- keeps all paid/experimental capability behind disabled-by-default flags.

## Layout

| Path | Purpose |
|------|---------|
| `config.js` | Deployment profile (`guild` vs `public`) + feature flags. Safe defaults. |
| `lib/customid.js` | Versioned `custom_id` codec + stale-view detection (self-heal). |
| `lib/entitlements.js` | Plan/subscription abstraction; Discord Premium Apps-ready. |
| `lib/toonlimits.js` | Plan limits that **lock** overflow toons (never delete). |
| `lib/logger.js` / `lib/errors.js` | JSON logging + per-failure error IDs. |
| `ops/backup.js` | Online `.backup()` snapshots (safe while bot is live). |
| `ops/restore.js` | Guarded restore (safety snapshot, won't clobber a running DB). |
| `ops/migrate.js` | Versioned, transactional migrations w/ auto-backup + dry-run. |
| `ops/diagnostics.js` | Read-only health snapshot + per-user data export. |
| `staging-db.js` | Staging data layer (separate from `../src/db.js`). |
| `staging-bot.js` | Runnable staging bot wiring all modules together. |
| `migrations/*.sql` | `0001` = faithful baseline, `0002` = productization columns. |
| `systemd/lostark-bot-staging.service` | Service template — **not installed**. |

## Run the tests (safe — temp DBs only)

```bash
cd productization
npm test          # 37 tests, all on throwaway temp databases
```

## Stand up staging WITHOUT touching production

1. Create a **second** Discord application + bot (Developer Portal). This gives
   you a staging token that is different from production.
2. `cp ../.env.staging.example ../.env.staging` and fill in the staging token +
   client id. Keep `BOT_PROFILE=public` (or point `guild` at a private test
   guild — never the live one).
3. Initialize the staging database:
   ```bash
   npm run migrate            # creates/upgrades lostark.staging.db
   npm run migrate:dry        # preview pending migrations any time
   ```
4. (Optional) seed it from a production snapshot, fully offline:
   ```bash
   npm run backup -- --db ../lostark.db --out ../backups   # read-only on prod
   npm run restore -- --from ../backups/lostark.db.<ts>.bak --to ../lostark.staging.db --yes
   ```
5. Register staging commands and run the bot:
   ```bash
   npm run staging:deploy     # publishes slash commands for the staging app
   npm run staging            # starts the staging bot (separate lock + DB)
   ```

The staging bot **aborts on startup** if it detects it would touch production
(same token, the prod DB, or the live guild).

## Backups / restore / diagnostics against production (read-only is fine)

```bash
npm run backup -- --db ../lostark.db --out ../backups     # safe, read-only
npm run diag -- health --db ../lostark.db                 # safe, read-only
npm run diag -- export --user <id> --db ../lostark.db     # safe, read-only
# Writes to prod require an explicit override AND a stopped bot:
npm run restore -- --from <backup> --to ../lostark.db --allow-production --yes
```

See `docs/MATURITY.md` for what is ready at each launch stage and what remains.
