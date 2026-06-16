-- 0002_productization.sql
-- Additive columns/tables for the productization track. Applied ONLY to the
-- staging/public DB by the migration runner (production is never the default
-- target). All additions are nullable / defaulted so existing rows are valid.

-- Lock state for toon-limit downgrades: 1 = locked (read-only, hidden from
-- active panels) but data is RETAINED. Never deleted on downgrade.
ALTER TABLE toons ADD COLUMN locked INTEGER NOT NULL DEFAULT 0;

-- Cached entitlement plan id (e.g. 'free' | 'premium') so a panel render does
-- not need a live entitlement API call on every interaction.
ALTER TABLE users ADD COLUMN plan TEXT NOT NULL DEFAULT 'free';
ALTER TABLE users ADD COLUMN plan_checked_at TEXT;

-- Durable record of failed interactions, keyed by the error id shown to users.
-- Lets support look up a report by its ref code without scraping logs.
CREATE TABLE IF NOT EXISTS interaction_errors (
  error_id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  user_id TEXT,
  guild_id TEXT,
  command TEXT,
  custom_id TEXT,
  message TEXT
);
