import { test } from 'node:test';
import assert from 'node:assert/strict';

import { encode, decode, isStale, CUSTOM_ID_VERSION, MAX_CUSTOM_ID_LENGTH } from '../src/lib/customid.js';
import {
  PLANS, FreeTierProvider, DiscordPremiumProvider, resolveProvider, effectiveMaxToons,
} from '../src/lib/entitlements.js';
import {
  partitionRoster, canAddToon, addToonDecision, reconcileLockState, orderForRetention,
} from '../src/lib/toonlimits.js';
import { createLogger } from '../src/lib/logger.js';
import { newErrorId, userFacingMessage, describeInteraction, logInteractionError } from '../src/lib/errors.js';

// ---------- customid ----------
test('customid encode/decode round-trips with version', () => {
  const id = encode('toonnav', '123', ['next', '456']);
  const d = decode(id);
  assert.equal(d.valid, true);
  assert.equal(d.kind, 'toonnav');
  assert.equal(d.owner, '123');
  assert.deepEqual(d.args, ['next', '456']);
  assert.equal(d.version, CUSTOM_ID_VERSION);
  assert.equal(d.stale, false);
  assert.equal(d.legacy, false);
});

test('customid decodes the live legacy format as stale', () => {
  const d = decode('toonnav:123:next:456'); // live bot's unversioned format
  assert.equal(d.valid, true);
  assert.equal(d.legacy, true);
  assert.equal(d.stale, true);
  assert.equal(d.kind, 'toonnav');
  assert.equal(d.owner, '123');
  assert.deepEqual(d.args, ['next', '456']);
  assert.equal(isStale('toonnav:123:next:456'), true);
});

test('customid older version is stale, current is not', () => {
  assert.equal(decode(encode('k', 'o', [], { version: 0 })).stale, true);
  assert.equal(decode(encode('k', 'o', [])).stale, false);
});

test('customid rejects colons in segments and over-long ids', () => {
  assert.throws(() => encode('a:b', 'o'), /may not contain/);
  assert.throws(() => encode('k', 'o', ['x'.repeat(MAX_CUSTOM_ID_LENGTH)]), /exceeds/);
});

test('customid handles garbage input', () => {
  assert.equal(decode('').valid, false);
  assert.equal(decode(null).valid, false);
  assert.equal(decode('lonely').valid, false);
});

// ---------- entitlements ----------
test('free provider always returns FREE', async () => {
  const p = new FreeTierProvider();
  assert.equal((await p.getPlan('any')).id, 'free');
});

test('premium provider matches active sku, ignores expired/other', async () => {
  const now = () => Date.parse('2026-01-01T00:00:00Z');
  const make = (ents) => new DiscordPremiumProvider({ skuId: 'SKU1', fetchEntitlements: async () => ents, now });
  assert.equal((await make([{ sku_id: 'SKU1' }]).getPlan('u')).id, 'premium');
  assert.equal((await make([{ sku_id: 'OTHER' }]).getPlan('u')).id, 'free');
  assert.equal((await make([{ sku_id: 'SKU1', ends_at: '2025-01-01T00:00:00Z' }]).getPlan('u')).id, 'free');
  assert.equal((await make([{ sku_id: 'SKU1', starts_at: '2027-01-01T00:00:00Z' }]).getPlan('u')).id, 'free');
});

test('premium provider fails open to FREE on fetch error', async () => {
  const p = new DiscordPremiumProvider({ skuId: 'S', fetchEntitlements: async () => { throw new Error('api down'); } });
  assert.equal((await p.getPlan('u')).id, 'free');
});

test('resolveProvider returns free unless fully configured', async () => {
  const free = resolveProvider({ flags: { PREMIUM_ENABLED: false }, premiumSkuId: 'S' }, { fetchEntitlements: async () => [] });
  assert.ok(free instanceof FreeTierProvider);
  const prem = resolveProvider({ flags: { PREMIUM_ENABLED: true }, premiumSkuId: 'S' }, { fetchEntitlements: async () => [] });
  assert.ok(prem instanceof DiscordPremiumProvider);
});

test('effectiveMaxToons respects the enforcement flag', () => {
  assert.equal(effectiveMaxToons(PLANS.FREE, { flags: { TOON_LIMIT_ENFORCED: false } }), Infinity);
  assert.equal(effectiveMaxToons(PLANS.FREE, { flags: { TOON_LIMIT_ENFORCED: true } }), PLANS.FREE.maxToons);
  assert.equal(effectiveMaxToons(PLANS.PREMIUM, { flags: { TOON_LIMIT_ENFORCED: true } }), PLANS.PREMIUM.maxToons);
});

