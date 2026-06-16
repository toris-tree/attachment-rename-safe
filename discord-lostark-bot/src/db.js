import Database from 'better-sqlite3';

// Canonical DB path. Defaults to the live guild DB; staging/public set BOT_DB_PATH.
// (dotenv is loaded by index.js before this module is imported.)
export const DB_FILE = process.env.BOT_DB_PATH || 'lostark.db';

const db = new Database(DB_FILE);
db.pragma('journal_mode = WAL');

db.exec(`
CREATE TABLE IF NOT EXISTS users (
  discord_id TEXT PRIMARY KEY,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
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
`);


// one-time lightweight migration for user theme preference
try {
  const userCols = db.prepare(`PRAGMA table_info(users)`).all();
  const hasTheme = userCols.some(c => c.name === 'theme');
  if (!hasTheme) {
    db.exec(`ALTER TABLE users ADD COLUMN theme TEXT NOT NULL DEFAULT 'gold'`);
  }
} catch (e) {
  // ignore if column already exists/race
}

const ensureUserStmt = db.prepare(`INSERT OR IGNORE INTO users(discord_id) VALUES (?)`);
const getUserThemeStmt = db.prepare(`SELECT theme FROM users WHERE discord_id = ?`);
const setUserThemeStmt = db.prepare(`UPDATE users SET theme = ? WHERE discord_id = ?`);
const addToonStmt = db.prepare(`INSERT INTO toons(discord_id, name, ilevel) VALUES (?, ?, ?)`);
const getToonsStmt = db.prepare(`SELECT id, name, ilevel FROM toons WHERE discord_id = ? ORDER BY ilevel DESC, name ASC`);
const getToonByNameStmt = db.prepare(`SELECT id, name, ilevel FROM toons WHERE discord_id = ? AND lower(trim(name)) = lower(trim(?)) COLLATE NOCASE`);
const updateToonNameStmt = db.prepare(`UPDATE toons SET name = ? WHERE id = ? AND discord_id = ?`);
const updateToonIlevelStmt = db.prepare(`UPDATE toons SET ilevel = ? WHERE id = ? AND discord_id = ?`);
const removeAllToonsStmt = db.prepare(`DELETE FROM toons WHERE discord_id = ?`);
const removeToonActivityChecksStmt = db.prepare(`DELETE FROM toon_activity_checks WHERE toon_id = ?`);
const removeToonModePrefsStmt = db.prepare(`DELETE FROM toon_activity_mode_prefs WHERE toon_id = ?`);
const removeToonByIdStmt = db.prepare(`DELETE FROM toons WHERE id = ? AND discord_id = ?`);
const deactivateActivityStmt = db.prepare(`UPDATE activities SET active = 0 WHERE name = ?`);
const renameActivityStmt = db.prepare(`UPDATE activities SET name = ? WHERE name = ?`);
const setActivityMinStmt = db.prepare(`UPDATE activities SET min_ilevel = ? WHERE name = ?`);
const addActivityStmt = db.prepare(`INSERT INTO activities(name, min_ilevel, active) VALUES (?, ?, 1) ON CONFLICT(name) DO UPDATE SET min_ilevel=excluded.min_ilevel, active=1`);
const listActivitiesStmt = db.prepare(`SELECT id, name, min_ilevel FROM activities WHERE active = 1 ORDER BY min_ilevel DESC, name ASC`);
const resetAllChecksStmt = db.prepare(`UPDATE toon_activity_checks SET checked = 0, updated_at = CURRENT_TIMESTAMP`);

