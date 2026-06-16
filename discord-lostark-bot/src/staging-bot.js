// productization/staging-bot.js
//
// Runnable bootstrap for the STAGING / public-beta bot. It is a SEPARATE
// process from the live guild bot: its own env file, token, database, and
// single-instance lock. It demonstrates and exercises every readiness module
// (versioned custom_ids + self-heal, entitlements, toon limits, error ids,
// structured logging) on a compact command surface.
//
// It refuses to start if it would touch production (same token, prod DB, or the
// live guild). Run:  node productization/staging-bot.js
// Requires a .env.staging with a DIFFERENT Discord application token.

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import dotenv from 'dotenv';
import {
  ActionRowBuilder, ButtonBuilder, ButtonStyle, Client, Events,
  GatewayIntentBits, MessageFlags, SlashCommandBuilder, REST, Routes,
} from 'discord.js';

import { loadConfig, pointsAtProduction, PRODUCTION } from './config.js';
import { openStagingDb } from './staging-db.js';
import { createLogger } from './lib/logger.js';
import { encode, decode } from './lib/customid.js';
import { resolveProvider, effectiveMaxToons } from './lib/entitlements.js';
import { partitionRoster, addToonDecision } from './lib/toonlimits.js';
import { newErrorId, userFacingMessage, logInteractionError, describeInteraction } from './lib/errors.js';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(HERE, '..');

// ---- Environment + hard safety guards --------------------------------------
dotenv.config({ path: path.join(REPO_ROOT, '.env.staging') });
// Default to the public profile + staging DB unless the env says otherwise.
process.env.BOT_PROFILE = process.env.BOT_PROFILE || 'public';
process.env.BOT_DB_PATH =
  process.env.BOT_DB_PATH || path.join(REPO_ROOT, 'lostark.staging.db');

const config = loadConfig(process.env);
const log = createLogger({ level: process.env.LOG_LEVEL || 'info', base: { svc: 'lostark-staging' } });

function refuseIfProduction() {
  if (pointsAtProduction(config)) {
    throw new Error(`staging bot pointed at the production DB (${config.dbPath}); aborting.`);
  }
  if (config.guildId === PRODUCTION.guildId) {
    throw new Error(`staging bot pinned to the live guild (${PRODUCTION.guildId}); aborting.`);
  }
  // Refuse to reuse the production token (would create a duplicate process on
  // the live application). Best-effort read of the prod .env.
  try {
    const prod = dotenv.parse(fs.readFileSync(path.join(REPO_ROOT, '.env')));
    if (prod.DISCORD_TOKEN && prod.DISCORD_TOKEN === config.token) {
      throw new Error('staging token equals the production token; aborting.');
    }
  } catch (e) {
    if (e.message.includes('equals the production token')) throw e;
    // no prod .env readable -> nothing to compare, continue
  }
  if (!config.token) throw new Error('DISCORD_TOKEN missing in .env.staging; aborting.');
}

// ---- Single-instance lock (staging-specific path) --------------------------
const LOCK = path.join(REPO_ROOT, config.lockFile);
function acquireLock() {
  try {
    fs.writeFileSync(LOCK, `${process.pid}\n`, { flag: 'wx' });
  } catch (err) {
    if (err.code !== 'EEXIST') throw err;
    const pid = Number.parseInt(fs.readFileSync(LOCK, 'utf8').trim(), 10);
    try { process.kill(pid, 0); throw new Error(`staging bot already running (pid ${pid})`); }
    catch (e) { if (e.code !== 'ESRCH') throw e; }
    fs.writeFileSync(LOCK, `${process.pid}\n`); // stale lock -> take over
  }
  const release = () => { try { fs.unlinkSync(LOCK); } catch {} };
  process.on('exit', release);
  process.on('SIGINT', () => { release(); process.exit(0); });
  process.on('SIGTERM', () => { release(); process.exit(0); });
}

// ---- Command definitions ---------------------------------------------------
export const stagingCommands = [
  new SlashCommandBuilder().setName('ping').setDescription('Staging health check'),
  new SlashCommandBuilder().setName('plan').setDescription('Show your current plan + toon limit'),
  new SlashCommandBuilder().setName('toons').setDescription('List your toons (locked ones flagged)'),
  new SlashCommandBuilder().setName('toonadd').setDescription('Add a toon (enforces plan limit)')
    .addStringOption((o) => o.setName('name').setDescription('Toon name').setRequired(true))
    .addIntegerOption((o) => o.setName('ilevel').setDescription('Item level').setRequired(true)),
  new SlashCommandBuilder().setName('demo').setDescription('Post a versioned panel (stale-heal demo)'),
  new SlashCommandBuilder().setName('exportmydata').setDescription('Get a copy of your stored data'),
].map((c) => c.toJSON());

export async function deployStagingCommands() {
  const rest = new REST({ version: '10' }).setToken(config.token);
  if (config.commandScope === 'guild') {
    if (!config.guildId) throw new Error('guild scope needs DISCORD_GUILD_ID');
    await rest.put(Routes.applicationGuildCommands(config.clientId, config.guildId), { body: stagingCommands });
    log.info('commands_deployed', { scope: 'guild', guildId: config.guildId, n: stagingCommands.length });
  } else {
    await rest.put(Routes.applicationCommands(config.clientId), { body: stagingCommands });
    log.info('commands_deployed', { scope: 'global', n: stagingCommands.length });
  }
}

