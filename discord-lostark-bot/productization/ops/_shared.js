// productization/ops/_shared.js
//
// Shared helpers for the ops CLIs: arg parsing + production-safety guards.
// Every tool defaults its target to the STAGING database and refuses to WRITE
// to the production database without an explicit, loud override.

import path from 'node:path';
import fs from 'node:fs';
import { PRODUCTION } from '../config.js';

export const STAGING_DB = 'lostark.staging.db';

/** Tiny flag parser: --key value, --flag (boolean), repeatable not needed. */
export function parseArgs(argv) {
  const args = { _: [] };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (a.startsWith('--')) {
      const key = a.slice(2);
      const next = argv[i + 1];
      if (next === undefined || next.startsWith('--')) {
        args[key] = true;
      } else {
        args[key] = next;
        i += 1;
      }
    } else {
      args._.push(a);
    }
  }
  return args;
}

export function isProductionDb(dbPath) {
  const file = path.resolve(String(dbPath));
  return path.basename(file) === PRODUCTION.dbFile;
}

/**
 * Resolve the target DB path and enforce write-safety.
 * @param {object} args   parsed args (may contain --db, --allow-production)
 * @param {{write:boolean}} opts  whether the caller intends to WRITE
 * @returns {string} absolute db path
 */
export function resolveTargetDb(args, opts = { write: false }) {
  const dbPath = path.resolve(args.db ? String(args.db) : STAGING_DB);
  if (opts.write && isProductionDb(dbPath) && !args['allow-production']) {
    throw new Error(
      `Refusing to WRITE to the production database (${dbPath}).\n` +
        `This tool defaults to ${STAGING_DB}. If you really mean production, ` +
        `re-run with --allow-production (and make sure you have a backup).`,
    );
  }
  return dbPath;
}

/** Verify the on-disk file looks like a SQLite database (or doesn't exist). */
export function assertSqliteOrAbsent(dbPath) {
  if (!fs.existsSync(dbPath)) return;
  const fd = fs.openSync(dbPath, 'r');
  try {
    const buf = Buffer.alloc(16);
    fs.readSync(fd, buf, 0, 16, 0);
    if (buf.toString('utf8', 0, 15) !== 'SQLite format 3') {
      throw new Error(`${dbPath} exists but is not a SQLite database.`);
    }
  } finally {
    fs.closeSync(fd);
  }
}

export function timestamp(now = new Date()) {
  return now.toISOString().replace(/[:.]/g, '-');
}