// ---------- toonlimits ----------
const roster = [
  { id: 1, name: 'Bravo', ilevel: 1700 },
  { id: 2, name: 'Alpha', ilevel: 1700 },
  { id: 3, name: 'Cap', ilevel: 1600 },
  { id: 4, name: 'Delta', ilevel: 1500 },
];

test('partitionRoster keeps highest ilevel active, locks overflow, never drops', () => {
  const { active, locked } = partitionRoster(roster, 2);
  assert.deepEqual(active.map((t) => t.id), [2, 1]); // 1700s, Alpha before Bravo
  assert.deepEqual(locked.map((t) => t.id).sort(), [3, 4]);
  assert.equal(active.length + locked.length, roster.length); // nothing deleted
});

test('partitionRoster unlimited => all active', () => {
  const { active, locked } = partitionRoster(roster, Infinity);
  assert.equal(active.length, 4);
  assert.equal(locked.length, 0);
});

test('partitionRoster honors pinned ids first', () => {
  const { active } = partitionRoster(roster, 2, { pinnedIds: [4] });
  assert.ok(active.map((t) => t.id).includes(4));
  assert.equal(active.length, 2);
});

test('canAddToon + addToonDecision', () => {
  assert.equal(canAddToon(5, Infinity), true);
  assert.equal(canAddToon(6, 6), false);
  const blocked = addToonDecision(6, 6, 'Free');
  assert.equal(blocked.allowed, false);
  assert.match(blocked.reason, /limit of 6/);
  assert.equal(addToonDecision(3, 6).allowed, true);
});

test('reconcileLockState reports only changed toons', () => {
  const withFlags = roster.map((t) => ({ ...t, locked: false }));
  const changes = reconcileLockState(withFlags, 2);
  const changed = changes.filter((c) => c.changed);
  assert.deepEqual(changed.map((c) => c.id).sort(), [3, 4]);
  assert.ok(changed.every((c) => c.locked === true));
  // re-running with the new state yields no changes
  const stable = reconcileLockState(withFlags.map((t) => ({ ...t, locked: [3, 4].includes(t.id) })), 2);
  assert.equal(stable.filter((c) => c.changed).length, 0);
});

test('orderForRetention is stable on ilevel then name', () => {
  assert.deepEqual(orderForRetention(roster).map((t) => t.id), [2, 1, 3, 4]);
});

// ---------- logger ----------
test('logger emits JSON, filters by level, supports child', () => {
  const lines = [];
  const log = createLogger({ level: 'info', sink: (l) => lines.push(l), now: () => 'T', base: { svc: 'x' } });
  log.debug('skip me');
  log.info('hello', { a: 1 });
  const child = log.child({ req: 'r1' });
  child.warn('warn');
  assert.equal(lines.length, 2);
  const first = JSON.parse(lines[0]);
  assert.deepEqual(first, { ts: 'T', level: 'info', msg: 'hello', svc: 'x', a: 1 });
  assert.equal(JSON.parse(lines[1]).req, 'r1');
});

// ---------- errors ----------
test('newErrorId is unique-ish and formatted', () => {
  const a = newErrorId();
  const b = newErrorId();
  assert.match(a, /^ERR-[0-9A-Z]+-[0-9A-Z]+$/);
  assert.notEqual(a, b);
  assert.match(userFacingMessage(a), /ref/);
});

test('describeInteraction extracts only safe fields', () => {
  const d = describeInteraction({ id: 'i', commandName: 'toons', user: { id: 'u' }, guildId: 'g', channelId: 'c', secret: 'no' });
  assert.deepEqual(d, { interactionId: 'i', command: 'toons', userId: 'u', guildId: 'g', channelId: 'c' });
});

test('logInteractionError logs against an error id and returns it', () => {
  const lines = [];
  const log = createLogger({ sink: (l) => lines.push(l), now: () => 'T' });
  const id = logInteractionError(log, { err: new Error('boom'), interaction: { commandName: 'x', user: { id: 'u' } } });
  const rec = JSON.parse(lines[0]);
  assert.equal(rec.msg, 'interaction_failed');
  assert.equal(rec.errorId, id);
  assert.equal(rec.command, 'x');
  assert.equal(rec.err, 'boom');
});
