// productization/ops/backup.js
//
// Consistent SQLite backups using the online-backup API (safe to run while the
// live bot holds the DB open in WAL mode — readers never block writers).
//
// CLI:  node productization/ops/backup.js [--db <path>] [--out <dir>] [--keep N]
// Backup is READ-ONLY, so it is allowed against the production DB by design;
// it prints a notice when it touches it.

import path from 'node:path';
import fs from 'node:fs';
import Database from 'better-sqlite3';
import { parseArgs, isProductionDb, assertSqliteOrAbsent, timestamp, STAGING_DB } from './_shared.js';

/**
 * Create one consistent backup file.
 * @returns {Promise<{file:string, bytes:number}>}
 */
export async function backupDatabase({ db: src, outDir = 'backups', now = () => new Date() } = {}) {
  if (!src) throw new Error('backupDatabase requires { db }');
  assertSqliteOrAbsent(src);
  if (!fs.existsSync(src)) throw new Error(`Source DB not found: ${src}`);
  fs.mkdirSync(outDir, { recursive: true });

  const base = path.basename(src);
  const file = path.join(outDir, `${base}.${timestamp(now())}.bak`);

  const source = new Database(src, { readonly: true, fileMustExist: true });
  try {
    await source.backup(file); // online backup, atomic snapshot
  } finally {
    source.close();
  }
  const bytes = fs.statSync(file).size;
  return { file, bytes };
}

/** Keep only the newest `keep` backups for a given source basename. */
export function pruneBackups({ outDir, baseName, keep }) {
  if (!Number.isFinite(keep) || keep < 0) return [];
  if (!fs.existsSync(outDir)) return [];
  const matches = fs
    .readdirSync(outDir)
    .filter((f) => f.startsWith(`${baseName}.`) && f.endsWith('.bak'))
    .map((f) => ({ f, full: path.join(outDir, f), m: fs.statSync(path.join(outDir, f)).mtimeMs }))
    .sort((a, b) => b.m - a.m);
  const removed = [];
  for (const item of matches.slice(keep)) {
    fs.unlinkSync(item.full);
    removed.push(item.full);
  }
  return removed;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const src = path.resolve(args.db ? String(args.db) : STAGING_DB);
  const outDir = path.resolve(args.out ? String(args.out) : 'backups');
  const keep = args.keep !== undefined ? Number(args.keep) : 14;

  if (isProductionDb(src)) {
    console.log(`[backup] NOTICE: backing up the PRODUCTION database (read-only): ${src}`);
  }
  const { file, bytes } = await backupDatabase({ db: src, outDir });
  console.log(`[backup] wrote ${file} (${bytes} bytes)`);
  const removed = pruneBackups({ outDir, baseName: path.basename(src), keep });
  if (removed.length) console.log(`[backup] pruned ${removed.length} old backup(s), kept ${keep}`);
}

// Run only when invoked directly, not when imported by tests.
if (import.meta.url === `file://${process.argv[1]}`) {
  main().catch((err) => {
    console.error('[backup] failed:', err.message);
    process.exit(1);
  });
}
