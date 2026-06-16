// productization/staging-db.js
//
// Data layer for the STAGING/public bot. Deliberately separate from the live
// src/db.js (which hardcodes 'lostark.db' and would open production on import).
// This module opens whatever path it is given and runs migrations on open, so
// the schema (including the productization columns) is always present.

import Database from 'better-sqlite3';
import { runMigrations } from './ops/migrate.js';

export function openStagingDb(dbPath, { migrate = true, logger = console } = {}) {
  if (migrate) runMigrations({ db: dbPath, logger });
  const db = new Database(dbPath);
  db.pragma('journal_mode = WAL');
  db.pragma('foreign_keys = ON');

  const stmts = {
    ensureUser: db.prepare('INSERT OR IGNORE INTO users(discord_id) VALUES (?)'),
    getUser: db.prepare('SELECT * FROM users WHERE discord_id = ?'),
    setPlan: db.prepare('UPDATE users SET plan = ?, plan_checked_at = CURRENT_TIMESTAMP WHERE discord_id = ?'),
    getToons: db.prepare('SELECT id, name, ilevel, locked FROM toons WHERE discord_id = ? ORDER BY ilevel DESC, name ASC'),
    countActive: db.prepare('SELECT COUNT(*) AS c FROM toons WHERE discord_id = ? AND locked = 0'),
    addToon: db.prepare('INSERT INTO toons(discord_id, name, ilevel) VALUES (?, ?, ?)'),
    setLocked: db.prepare('UPDATE toons SET locked = ? WHERE id = ?'),
    recordError: db.prepare(`INSERT OR REPLACE INTO interaction_errors
      (error_id, user_id, guild_id, command, custom_id, message)
      VALUES (?, ?, ?, ?, ?, ?)`),
  };

  return {
    raw: db,
    close: () => db.close(),
    ensureUser: (id) => stmts.ensureUser.run(String(id)),
    getUser: (id) => stmts.getUser.get(String(id)) ?? null,
    setPlan: (id, plan) => stmts.setPlan.run(String(plan), String(id)),
    getToons: (id) => stmts.getToons.all(String(id)),
    countActiveToons: (id) => stmts.countActive.get(String(id)).c,
    addToon: (id, name, ilevel) => stmts.addToon.run(String(id), name, ilevel),
    setToonLocked: (toonId, locked) => stmts.setLocked.run(locked ? 1 : 0, toonId),
    recordInteractionError: (e) =>
      stmts.recordError.run(e.errorId, e.userId ?? null, e.guildId ?? null, e.command ?? null, e.customId ?? null, e.message ?? null),
  };
}
