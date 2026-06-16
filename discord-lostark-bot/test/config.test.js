import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadConfig, FLAG_DEFAULTS, pointsAtProduction, assertSafeTarget, PRODUCTION } from '../src/config.js';

test('defaults reproduce guild/production-safe behavior', () => {
  const c = loadConfig({});
  assert.equal(c.profile, 'guild');
  assert.equal(c.commandScope, 'guild');
  assert.equal(c.dbPath, PRODUCTION.dbFile);
  assert.equal(c.flags.PREMIUM_ENABLED, false);
  assert.equal(c.flags.TOON_LIMIT_ENFORCED, false);
  for (const k of Object.keys(FLAG_DEFAULTS)) assert.equal(c.flags[k], FLAG_DEFAULTS[k]);
});

test('public profile derives global scope + non-prod db default', () => {
  const c = loadConfig({ BOT_PROFILE: 'public' });
  assert.equal(c.commandScope, 'global');
  assert.notEqual(c.dbPath, PRODUCTION.dbFile);
  assert.equal(pointsAtProduction(c), false);
});

test('invalid profile throws', () => {
  assert.throws(() => loadConfig({ BOT_PROFILE: 'prod' }), /Invalid BOT_PROFILE/);
});

test('flag parsing accepts truthy/falsey spellings', () => {
  const c = loadConfig({ FLAG_PREMIUM_ENABLED: 'YES', FLAG_STALE_VIEW_HEALING: 'off' });
  assert.equal(c.flags.PREMIUM_ENABLED, true);
  assert.equal(c.flags.STALE_VIEW_HEALING, false);
});

test('admin ids parsed into a set', () => {
  const c = loadConfig({ ADMIN_USER_IDS: '1, 2 ,3,' });
  assert.deepEqual([...c.adminIds].sort(), ['1', '2', '3']);
});

test('pointsAtProduction matches bare and pathed prod file', () => {
  assert.equal(pointsAtProduction({ dbPath: 'lostark.db' }), true);
  assert.equal(pointsAtProduction({ dbPath: '/a/b/lostark.db' }), true);
  assert.equal(pointsAtProduction({ dbPath: 'lostark.staging.db' }), false);
});

test('assertSafeTarget blocks prod db and prod guild without override', () => {
  assert.throws(() => assertSafeTarget({ dbPath: 'lostark.db', profile: 'public' }), /production database/);
  assert.throws(
    () => assertSafeTarget({ dbPath: 'x.db', profile: 'guild', guildId: PRODUCTION.guildId }),
    /production guild/,
  );
  assert.doesNotThrow(() => assertSafeTarget({ dbPath: 'lostark.db', profile: 'public' }, { allowProduction: true }));
  assert.doesNotThrow(() => assertSafeTarget({ dbPath: 'lostark.staging.db', profile: 'public', guildId: '999' }));
});
