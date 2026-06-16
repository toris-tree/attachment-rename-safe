// productization/ops/migrate.js
//
// Versioned, transactional migration runner. Safer than ad-hoc ALTERs because:
//   - each migration runs exactly once, tracked in schema_migrations;
//   - each runs inside a transaction (all-or-nothing);
//   - the target is auto-backed-up before any pending migration is applied;
//   - --dry-run shows what would run; production needs --allow-production.
//
// CLI: node productization/ops/migrate.js [--db <path>] [--dir <migrations>]
//                                         [--dry-run] [--no-backup] [--allow-production]

import path from 'node:path';
import fs from 'node:fs';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';
import Database from 'better-sqlite3';
import { parseArgs, resolveTargetDb, assertSqliteOrAbsent } from './_shared.js';
import { backupDatabase } from './backup.js';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DEFAULT_DIR = path.resolve(HERE, '../migrations');

function sha256(s) {
  return crypto.createHash('sha256').update(s).digest('hex').slice(0, 16);
}

export function listMigrationFiles(dir) {
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir)
    .filter((f) => /^\d{4}_.+\.sql$/.test(f))
    .sort()
    .map((f) => {
      const sql = fs.readFileSync(path.join(dir, f), 'utf8');
      return { version: f.slice(0, 4), name: f, sql, checksum: sha256(sql) };
    });
}

function ensureMigrationsTable(db) {
  db.exec(`CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
  );`);
}

/**
 * @returns {{applied:string[], skipped:string[], pending:string[], drift:string[]}}
 */
export function runMigrations({ db: dbPath, migrationsDir = DEFAULT_DIR, dryRun = false, logger = console }) {
  assertSqliteOrAbsent(dbPath);
  const db = new Database(dbPath);
  db.pragma('journal_mode = WAL');
  try {
    ensureMigrationsTable(db);
    const appliedRows = db.prepare('SELECT version, checksum FROM schema_migrations').all();
    const appliedMap = new Map(appliedRows.map((r) => [r.version, r.checksum]));
    const files = listMigrationFiles(migrationsDir);

    const result = { applied: [], skipped: [], pending: [], drift: [] };
    for (const m of files) {
      if (appliedMap.has(m.version)) {
        if (appliedMap.get(m.version) !== m.checksum) {
          result.drift.push(m.name);
          logger.warn?.(`[migrate] DRIFT: ${m.name} content changed after being applied`);
        } else {
          result.skipped.push(m.name);
        }
        continue;
      }
      result.pending.push(m.name);
    }

    if (dryRun || result.pending.length === 0) return result;

    const apply = db.transaction((m) => {
      db.exec(m.sql);
      db.prepare('INSERT INTO schema_migrations(version, name, checksum) VALUES (?, ?, ?)').run(
        m.version, m.name, m.checksum,
      );
    });
    for (const m of files) {
      if (result.pending.includes(m.name)) {
        apply(m);
        result.applied.push(m.name);
        logger.info?.(`[migrate] applied ${m.name}`);
      }
    }
    return result;
  } finally {
    db.close();
  }
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const dbPath = resolveTargetDb(args, { write: !args['dry-run'] });
  const dir = args.dir ? path.resolve(String(args.dir)) : DEFAULT_DIR;

  const pendingPreview = runMigrations({ db: dbPath, migrationsDir: dir, dryRun: true });
  if (args['dry-run']) {
    console.log(`[migrate] target: ${dbPath}`);
    console.log(`[migrate] pending: ${pendingPreview.pending.join(', ') || '(none)'}`);
    if (pendingPreview.drift.length) console.log(`[migrate] drift: ${pendingPreview.drift.join(', ')}`);
    return;
  }

  if (pendingPreview.pending.length && !args['no-backup'] && fs.existsSync(dbPath)) {
    const { file } = await backupDatabase({ db: dbPath, outDir: 'backups' });
    console.log(`[migrate] pre-migration backup: ${file}`);
  }
  const res = runMigrations({ db: dbPath, migrationsDir: dir });
  console.log(`[migrate] applied: ${res.applied.join(', ') || '(none)'} | skipped: ${res.skipped.length}`);
  if (res.drift.length) console.log(`[migrate] WARNING drift: ${res.drift.join(', ')}`);
}

if (import.meta.url === `file://${process.argv[1]}`) {
  main().catch((err) => {
    console.error('[migrate] failed:', err.message);
    process.exit(1);
  });
}
