# Launch maturity: private MVP → public beta → paid launch

This separates what *is* the current product, what the free public beta needs,
and what the paid product needs — and where each capability lives.

Legend: ✅ done in this track · 🟡 plumbing ready, flag off · ⛔ not started

---

## Stage 1 — Private MVP (CURRENT, in production)

The live `../src/index.js` bot, guild-scoped, single trusted guild.

- ✅ Toon roster, ilevel gating, activity checkboxes, raid panels, themes.
- ✅ Local SQLite (`../lostark.db`), single-instance lock.
- Characteristics: no entitlements, no toon limits, unversioned `custom_id`s,
  generic error text, no backup/restore tooling, manual schema changes.

**This stage is frozen and protected.** The track below never modifies it.

---

## Stage 2 — Free public beta (what makes "anyone can add it" safe)

Goal: the bot survives being in many guilds and being redeployed under load.

| Capability | State | Where |
|---|---|---|
| Public (global) command deployment, separate from guild | ✅ | `config.js` (`profile: public`), `staging-bot.js --deploy` |
| Versioned `custom_id` + stale-view self-heal (no "Something failed" on old buttons after a redeploy) | ✅ | `lib/customid.js`, wired in `staging-bot.js` |
| Error IDs + structured logs for failed interactions | ✅ | `lib/errors.js`, `lib/logger.js`, `interaction_errors` table |
| Backup / restore tooling | ✅ | `ops/backup.js`, `ops/restore.js` |
| Safer migrations (versioned, transactional, auto-backup, dry-run) | ✅ | `ops/migrate.js`, `migrations/` |
| Support diagnostics + per-user data export | ✅ | `ops/diagnostics.js` |
| Isolated staging deploy (own token/DB/lock/service) | ✅ | `staging-bot.js`, `systemd/…staging.service` |

**Remaining for a real public beta** (not yet built — see blockers):
- ⛔ Per-guild data model. Today rosters key on `discord_id` only; multi-guild
  users would share one roster across guilds. Decide global-per-user (current)
  vs per-guild before wide release.
- ⛔ Rate limiting / abuse protection for public traffic.
- ⛔ Privacy policy + terms URLs (required for Discord App Directory).
- ⛔ Sharding (only needed past ~2,500 guilds).

---

## Stage 3 — Paid launch (Discord Premium Apps)

Goal: monetize via Discord-managed subscriptions with zero rewrites.

| Capability | State | Where / how to enable |
|---|---|---|
| Entitlement/subscription abstraction | 🟡 | `lib/entitlements.js`; flip `FLAG_PREMIUM_ENABLED=true` + set `DISCORD_PREMIUM_SKU_ID` + wire `fetchEntitlements` |
| Plan-based toon limits | 🟡 | `lib/toonlimits.js`; flip `FLAG_TOON_LIMIT_ENFORCED=true` |
| Lock (not delete) extra toons on downgrade | ✅ | `toons.locked` column (migration `0002`), `reconcileLockState`, staging UI shows 🔒 |
| Plan cache to avoid per-interaction API calls | ✅ | `users.plan` / `plan_checked_at` (migration `0002`) |

**Remaining for paid launch** (see blockers):
- ⛔ Real Discord entitlement fetch + the `ENTITLEMENT_CREATE/DELETE` gateway
  events (the abstraction is ready; the live API call is a stub).
- ⛔ SKU/pricing configured in the Developer Portal + monetization approval.
- ⛔ Background job to run `reconcileLockState` on downgrade events.
- ⛔ Upgrade/purchase UX (premium button / `PremiumRequired` responses).

---

## How to enable a stage flag (always start in staging)

```bash
# in .env.staging
FLAG_TOON_LIMIT_ENFORCED=true     # turn on limits/locking
FLAG_PREMIUM_ENABLED=true         # turn on entitlement gating (needs SKU + fetcher)
```

Never set these in the production `.env`; the live bot does not read them anyway,
but the discipline keeps production behavior literally unchanged.
