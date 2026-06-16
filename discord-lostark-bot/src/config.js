// src/config.js
//
// Deployment-profile + feature-flag resolver for the Lost Ark bot.
//
// SAFETY CONTRACT
// ---------------
// This is the canonical config for the live bot (src/index.js imports it) AND
// the staging/public track. Every default is chosen so the live guild bot
// behaves EXACTLY as before: profile defaults to "guild", commands stay
// guild-scoped, and every paid/experimental capability is OFF. Flipping a flag
// is the only way to change behavior; nothing here enables premium, global
// deploy, or limit enforcement on its own.
//
// Two deployment profiles:
//   - "guild"  : guild-scoped slash commands (mirrors the current live bot).
//   - "public" : globally-published slash commands for a public/marketplace app.
//
// Everything is resolved from a plain env object so it is trivially testable
// without a real process environment.

/** All feature flags default to the SAFE value. */
export const FLAG_DEFAULTS = Object.freeze({
  // Entitlement / subscription gating (Discord Premium Apps). OFF => everyone
  // is treated as free tier with free limits; no SKU lookups happen.
  PREMIUM_ENABLED: false,
  // Enforce per-plan toon limits. OFF => unlimited toons (current behavior).
  // When ON, over-limit toons are LOCKED (read-only), never deleted.
  TOON_LIMIT_ENFORCED: false,
  // Re-render a fresh view when a user clicks a stale/old-version component
  // instead of throwing. Purely additive safety; safe to leave on.
  STALE_VIEW_HEALING: true,
  // Expose support/diagnostics commands (/diag, /exportmydata). OFF in prod.
  DIAGNOSTICS_ENABLED: false,
  // Emit one JSON log line per interaction outcome. Safe; default on in track.
  STRUCTURED_LOGGING: true,
});

const TRUE_SET = new Set(['1', 'true', 'yes', 'on']);
const FALSE_SET = new Set(['0', 'false', 'no', 'off', '']);

function parseBool(raw, fallback) {
  if (raw == null) return fallback;
  const v = String(raw).trim().toLowerCase();
  if (TRUE_SET.has(v)) return true;
  if (FALSE_SET.has(v)) return false;
  return fallback;
}

function parseList(raw) {
  return new Set(
    String(raw || '')
      .split(',')
      .map((x) => x.trim())
      .filter(Boolean),
  );
}

/**
 * The well-known production token/db so the track can refuse to act on them
 * unless an operator explicitly opts in. The token is intentionally NOT stored
 * here (secrets stay in .env); we only know the production DB filename and the
 * live guild id, which are not secret.
 */
export const PRODUCTION = Object.freeze({
  dbFile: 'lostark.db',
  guildId: '1061408200840200292',
  lockFile: '.bot-instance.lock',
});

/**
 * Resolve the runtime configuration from an env-like object.
 * @param {Record<string,string|undefined>} [env=process.env]
 * @returns {Readonly<object>}
 */
export function loadConfig(env = process.env) {
  const profile = (env.BOT_PROFILE || 'guild').trim().toLowerCase();
  if (profile !== 'guild' && profile !== 'public') {
    throw new Error(`Invalid BOT_PROFILE: ${profile} (expected "guild" or "public")`);
  }

  const flags = {};
  for (const key of Object.keys(FLAG_DEFAULTS)) {
    flags[key] = parseBool(env[`FLAG_${key}`], FLAG_DEFAULTS[key]);
  }

  // DB path default is profile-derived and NEVER silently the prod file for a
  // non-guild profile. The staging bootstrap overrides this with BOT_DB_PATH.
  const dbPath =
    env.BOT_DB_PATH ||
    (profile === 'guild' ? PRODUCTION.dbFile : 'lostark.public.db');

  const config = {
    profile,
    // Slash-command publish scope is derived from the profile, not free-form,
    // so a public app can't accidentally be guild-pinned and vice versa.
    commandScope: profile === 'guild' ? 'guild' : 'global',
    token: env.DISCORD_TOKEN || '',
    clientId: env.DISCORD_CLIENT_ID || '',
    guildId: (env.DISCORD_GUILD_ID || '').trim(),
    adminIds: parseList(env.ADMIN_USER_IDS),
    dbPath,
    lockFile: env.BOT_LOCK_FILE || (profile === 'guild' ? PRODUCTION.lockFile : '.bot-instance.public.lock'),
    flags: Object.freeze(flags),
    // The SKU used to look up Discord entitlements when PREMIUM_ENABLED.
    premiumSkuId: (env.DISCORD_PREMIUM_SKU_ID || '').trim(),
  };

  return Object.freeze(config);
}

/** True if this config points at the protected production database. */
export function pointsAtProduction(config) {
  const file = String(config.dbPath || '');
  return file === PRODUCTION.dbFile || file.endsWith(`/${PRODUCTION.dbFile}`);
}

/**
 * Guard used by every mutating ops tool and by the staging bootstrap. Throws
 * unless the caller explicitly acknowledges acting on production.
 * @param {object} config
 * @param {{ allowProduction?: boolean }} [opts]
 */
export function assertSafeTarget(config, opts = {}) {
  if (pointsAtProduction(config) && !opts.allowProduction) {
    throw new Error(
      `Refusing to operate on the production database (${config.dbPath}). ` +
        `Pass an explicit non-production --db, or set allowProduction to override.`,
    );
  }
  if (config.profile === 'guild' && config.guildId === PRODUCTION.guildId && !opts.allowProduction) {
    throw new Error(
      `Refusing to target the live production guild (${PRODUCTION.guildId}) ` +
        `without an explicit override.`,
    );
  }
}