const eligibleForToonStmt = db.prepare(`SELECT a.id, a.name, a.min_ilevel, COALESCE(tac.checked, 0) AS checked
FROM activities a
LEFT JOIN toon_activity_checks tac
  ON tac.activity_id = a.id AND tac.toon_id = ?
WHERE a.active = 1 AND a.min_ilevel <= ?
ORDER BY a.min_ilevel DESC, a.name ASC
`);
const upsertCheckStmt = db.prepare(`
INSERT INTO toon_activity_checks(toon_id, activity_id, checked, updated_at)
VALUES (?, ?, ?, CURRENT_TIMESTAMP)
ON CONFLICT(toon_id, activity_id)
DO UPDATE SET checked=excluded.checked, updated_at=CURRENT_TIMESTAMP
`);
const getModePrefStmt = db.prepare(`SELECT activity_id FROM toon_activity_mode_prefs WHERE toon_id = ? AND base_name = ?`);
const setModePrefStmt = db.prepare(`
INSERT INTO toon_activity_mode_prefs(toon_id, base_name, activity_id, updated_at)
VALUES (?, ?, ?, CURRENT_TIMESTAMP)
ON CONFLICT(toon_id, base_name)
DO UPDATE SET activity_id=excluded.activity_id, updated_at=CURRENT_TIMESTAMP
`);
const getRaidDisplayPrefStmt = db.prepare(`SELECT visible_count FROM toon_raid_display_prefs WHERE toon_id = ?`);
const setRaidDisplayPrefStmt = db.prepare(`
INSERT INTO toon_raid_display_prefs(toon_id, visible_count, updated_at)
VALUES (?, ?, CURRENT_TIMESTAMP)
ON CONFLICT(toon_id)
DO UPDATE SET visible_count=excluded.visible_count, updated_at=CURRENT_TIMESTAMP
`);

const getTrackedRaidsMessagesStmt = db.prepare(`SELECT discord_id, guild_id, channel_id, message_id, username FROM tracked_raids_messages`);
const getTrackedRaidsMessageStmt = db.prepare(`SELECT discord_id, guild_id, channel_id, message_id, username FROM tracked_raids_messages WHERE discord_id = ?`);
const upsertTrackedRaidsMessageStmt = db.prepare(`
INSERT INTO tracked_raids_messages(discord_id, guild_id, channel_id, message_id, username, updated_at)
VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
ON CONFLICT(discord_id)
DO UPDATE SET
  guild_id=excluded.guild_id,
  channel_id=excluded.channel_id,
  message_id=excluded.message_id,
  username=excluded.username,
  updated_at=CURRENT_TIMESTAMP
`);
const deleteTrackedRaidsMessageStmt = db.prepare(`DELETE FROM tracked_raids_messages WHERE discord_id = ?`);


export function deactivateActivity(name) {
  return deactivateActivityStmt.run(name.trim());
}

export function renameActivity(oldName, newName) {
  return renameActivityStmt.run(newName.trim(), oldName.trim());
}

export function resetAllActivityChecks() {
  return resetAllChecksStmt.run();
}

export function setActivityMinIlevel(name, minIlevel) {
  return setActivityMinStmt.run(minIlevel, name.trim());
}

export function ensureUser(discordId) {
  ensureUserStmt.run(discordId);
}

export function resetToons(discordId) {
  removeAllToonsStmt.run(discordId);
}

export function addToon(discordId, name, ilevel) {
  return addToonStmt.run(discordId, name, ilevel);
}

export const removeToonByName = db.transaction((discordId, name) => {
  const toon = getToonByNameStmt.get(discordId, name);
  if (!toon) return { changes: 0 };

  removeToonActivityChecksStmt.run(toon.id);
  removeToonModePrefsStmt.run(toon.id);
  const res = removeToonByIdStmt.run(toon.id, discordId);
  return { ...res, toon };
});

export function getToons(discordId) {
  return getToonsStmt.all(discordId);
}

export function getToonByName(discordId, name) {
  return getToonByNameStmt.get(discordId, name);
}

export function updateToonName(discordId, toonId, newName) {
  return updateToonNameStmt.run(newName, toonId, discordId);
}

export function updateToonIlevel(discordId, toonId, ilevel) {
  return updateToonIlevelStmt.run(ilevel, toonId, discordId);
}

export function addOrUpdateActivity(name, minIlevel) {
  return addActivityStmt.run(name, minIlevel);
}

