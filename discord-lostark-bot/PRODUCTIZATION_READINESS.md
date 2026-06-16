# Lost Ark Bot — Productization Readiness Report

Date: 2026-06-16 · Scope: make the bot publish-ready **without disrupting the
live guild deployment**.

## TL;DR

A new, fully **isolated** `productization/` track was added. The live bot
(`lostark-bot.service` → `src/index.js`, guild `1061408200840200292`,
`lostark.db`) was **not modified, redeployed, or migrated** — verified still
running and its files/DB untouched. All paid/experimental capability sits behind
disabled-by-default flags; all tooling defaults to a staging DB and refuses to
write to production without an explicit override. 37 automated tests pass against
throwaway temp DBs.

## What changed (all net-new; nothing existing edited)

```
productization/
  config.js                 deployment profile (guild|public) + feature flags (safe defaults)
  staging-db.js             staging data layer (separate from src/db.js)
  staging-bot.js            runnable staging bot; aborts if it would touch prod
  package.json              convenience scripts (isolated; live bot uses root one)
  README.md                 architecture + safe staging runbook
  lib/customid.js           versioned custom_id codec + stale-view self-heal
  lib/entitlements.js       plan/subscription abstraction (Discord Premium Apps-ready)
  lib/toonlimits.js         plan limits that LOCK overflow toons (never delete)
  lib/logger.js             dependency-free JSON structured logger
  lib/errors.js             error IDs + safe interaction-failure logging
  ops/_shared.js            CLI arg parsing + production-write guards
  ops/backup.js             online .backup() snapshots (safe while bot is live)
  ops/restore.js            guarded restore (safety snapshot, running-DB refusal)
  ops/migrate.js            versioned/transactional migrations, auto-backup, dry-run
  ops/diagnostics.js        read-only health snapshot + per-user data export
  migrations/0001_baseline.sql       faithful copy of the live schema
  migrations/0002_productization.sql toons.locked, users.plan, interaction_errors
  systemd/lostark-bot-staging.service service template (NOT installed)
  docs/MATURITY.md          MVP / public beta / paid-launch readiness split
  test/{config,lib,ops}.test.js      37 tests
.env.staging.example        staging env template (separate Discord app)
PRODUCTIZATION_READINESS.md this report
```

No edits to `src/*`, `lostark.db`, `.env`, `package.json` (root), or any systemd
unit. The live service does not import any file under `productization/`.

## Key architecture decisions

1. **Isolation over feature-flagging the live code.** Rather than threading
   flags through the running 1,500-line `src/index.js` (risk to production), the
   readiness work lives in parallel modules the live bot never imports. Adoption
   is a deliberate, reviewable cutover, not an accident.
2. **Profiles, not forks.** `config.js` derives command scope from a `profile`
   (`guild` → guild commands like today; `public` → global commands). Defaults
   reproduce current behavior and resolve to the prod DB only for the `guild`
   profile.
3. **Defense in depth against touching prod.** Three independent guards: tools
   default to `lostark.staging.db`; writing to `lostark.db` needs
   `--allow-production`; the staging bot aborts if its token equals prod, its DB
   is prod, or it is pinned to the live guild. Restore also refuses to clobber a
   DB whose bot process is alive.
4. **Stale-view self-heal.** `custom_id`s gain a `v<N>` segment; the decoder
   flags legacy/old-version ids as `stale`, so a click on a button from a
   pre-redeploy message re-renders cleanly instead of erroring.
5. **Downgrade locks, never deletes.** Over-limit toons get a `locked` flag and
   disappear from active panels but are fully retained and restored on upgrade.
6. **Entitlements are injectable + fail-open.** The premium provider takes a
   `fetchEntitlements` function (testable, decoupled from discord.js) and falls
   back to the free plan on any billing-API error.

## Validation performed

- `npm test` (in `productization/`): **37/37 pass**, exclusively on temp DBs in
  `os.tmpdir()` — zero reads/writes to `lostark.db`.
- Staging bot guards exercised live: refused on prod DB, refused on live guild
  id — **no lock file created, no prod access**, exit 1 in both cases.
- CLI smoke tests (migrate dry-run + apply, backup, diagnostics, prod-write
  refusal) run against a temp DB; stray artifacts cleaned.
- Confirmed post-work: `lostark-bot.service` still `active`, live PID unchanged,
  `lostark.db` and `src/*` mtimes unchanged by this work.

## Remaining blockers (before actual public/paid launch)

**Public beta**
- Multi-guild data model: rosters key on `discord_id` only, so the same user
  shares one roster across guilds. Decide global-per-user vs per-guild before
  wide release.
- No rate limiting / abuse protection for open traffic.
- Privacy policy + terms URLs required for the Discord App Directory.

**Paid launch**
- Real Discord entitlement fetch + `ENTITLEMENT_CREATE/DELETE` gateway handling
  (abstraction is ready; the live API call is intentionally a stub).
- SKU + pricing configured and monetization approved in the Developer Portal.
- Background reconcile job to apply `reconcileLockState` on downgrade events.
- Purchase/upgrade UX (premium button / `PremiumRequired`).

**Adoption (porting features into the live bot)**
- The live `src/index.js` still emits unversioned `custom_id`s and has no
  limits/error-ids. Porting these is a separate, scheduled cutover — do it on a
  staging clone first, then promote.

## How to test staging without touching production

```bash
cd productization && npm test                 # safe, temp DBs
cp ../.env.staging.example ../.env.staging     # fill in a SEPARATE staging app token
npm run migrate                                # builds lostark.staging.db
# optional: seed from prod, read-only:
npm run backup -- --db ../lostark.db --out ../backups
npm run restore -- --from ../backups/lostark.db.<ts>.bak --to ../lostark.staging.db --yes
npm run staging:deploy && npm run staging      # separate token + DB + lock
```

Full runbook: `productization/README.md`. Stage-by-stage status:
`productization/docs/MATURITY.md`.
