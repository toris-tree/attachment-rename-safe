import { test, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { runMigrations, listMigrationFiles } from '../src/ops/migrate.js';
import { backupDatabase, pruneBackups } from '../src/ops/backup.js';
import { restoreDatabase, lockFileForDb } from '../src/ops/restore.js';
import { resolveTargetDb, isProductionDb } from '../src/ops/_shared.js';
import { healthSnapshot, exportUserData } from '../src/ops/diagnostics.js';
import { openStagingDb } from '../src/staging-db.js';
import Database from 'better-sqlite3';

let tmp;
beforeEach(() => { tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'la-ops-')); });
afterEach(() => { fs.rmSync(tmp, { recursive: true, force: true }); });

const MIGR = path.resolve(import.meta.dirname, '../src/migrations');

test('migrations apply both, are idempotent, and add productization columns', () => {
  const db = path.join(tmp, 'lostark.staging.db');
  const r1 = runMigrations({ db, migrationsDir: MIGR, logger: { info() {}, warn() {} } });
  assert.deepEqual(r1.applied, ['0001_baseline.sql', '0002_productization.sql']);

  const conn = new Database(db, { readonly: true });
  const toonCols = conn.prepare('PRAGMA table_info(toons)').all().map((c) => c.name);
  const userCols = conn.prepare('PRAGMA table_info(users)').all().map((c) => c.name);
  conn.close();
  assert.ok(toonCols.includes('locked'));
  assert.ok(userCols.includes('plan'));

  const r2 = runMigrations({ db, migrationsDir: MIGR, logger: { info() {}, warn() {} } });
  assert.deepEqual(r2.applied, []);
  assert.equal(r2.skipped.length, 2);
});

test('dry-run reports pending without applying', () => {
  const db = path.join(tmp, 'lostark.staging.db');
  const r = runMigrations({ db, migrationsDir: MIGR, dryRun: true });
  assert.equal(r.pending.length, 2);
  assert.equal(r.applied.length, 0);
  // schema_migrations exists but no user tables yet (nothing applied)
  const conn = new Database(db, { readonly: true });
  const hasToons = conn.prepare(`SELECT 1 FROM sqlite_master WHERE name='toons'`).get();
  conn.close();
  assert.equal(hasToons, undefined);
});

test('migration drift is detected', () => {
  const db = path.join(tmp, 'lostark.staging.db');
  runMigrations({ db, migrationsDir: MIGR, logger: { info() {}, warn() {} } });
  // Tamper with the recorded checksum to simulate an edited applied migration.
  const conn = new Database(db);
  conn.prepare('UPDATE schema_migrations SET checksum = ? WHERE version = ?').run('deadbeef', '0001');
  conn.close();
  const warns = [];
  const r = runMigrations({ db, migrationsDir: MIGR, logger: { info() {}, warn: (m) => warns.push(m) } });
  assert.ok(r.drift.includes('0001_baseline.sql'));
  assert.ok(warns.some((w) => /DRIFT/.test(w)));
});

test('backup + restore round-trip preserves data', async () => {
  const db = path.join(tmp, 'lostark.staging.db');
  runMigrations({ db, migrationsDir: MIGR, logger: { info() {}, warn() {} } });
  const conn = new Database(db);
  conn.prepare('INSERT INTO users(discord_id) VALUES (?)').run('u1');
  conn.prepare('INSERT INTO toons(discord_id, name, ilevel) VALUES (?,?,?)').run('u1', 'Hero', 1700);
  conn.close();

  const { file, bytes } = await backupDatabase({ db, outDir: path.join(tmp, 'backups') });
  assert.ok(bytes > 0 && fs.existsSync(file));

  // wipe + restore
  fs.rmSync(db);
  const { restored, safetyBackup } = await restoreDatabase({ from: file, to: db, safetyDir: path.join(tmp, 'backups') });
  assert.equal(restored, db);
  assert.equal(safetyBackup, null); // target was absent, so no safety snapshot
  const check = new Database(db, { readonly: true });
  const n = check.prepare('SELECT COUNT(*) c FROM toons').get().c;
  check.close();
  assert.equal(n, 1);
});

test('restore takes a safety snapshot when target exists', async () => {
  const db = path.join(tmp, 'lostark.staging.db');
  runMigrations({ db, migrationsDir: MIGR, logger: { info() {}, warn() {} } });
  const { file } = await backupDatabase({ db, outDir: path.join(tmp, 'backups') });
  const { safetyBackup } = await restoreDatabase({ from: file, to: db, safetyDir: path.join(tmp, 'backups') });
  assert.ok(safetyBackup && fs.existsSync(safetyBackup));
});

test('pruneBackups keeps newest N', async () => {
  const out = path.join(tmp, 'backups');
  fs.mkdirSync(out);
  for (let i = 0; i < 5; i += 1) fs.writeFileSync(path.join(out, `lostark.staging.db.2026-0${i + 1}.bak`), 'x');
  const removed = pruneBackups({ outDir: out, baseName: 'lostark.staging.db', keep: 2 });
  assert.equal(removed.length, 3);
  assert.equal(fs.readdirSync(out).length, 2);
});

test('resolveTargetDb refuses prod writes without override', () => {
  assert.throws(() => resolveTargetDb({ db: 'lostark.db' }, { write: true }), /production database/);
  assert.doesNotThrow(() => resolveTargetDb({ db: 'lostark.db', 'allow-production': true }, { write: true }));
  assert.doesNotThrow(() => resolveTargetDb({ db: 'lostark.db' }, { write: false })); // read ok
  assert.equal(isProductionDb('x/lostark.db'), true);
});

test('lockFileForDb maps prod vs staging correctly', () => {
  assert.match(lockFileForDb('lostark.db'), /\.bot-instance\.lock$/);
  assert.match(lockFileForDb('lostark.staging.db'), /\.bot-instance\.staging\.lock$/);
});

test('diagnostics health + export read-only', async () => {
  const db = path.join(tmp, 'lostark.staging.db');
  const sdb = openStagingDb(db, { logger: { info() {}, warn() {} } });
  sdb.ensureUser('u1');
  sdb.addToon('u1', 'Hero', 1700);
  sdb.addToon('u1', 'Side', 1500);
  sdb.close();

  const health = healthSnapshot(db);
  assert.equal(health.integrity, 'ok');
  assert.equal(health.counts.toons, 2);
  assert.equal(health.schemaVersion, '0002');

  const ex = exportUserData(db, 'u1');
  assert.equal(ex.toons.length, 2);
  assert.equal(ex.user.discord_id, 'u1');
});

test('staging-db enforces lock semantics, never deletes', () => {
  const db = path.join(tmp, 'lostark.staging.db');
  const sdb = openStagingDb(db, { logger: { info() {}, warn() {} } });
  sdb.ensureUser('u1');
  sdb.addToon('u1', 'A', 1700);
  sdb.addToon('u1', 'B', 1600);
  assert.equal(sdb.countActiveToons('u1'), 2);
  const toons = sdb.getToons('u1');
  sdb.setToonLocked(toons[1].id, true); // lock the lower one
  assert.equal(sdb.countActiveToons('u1'), 1); // locked excluded from active
  assert.equal(sdb.getToons('u1').length, 2); // but still present (not deleted)
  sdb.setPlan('u1', 'premium');
  assert.equal(sdb.getUser('u1').plan, 'premium');
  sdb.close();
});