export function listActivities() {
  return listActivitiesStmt.all();
}

export function eligibleActivitiesForToon(toonId, ilevel) {
  return eligibleForToonStmt.all(toonId, ilevel);
}

export function setActivityCheck(toonId, activityId, checked) {
  upsertCheckStmt.run(toonId, activityId, checked ? 1 : 0);
}

export default db;


const VALID_THEMES = new Set(['gold', 'pink', 'teal', 'blue', 'slate', 'red', 'green', 'orange', 'silver', 'white']);

export function getUserTheme(discordId) {
  const row = getUserThemeStmt.get(discordId);
  const theme = row?.theme === 'purple' ? 'pink' : row?.theme;
  return VALID_THEMES.has(theme) ? theme : 'gold';
}

export function setUserTheme(discordId, theme) {
  const normalized = theme === 'purple' ? 'pink' : theme;
  const v = VALID_THEMES.has(normalized) ? normalized : 'gold';
  ensureUser(discordId);
  return setUserThemeStmt.run(v, discordId);
}


export function getActivityModePreference(toonId, baseName) {
  return getModePrefStmt.get(toonId, baseName)?.activity_id ?? null;
}

export function setActivityModePreference(toonId, baseName, activityId) {
  return setModePrefStmt.run(toonId, baseName, activityId);
}

export function getRaidDisplayPreference(toonId) {
  return getRaidDisplayPrefStmt.get(toonId)?.visible_count ?? null;
}

export function setRaidDisplayPreference(toonId, visibleCount) {
  return setRaidDisplayPrefStmt.run(toonId, visibleCount);
}


export function getTrackedRaidsMessage(discordId) {
  return getTrackedRaidsMessageStmt.get(String(discordId)) ?? null;
}

export function listTrackedRaidsMessages() {
  return getTrackedRaidsMessagesStmt.all();
}

export function setTrackedRaidsMessage(discordId, tracked) {
  return upsertTrackedRaidsMessageStmt.run(
    String(discordId),
    tracked.guildId ?? null,
    String(tracked.channelId),
    String(tracked.messageId),
    String(tracked.username),
  );
}

export function clearTrackedRaidsMessage(discordId) {
  return deleteTrackedRaidsMessageStmt.run(String(discordId));
}


// --- Productization: durable interaction-error log (priority 2) ----------------
// The interaction_errors table is added by migration 0002 and is NOT present on
// the un-migrated live DB. We therefore detect it lazily and prepare the insert
// only on first successful use, so importing this module can never throw and a
// missing table degrades to "log only" instead of crashing an interaction.
let _interactionErrorsReady = null; // null = unknown, true/false = cached
let _recordErrorStmt = null;

function interactionErrorsAvailable() {
  if (_interactionErrorsReady !== null) return _interactionErrorsReady;
  try {
    const row = db
      .prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='interaction_errors'")
      .get();
    _interactionErrorsReady = !!row;
  } catch {
    _interactionErrorsReady = false;
  }
  return _interactionErrorsReady;
}

/**
 * Persist a failed-interaction record keyed by the error id shown to the user.
 * No-ops (returns false) if the table is absent or the write fails — it must
 * never throw into the interaction path.
 */
export function recordInteractionError({ errorId, userId, guildId, command, customId, message } = {}) {
  if (!errorId || !interactionErrorsAvailable()) return false;
  try {
    if (!_recordErrorStmt) {
      _recordErrorStmt = db.prepare(
        `INSERT OR REPLACE INTO interaction_errors
           (error_id, user_id, guild_id, command, custom_id, message)
         VALUES (?, ?, ?, ?, ?, ?)`,
      );
    }
    _recordErrorStmt.run(
      String(errorId),
      userId != null ? String(userId) : null,
      guildId != null ? String(guildId) : null,
      command != null ? String(command) : null,
      customId != null ? String(customId) : null,
      message != null ? String(message).slice(0, 2000) : null,
    );
    return true;
  } catch {
    return false;
  }
}
