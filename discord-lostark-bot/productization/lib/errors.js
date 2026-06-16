// productization/lib/errors.js
//
// Error IDs for failed interactions. When a handler throws, we mint a short
// reference code, log the full error against it, and show the USER only the
// code. Support can then grep the journal for one string instead of guessing.

let counter = 0;

/**
 * Short, roughly time-ordered, copy-pasteable id, e.g. "ERR-LK3F9A-7Q2".
 * Not cryptographic; just needs to be unique enough to find one log line.
 */
export function newErrorId(now = Date.now) {
  const t = Math.floor(now() / 1000).toString(36).toUpperCase();
  const rand = Math.random().toString(36).slice(2, 5).toUpperCase();
  counter = (counter + 1) % 1296; // 36^2
  const seq = counter.toString(36).toUpperCase().padStart(2, '0');
  return `ERR-${t}-${rand}${seq}`;
}

/** Message shown to the end user — actionable, no internals leaked. */
export function userFacingMessage(errorId) {
  return `Something went wrong (ref: \`${errorId}\`). If it keeps happening, share this code with support.`;
}

/** Pull only safe, non-PII-heavy fields off a discord.js interaction. */
export function describeInteraction(interaction) {
  if (!interaction || typeof interaction !== 'object') return {};
  const safe = {};
  if (interaction.id) safe.interactionId = interaction.id;
  if (interaction.commandName) safe.command = interaction.commandName;
  if (interaction.customId) safe.customId = interaction.customId;
  if (interaction.user?.id) safe.userId = interaction.user.id;
  if (interaction.guildId) safe.guildId = interaction.guildId;
  if (interaction.channelId) safe.channelId = interaction.channelId;
  if (typeof interaction.type !== 'undefined') safe.type = interaction.type;
  return safe;
}

/**
 * Log a failed interaction against a fresh error id and return the id so the
 * caller can surface userFacingMessage(id).
 * @param {object} logger  createLogger() instance
 * @param {{err: any, interaction?: object, errorId?: string, extra?: object}} ctx
 * @returns {string} errorId
 */
export function logInteractionError(logger, { err, interaction, errorId, extra } = {}) {
  const id = errorId || newErrorId();
  const fields = {
    errorId: id,
    ...describeInteraction(interaction),
    ...(extra || {}),
    err: err?.message || String(err),
    stack: err?.stack,
  };
  logger.error('interaction_failed', fields);
  return id;
}
