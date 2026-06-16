-- 0001_baseline.sql
-- Idempotent baseline that reproduces the live bot's schema (src/db.js) so a
-- fresh STAGING database starts from a faithful copy of production's shape.
-- Safe to apply to an existing copy of the prod DB: every statement is IF NOT
-- EXISTS, so it is a no-op there.

CREATE TABLE IF NOT EXISTS users (
  discord_id TEXT PRIMARY KEY,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  theme TEXT NOT NULL DEFAULT 'gold'
);

CREATE TABLE IF NOT EXISTS toons (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  discord_id TEXT NOT NULL,
  name TEXT NOT NULL,
  ilevel INTEGER NOT NULL,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(discord_id, name)
);

CREATE TABLE IF NOT EXISTS activities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  min_ilevel INTEGER NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS toon_activity_checks (
  toon_id INTEGER NOT NULL,
  activity_id INTEGER NOT NULL,
  checked INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (toon_id, activity_id)
);

CREATE TABLE IF NOT EXISTS toon_activity_mode_prefs (
  toon_id INTEGER NOT NULL,
  base_name TEXT NOT NULL,
  activity_id INTEGER NOT NULL,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (toon_id, base_name)
);

CREATE TABLE IF NOT EXISTS toon_raid_display_prefs (
  toon_id INTEGER PRIMARY KEY,
  visible_count INTEGER NOT NULL DEFAULT 3,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tracked_raids_messages (
  discord_id TEXT PRIMARY KEY,
  guild_id TEXT,
  channel_id TEXT NOT NULL,
  message_id TEXT NOT NULL,
  username TEXT NOT NULL,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
