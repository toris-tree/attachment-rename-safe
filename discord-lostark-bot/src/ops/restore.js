// productization/ops/restore.js
//
// Restore a backup file into a target DB, with guard rails:
//   1. Defaults the target to the STAGING db; production needs --allow-production.
//   2. Refuses to clobber a DB whose bot process is currently running.
//   3. Always takes a pre-restore safety snapshot of the existing target first.
//
// CLI:  node productization/ops/restore.js --from <backup.bak> [--to <path>]
//                                          [--allow-production] [--yes]

import path from 'node:path';
import fs from 'node:fs';
import { parseArgs, resolveTargetDb, assertSqliteOrAbsent, timestamp, STAGING_DB } from './_shared.js';
import { backupDatabase } from './backup.js';
import { PRODUCTION } from '../config.js';

function pidIsRunning(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

/** Lock file the bot for this DB would hold (mirrors src/index.js convention). */
export function lockFileForDb(dbPath) {
  const dir = path.dirname(path.resolve(dbPath));
  const isProd = path.basename(dbPath) === PRODUCTION.dbFile;
  return path.join(dir, isProd ? PRODUCTION.lockFile : '.bot-instance.staging.lock');
}

export function assertTargetNotRunning(dbPath) {
  const lock = lockFileForDb(dbPath);
  if (!fs.existsSync(lock)) return;
  let pid = NaN;
  try {
    pid = Number.parseInt(fs.readFileSync(lock, 'utf8').trim(), 10);
  } catch {
    return;
  }
  if (pidIsRunning(pid)) {
    throw new Error(
      `A bot process (pid ${pid}) appears to hold ${path.basename(dbPath)} ` +
        `(lock: ${lock}). Stop it before restoring.`,
    );
  }
}

/**
 * @returns {Promise<{restored:string, safetyBackup:string|null}>}
 */
export async function restoreDatabase({ from, to, safetyDir = 'backups', now = () => new Date() }) {
  if (!from) throw new Error('restoreDatabase requires { from }');
  if (!to) throw new Error('restoreDatabase requires { to }');
  if (!fs.existsSync(from)) throw new Error(`Backup not found: ${from}`);
  assertSqliteOrAbsent(from);
  assertTargetNotRunning(to);

  // 1. Safety snapshot of whatever is currently at the target.
  let safetyBackup = null;
  if (fs.existsSync(to)) {
    fs.mkdirSync(safetyDir, { recursive: true });
    const dest = path.join(safetyDir, `${path.basename(to)}.pre-restore.${timestamp(now())}.bak`);
    const src = new (await import('better-sqlite3')).default(to, { readonly: true });
    try {
      await src.backup(dest);
    } finally {
      src.close();
    }
    safetyBackup = dest;
  }

  // 2. Replace target + drop stale WAL/SHM sidecars so nothing is mixed in.
  for (const sidecar of ['', '-wal', '-shm']) {
    const p = to + sidecar;
    if (fs.existsSync(p)) fs.rmSync(p);
  }
  fs.copyFileSync(from, to);

  return { restored: to, safetyBackup };
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!args.from) throw new Error('--from <backup file> is required');
  const to = resolveTargetDb({ db: args.to, 'allow-production': args['allow-production'] }, { write: true });

  if (!args.yes) {
    console.log(`[restore] Will overwrite ${to} from ${args.from}`);
    console.log('[restore] Re-run with --yes to proceed (a safety snapshot is taken first).');
    return;
  }
  const { restored, safetyBackup } = await restoreDatabase({ from: path.resolve(String(args.from)), to });
  if (safetyBackup) console.log(`[restore] pre-restore snapshot: ${safetyBackup}`);
  console.log(`[restore] restored ${restored}`);
}

if (import.meta.url === `file://${process.argv[1]}`) {
  main().catch((err) => {
    console.error('[restore] failed:', err.message);
    process.exit(1);
  });
}
