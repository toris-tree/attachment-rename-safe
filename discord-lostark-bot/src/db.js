import Database from 'better-sqlite3';

const db = new Database('lostark.db');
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
const getToonByNameStmt = db.prepare(`SELECT id, name, ilevel FROM toons WHERE discord_id = ? AND name = ?`);
const updateToonNameStmt = db.prepare(`UPDATE toons SET name = ? WHERE id = ? AND discord_id = ?`);
const updateToonIlevelStmt = db.prepare(`UPDATE toons SET ilevel = ? WHERE id = ? AND discord_id = ?`);
const removeAllToonsStmt = db.prepare(`DELETE FROM toons WHERE discord_id = ?`);
const removeToonByNameStmt = db.prepare(`DELETE FROM toons WHERE discord_id = ? AND name = ?`);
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

export function removeToonByName(discordId, name) {
  return removeToonByNameStmt.run(discordId, name);
}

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


export function getUserTheme(discordId) {
  const row = getUserThemeStmt.get(discordId);
  return ['gold', 'purple', 'blue', 'teal', 'white', 'slate'].includes(row?.theme) ? ({ white: 'blue', slate: 'blue' }[row?.theme] || row?.theme) : 'gold';
}

export function setUserTheme(discordId, theme) {
  const normalized = { white: 'blue', slate: 'blue' }[theme] || theme;
  const v = ['gold', 'purple', 'blue', 'teal'].includes(normalized) ? normalized : 'gold';
  ensureUser(discordId);
  return setUserThemeStmt.run(v, discordId);
}


export function getActivityModePreference(toonId, baseName) {
  return getModePrefStmt.get(toonId, baseName)?.activity_id ?? null;
}

export function setActivityModePreference(toonId, baseName, activityId) {
  return setModePrefStmt.run(toonId, baseName, activityId);
}