// ---- Bot wiring ------------------------------------------------------------
function buildClient(db) {
  const provider = resolveProvider(config, {
    // Wire a real Discord entitlement fetch here when PREMIUM_ENABLED. Left
    // undefined => resolveProvider returns the free-tier provider.
    fetchEntitlements: undefined,
  });

  const client = new Client({ intents: [GatewayIntentBits.Guilds] });

  client.once(Events.ClientReady, (c) => log.info('ready', { tag: c.user.tag, profile: config.profile }));

  client.on(Events.InteractionCreate, async (interaction) => {
    try {
      if (interaction.isChatInputCommand()) {
        await handleCommand(interaction, db, provider);
      } else if (interaction.isButton()) {
        await handleButton(interaction, db);
      }
    } catch (err) {
      const errorId = newErrorId();
      logInteractionError(log, { err, interaction, errorId });
      try {
        db.recordInteractionError({ errorId, ...describeInteraction(interaction), message: err?.message });
      } catch {}
      const msg = userFacingMessage(errorId);
      if (interaction.isRepliable()) {
        const payload = { content: msg, flags: MessageFlags.Ephemeral };
        if (interaction.deferred || interaction.replied) await interaction.editReply(msg).catch(() => {});
        else await interaction.reply(payload).catch(() => {});
      }
    }
  });

  return client;
}

async function handleCommand(interaction, db, provider) {
  const uid = interaction.user.id;
  db.ensureUser(uid);
  const cmd = interaction.commandName;

  if (cmd === 'ping') {
    return interaction.reply({ content: `pong (staging, profile=${config.profile})`, flags: MessageFlags.Ephemeral });
  }

  if (cmd === 'plan') {
    const plan = await provider.getPlan(uid);
    const limit = effectiveMaxToons(plan, config);
    db.setPlan(uid, plan.id);
    return interaction.reply({
      content: `Plan: **${plan.name}** — toon limit: ${Number.isFinite(limit) ? limit : 'unlimited'} ` +
        `(premium ${config.flags.PREMIUM_ENABLED ? 'on' : 'off'}, limits ${config.flags.TOON_LIMIT_ENFORCED ? 'enforced' : 'off'})`,
      flags: MessageFlags.Ephemeral,
    });
  }

  if (cmd === 'toons') {
    const plan = await provider.getPlan(uid);
    const limit = effectiveMaxToons(plan, config);
    const { active, locked } = partitionRoster(db.getToons(uid), limit);
    const lines = [
      ...active.map((t) => `• ${t.name} (${t.ilevel})`),
      ...locked.map((t) => `🔒 ${t.name} (${t.ilevel}) — locked (upgrade to unlock)`),
    ];
    return interaction.reply({ content: lines.join('\n') || 'No toons yet.', flags: MessageFlags.Ephemeral });
  }

  if (cmd === 'toonadd') {
    const name = interaction.options.getString('name', true).trim();
    const ilevel = interaction.options.getInteger('ilevel', true);
    const plan = await provider.getPlan(uid);
    const limit = effectiveMaxToons(plan, config);
    const decision = addToonDecision(db.countActiveToons(uid), limit, plan.name);
    if (!decision.allowed) {
      return interaction.reply({ content: decision.reason, flags: MessageFlags.Ephemeral });
    }
    db.addToon(uid, name, ilevel);
    return interaction.reply({ content: `Added **${name}** (${ilevel}).`, flags: MessageFlags.Ephemeral });
  }

  if (cmd === 'demo') {
    const row = new ActionRowBuilder().addComponents(
      new ButtonBuilder().setCustomId(encode('demo', uid, ['hello'])).setLabel('Click me').setStyle(ButtonStyle.Primary),
    );
    return interaction.reply({ content: 'Versioned panel (try clicking after a redeploy):', components: [row], flags: MessageFlags.Ephemeral });
  }

  if (cmd === 'exportmydata') {
    const toons = db.getToons(uid);
    const json = JSON.stringify({ userId: uid, toons }, null, 2).slice(0, 1800);
    return interaction.reply({ content: `\`\`\`json\n${json}\n\`\`\``, flags: MessageFlags.Ephemeral });
  }
}

async function handleButton(interaction, db) {
  const parsed = decode(interaction.customId);
  // Stale-view self-heal: an old/legacy custom_id from a pre-redeploy message.
  if (config.flags.STALE_VIEW_HEALING && (parsed.stale || !parsed.valid)) {
    log.info('stale_view_healed', { customId: interaction.customId, version: parsed.version });
    return interaction.reply({
      content: 'This panel was from an older version and has expired. Re-run the command to get a fresh one.',
      flags: MessageFlags.Ephemeral,
    });
  }
  if (interaction.user.id !== parsed.owner) {
    return interaction.reply({ content: 'Not your panel.', flags: MessageFlags.Ephemeral });
  }
  return interaction.reply({ content: `Button ok (kind=${parsed.kind}, v${parsed.version}).`, flags: MessageFlags.Ephemeral });
}

async function main() {
  refuseIfProduction();
  acquireLock();
  const db = openStagingDb(config.dbPath, { logger: log });
  log.info('staging_db_open', { dbPath: config.dbPath });
  if (process.argv.includes('--deploy')) {
    await deployStagingCommands();
    if (process.argv.includes('--deploy-only')) return;
  }
  const client = buildClient(db);
  await client.login(config.token);
}

if (import.meta.url === `file://${process.argv[1]}`) {
  main().catch((err) => {
    log.error('staging_boot_failed', { err: err.message });
    process.exit(1);
  });
}
