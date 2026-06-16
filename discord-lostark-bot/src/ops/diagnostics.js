// productization/ops/diagnostics.js
//
// Read-only support/debug tooling:
//   - healthSnapshot(): size, row counts, schema version, integrity check.
//   - exportUserData(): everything stored for one user (support + "export my
//     data" / GDPR-style requests).
// Both open the DB READ-ONLY, so they are safe against production.
//
// CLI: node productization/ops/diagnostics.js health [--db <path>]
//      node productization/ops/diagnostics.js export --user <id> [--db <path>]

import fs from 'node:fs';
import path from 'node:path';
import Database from 'better-sqlite3';
import { parseArgs, STAGING_DB } from './_shared.js';

function openReadonly(dbPath) {
  return new Database(dbPath, { readonly: true, fileMustExist: true });
}

function tableExists(db, name) {
  return !!db.prepare(`SELECT 1 FROM sqlite_master WHERE type='table' AND name=?`).get(name);
}

function safeCount(db, table) {
  if (!tableExists(db, table)) return null;
  return db.prepare(`SELECT COUNT(*) AS c FROM ${table}`).get().c;
}

export function healthSnapshot(dbPath) {
  const db = openReadonly(dbPath);
  try {
    const counts = {};
    for (const t of [
      'users', 'toons', 'activities', 'toon_activity_checks',
      'tracked_raids_messages', 'interaction_errors',
    ]) {
      counts[t] = safeCount(db, t);
    }
    let schemaVersion = null;
    if (tableExists(db, 'schema_migrations')) {
      schemaVersion = db.prepare('SELECT MAX(version) AS v FROM schema_migrations').get().v;
    }
    const integrity = db.pragma('integrity_check', { simple: true });
    const sizeBytes = fs.existsSync(dbPath) ? fs.statSync(dbPath).size : 0;
    const walPath = dbPath + '-wal';
    const walBytes = fs.existsSync(walPath) ? fs.statSync(walPath).size : 0;
    return { dbPath, sizeBytes, walBytes, schemaVersion, integrity, counts };
  } finally {
    db.close();
  }
}

/** Everything stored for one Discord user. Returns a plain serializable object. */
export function exportUserData(dbPath, userId) {
  const uid = String(userId);
  const db = openReadonly(dbPath);
  try {
    const user = db.prepare('SELECT * FROM users WHERE discord_id = ?').get(uid) ?? null;
    const toons = tableExists(db, 'toons')
      ? db.prepare('SELECT * FROM toons WHERE discord_id = ? ORDER BY ilevel DESC, name ASC').all(uid)
      : [];
    const toonIds = toons.map((t) => t.id);
    const inClause = toonIds.length ? toonIds.map(() => '?').join(',') : 'NULL';
    const checks = tableExists(db, 'toon_activity_checks') && toonIds.length
      ? db.prepare(`SELECT * FROM toon_activity_checks WHERE toon_id IN (${inClause})`).all(...toonIds)
      : [];
    const tracked = tableExists(db, 'tracked_raids_messages')
      ? db.prepare('SELECT * FROM tracked_raids_messages WHERE discord_id = ?').get(uid) ?? null
      : null;
    return { exportedAt: new Date().toISOString(), userId: uid, user, toons, checks, trackedMessage: tracked };
  } finally {
    db.close();
  }
}

function main() {
  const args = parseArgs(process.argv.slice(2));
  const cmd = args._[0];
  const dbPath = path.resolve(args.db ? String(args.db) : STAGING_DB);

  if (cmd === 'health') {
    console.log(JSON.stringify(healthSnapshot(dbPath), null, 2));
  } else if (cmd === 'export') {
    if (!args.user) throw new Error('export requires --user <discord id>');
    console.log(JSON.stringify(exportUserData(dbPath, String(args.user)), null, 2));
  } else {
    console.log('usage: diagnostics.js <health|export --user <id>> [--db <path>]');
    process.exit(1);
  }
}

if (import.meta.url === `file://${process.argv[1]}`) {
  try {
    main();
  } catch (err) {
    console.error('[diagnostics] failed:', err.message);
    process.exit(1);
  }
}
