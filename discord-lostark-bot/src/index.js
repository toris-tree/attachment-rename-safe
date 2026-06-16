import 'dotenv/config';
import {
  ActionRowBuilder,
  AttachmentBuilder,
  ButtonBuilder,
  ButtonStyle,
  Client,
  Events,
  GatewayIntentBits,
  MessageFlags,
  EmbedBuilder,
  StringSelectMenuBuilder,
} from 'discord.js';
import {
  AudioPlayerStatus,
  EndBehaviorType,
  StreamType,
  createAudioPlayer,
  createAudioResource,
  getVoiceConnection,
  joinVoiceChannel,
} from '@discordjs/voice';
import prism from 'prism-media';
import { EdgeTTS } from 'node-edge-tts';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';

const INSTANCE_LOCK_PATH = path.resolve(process.cwd(), '.bot-instance.lock');
let instanceLockHeld = false;

function pidIsRunning(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

function releaseInstanceLock() {
  if (!instanceLockHeld) return;
  try {
    const current = fs.readFileSync(INSTANCE_LOCK_PATH, 'utf8').trim();
    if (current === String(process.pid)) {
      fs.unlinkSync(INSTANCE_LOCK_PATH);
    }
  } catch {}
  instanceLockHeld = false;
}

function acquireInstanceLock() {
  try {
    fs.writeFileSync(INSTANCE_LOCK_PATH, `${process.pid}
`, { flag: 'wx' });
    instanceLockHeld = true;
    return;
  } catch (err) {
    if (err?.code !== 'EEXIST') throw err;
  }

  let existingPid = null;
  try {
    existingPid = Number.parseInt(fs.readFileSync(INSTANCE_LOCK_PATH, 'utf8').trim(), 10);
  } catch {}

  if (pidIsRunning(existingPid)) {
    console.error(`Another Lost Ark bot instance is already running (pid ${existingPid}). Exiting.`);
    process.exit(1);
  }

  try {
    fs.unlinkSync(INSTANCE_LOCK_PATH);
  } catch {}

  try {
    fs.writeFileSync(INSTANCE_LOCK_PATH, `${process.pid}
`, { flag: 'wx' });
    instanceLockHeld = true;
  } catch (err) {
    console.error('Failed to acquire single-instance lock for Lost Ark bot.', err);
    process.exit(1);
  }
}

acquireInstanceLock();
process.on('exit', releaseInstanceLock);
process.on('SIGINT', () => { releaseInstanceLock(); process.exit(0); });
process.on('SIGTERM', () => { releaseInstanceLock(); process.exit(0); });
process.on('uncaughtException', (err) => {
  console.error(err);
  releaseInstanceLock();
  process.exit(1);
});

import {
  addOrUpdateActivity,
  addToon,
  removeToonByName,
  eligibleActivitiesForToon,
  ensureUser,
  getToonByName,
  getToons,
  listActivities,
  resetToons,
  setActivityCheck,
  getUserTheme,
  setUserTheme,
  updateToonIlevel,
  updateToonName,
  getActivityModePreference,
  setActivityModePreference,
  getRaidDisplayPreference,
  setRaidDisplayPreference,
  getTrackedRaidsMessage,
  listTrackedRaidsMessages,
  setTrackedRaidsMessage,
  clearTrackedRaidsMessage,
} from './db.js';

import { resetAllActivityChecks } from './db.js';
import { deactivateActivity, renameActivity, setActivityMinIlevel } from './db.js';
import { recordInteractionError, DB_FILE } from './db.js';

// Productization plumbing (all behavior-preserving with flags at their defaults).
import { loadConfig } from './config.js';
import { createLogger } from './lib/logger.js';
import { newErrorId, userFacingMessage, describeInteraction } from './lib/errors.js';
import { decode as decodeCustomId, encode as encodeCustomId, CUSTOM_ID_VERSION } from './lib/customid.js';
import { resolveProvider, effectiveMaxToons } from './lib/entitlements.js';
import { addToonDecision } from './lib/toonlimits.js';
import { healthSnapshot, exportUserData } from './ops/diagnostics.js';

// Canonical config + structured logger. Defaults reproduce the current guild
// bot exactly: profile="guild", commands guild-scoped, every premium/public flag
// OFF. See src/config.js.
const config = loadConfig(process.env);
const log = createLogger({
  level: process.env.LOG_LEVEL || 'info',
  base: { svc: 'lostark-bot', profile: config.profile, ui: CUSTOM_ID_VERSION },
});
// FreeTierProvider unless PREMIUM is explicitly enabled AND fully configured.
const entitlements = resolveProvider(config);

const token = config.token;
const adminIds = config.adminIds; // Set<string>, parsed from ADMIN_USER_IDS
const voiceChannelAllowlist = new Set(
  (process.env.VOICE_CHANNEL_ALLOWLIST || '')
    .split(',')
    .map(x => x.trim())
    .filter(Boolean),
);

if (!token) {
  console.error('Missing DISCORD_TOKEN in .env');
  process.exit(1);
}

log.info('boot', {
  commandScope: config.commandScope,
  db: DB_FILE,
  flags: config.flags,
  admins: adminIds.size,
});

// Versioned custom_id emitter (priority 3). Emits "<kind>:v<N>:<owner>:<args...>".
// Already-posted messages carry legacy (unversioned) ids; decodeCustomId() reads
// both and yields the SAME {kind, owner, args}, so old and new buttons route
// identically. When a future release changes a panel's layout, bumping
// CUSTOM_ID_VERSION makes old buttons decode as `stale`, and the self-heal path
// re-renders a fresh panel instead of throwing the generic error.
function cid(kind, owner, ...args) {
  return encodeCustomId(kind, String(owner), args.map((a) => String(a)));
}

const client = new Client({
  intents: [
    GatewayIntentBits.Guilds,
    GatewayIntentBits.GuildMessages,
    GatewayIntentBits.DirectMessages,
    GatewayIntentBits.GuildVoiceStates,
    GatewayIntentBits.MessageContent, // needed for /toonsetup wizard
  ],
  partials: ['CHANNEL'],
});

const ttsQueueByGuild = new Map();
const THEMES = {
  gold:   { raidAnsi: '[2;33m', embedColor: 0xF1C40F },
  pink:   { raidAnsi: '[0;35m', embedColor: 0x9B59B6 },
  teal:   { raidAnsi: '[0;36m', embedColor: 0x2A9D8F },
  blue:   { raidAnsi: '[1;34m', embedColor: 0x3B82F6 },
  slate:  { raidAnsi: '[2;37m', embedColor: 0x94A3B8 },
  red:    { raidAnsi: '[0;31m', embedColor: 0xEF4444 },
  green:  { raidAnsi: '[0;32m', embedColor: 0x22C55E },
  orange: { raidAnsi: '[0;33m', embedColor: 0xF97316 },
  silver: { raidAnsi: '[0;37m', embedColor: 0xCBD5E1 },
  white:  { raidAnsi: '[1;37m', embedColor: 0xF8FAFC },
};


function getOrCreateGuildQueue(guildId) {
  if (!ttsQueueByGuild.has(guildId)) {
    ttsQueueByGuild.set(guildId, {
      items: [],
      playing: false,
      player: null,
      connection: null,
      textChannelId: null,
      voiceChannelId: null,
    });
  }
  return ttsQueueByGuild.get(guildId);
}

const setupSessions = new Map();
const guildVoiceState = new Map(); // guildId -> { connection, player, textChannelId, listening }
// ownerId -> { guildId, channelId, messageId, username }
const latestRaidsMessageByUser = new Map(listTrackedRaidsMessages().map((row) => [String(row.discord_id), { guildId: row.guild_id, channelId: row.channel_id, messageId: row.message_id, username: row.username }]));
const raidsUiStateByUser = new Map();
const execFileAsync = promisify(execFile);

const EDGE_VOICE = process.env.EDGE_TTS_VOICE || 'en-US-AvaMultilingualNeural';
const TRANSCRIBE_CMD = process.env.TRANSCRIBE_CMD || '/home/tori/.openclaw/workspace/tools/transcribe.sh';
const VOICE_CHANNEL_ENABLED = (process.env.VOICE_CHANNEL_ENABLED || 'false').toLowerCase() === 'true';
const EMBED_SPACER = '\u2800';
const RAIDS_FIELD_NAME_MIN_CHARS = 22;
const RAIDS_FIELD_NAME_MAX_CHARS = 18;
const RAIDS_FIELD_VALUE_MIN_CHARS = 8;
const RAIDS_ROW_COLUMNS = 3;
const RAIDS_WIDE_ROW_COLUMNS = 2;
const DEFAULT_VISIBLE_RAID_COUNT = 3;
const MAX_RAID_DISPLAY_SLOTS = 5;
const RAID_GOLD_REFERENCE = [
  {
    name: 'Horizon Cathedral',
    rows: [
      { diff: 'S3', ilvl: '1750', normal: '-', bound: '50,000' },
      { diff: 'S2', ilvl: '1720', normal: '-', bound: '40,000' },
      { diff: 'S1', ilvl: '1700', normal: '-', bound: '30,000' },
    ],
  },
  {
    name: 'Serca',
    rows: [
      { diff: 'NM', ilvl: '1740', normal: '54,000', bound: '-' },
      { diff: 'H', ilvl: '1730', normal: '44,000', bound: '-' },
      { diff: 'N', ilvl: '1710', normal: '17,500', bound: '17,500' },
    ],
  },
  {
    name: 'Final Act',
    rows: [
      { diff: 'H', ilvl: '1730', normal: '52,000', bound: '-' },
      { diff: 'N', ilvl: '1710', normal: '20,000', bound: '20,000' },
    ],
  },
  {
    name: 'Act 4',
    rows: [
      { diff: 'H', ilvl: '1720', normal: '42,000', bound: '-' },
      { diff: 'N', ilvl: '1700', normal: '16,500', bound: '16,500' },
    ],
  },
  {
    name: 'Act 3',
    rows: [
      { diff: 'H', ilvl: '1700', normal: '13,500', bound: '13,500' },
      { diff: 'N', ilvl: '1680', normal: '10,500', bound: '10,500' },
    ],
  },
  {
    name: 'Act 2',
    rows: [
      { diff: 'H', ilvl: '1690', normal: '11,500', bound: '11,500' },
      { diff: 'N', ilvl: '1670', normal: '8,250', bound: '8,250' },
    ],
  },
  {
    name: 'Act 1',
    rows: [
      { diff: 'H', ilvl: '1680', normal: '9,000', bound: '9,000' },
      { diff: 'N', ilvl: '1660', normal: '5,750', bound: '5,750' },
    ],
  },
];

/** Format user toons list */
function fmtToons(discordId) {
  const toons = getToons(discordId);
  if (!toons.length) return 'No toons yet. Run `/toonsetup` first.';
  return toons.map((t, i) => `${i + 1}. ${t.name} (${t.ilevel})`).join('\n');
}

function getRaidUiState(ownerId) {
  return raidsUiStateByUser.get(String(ownerId)) || { selectedToonId: null };
}

function setRaidUiState(ownerId, nextState) {
  raidsUiStateByUser.set(String(ownerId), nextState);
}

function padLabelRight(label, minChars, fillChar = ' ') {
  const target = Math.max(minChars, label.length);
  return `${label}${fillChar.repeat(Math.max(0, target - label.length))}`;
}

function truncateWithEllipsis(label, maxChars) {
  if (label.length <= maxChars) return label;
  if (maxChars <= 1) return label.slice(0, maxChars);
  return `${label.slice(0, maxChars - 1)}…`;
}

function allowedVisibleRaidCounts(ilevel) {
  return Number(ilevel ?? 0) >= 1700 ? [3, 4, 5] : [DEFAULT_VISIBLE_RAID_COUNT];
}

function getVisibleRaidCountForToon(toon) {
  const allowed = allowedVisibleRaidCounts(toon?.ilevel);
  const preferred = Number(getRaidDisplayPreference(toon?.id));
  return allowed.includes(preferred) ? preferred : allowed[0];
}

function supportsVariantToggle(activityName) {
  const base = baseActivityName(activityName);
  return base === 'serca' || base === 'horizon cathedral';
}

function formatToonFieldName(toon) {
  const ilevel = String(toon.ilevel ?? '');
  const reserved = 1 + ilevel.length;
  const maxNameChars = Math.max(8, RAIDS_FIELD_NAME_MAX_CHARS - reserved);
  const name = truncateWithEllipsis(String(toon.name), maxNameChars);
  return `${name} ${ilevel}`;
}

function raidsMessagePayloadFor(ownerId, username) {
  const view = buildActivitiesView(ownerId, username);
  if (!view.hasToons) {
    return {
      content: view.content,
      embeds: [],
      components: [],
    };
  }

  return {
    content: view.content || '',
    embeds: view.embeds,
    components: view.components,
  };
}

function buildRaidGoldReferenceEmbed(includeLowerActs = false) {
  const entries = RAID_GOLD_REFERENCE.filter((entry) =>
    includeLowerActs || !['Act 1', 'Act 2', 'Act 3'].includes(entry.name),
  );
  const fields = [];

  for (let i = 0; i < entries.length; i += 2) {
    const pair = entries.slice(i, i + 2);
    for (const entry of pair) {
      fields.push({
        name: entry.name,
        value: entry.rows
          .map((row) => {
            const parts = [`**${row.diff} ${row.ilvl}**`];
            if (row.normal !== '-') parts.push(`N ${row.normal}`);
            if (row.bound !== '-') parts.push(`B ${row.bound}`);
            return parts.join('  •  ');
          })
          .join('\n'),
        inline: true,
      });
    }
    fields.push({
      name: EMBED_SPACER,
      value: EMBED_SPACER,
      inline: true,
    });
  }

  return new EmbedBuilder()
    .setColor(0xF1C40F)
    .setTitle('Raid Gold Totals')
    .setDescription('Totals by difficulty. `N` = Normal gold, `B` = Bound gold.')
    .setFields(fields);
}

function buildRaidGoldReferenceComponents(ownerId, includeLowerActs = false) {
  return [
    new ActionRowBuilder().addComponents(
      new ButtonBuilder()
        .setCustomId(cid('raidgoldacts', ownerId, includeLowerActs ? 'hide' : 'show'))
        .setLabel(includeLowerActs ? 'Hide Act 1-3' : 'Show Act 1-3')
        .setStyle(ButtonStyle.Secondary),
    ),
  ];
}

async function refreshTrackedRaidsMessage(ownerId) {
  const tracked = latestRaidsMessageByUser.get(String(ownerId));
  if (!tracked) return false;

  try {
    const channel = await client.channels.fetch(tracked.channelId).catch(() => null);
    if (!channel?.isTextBased()) {
      forgetTrackedRaidsMessage(ownerId);
      return false;
    }

    const message = await channel.messages.fetch(tracked.messageId).catch(() => null);
    if (!message) {
      forgetTrackedRaidsMessage(ownerId);
      return false;
    }

    const payload = raidsMessagePayloadFor(ownerId, tracked.username);
    await message.edit(payload);
    return true;
  } catch (err) {
    console.error(`[raids] failed to refresh tracked message for user ${ownerId}`, err);
    return false;
  }
}

async function refreshTrackedRaidsMessages() {
  for (const [ownerId] of latestRaidsMessageByUser.entries()) {
    await refreshTrackedRaidsMessage(ownerId);
  }
}

function rememberTrackedRaidsMessage(ownerId, tracked) {
  const normalized = {
    guildId: tracked.guildId ?? null,
    channelId: String(tracked.channelId),
    messageId: String(tracked.messageId),
    username: String(tracked.username),
  };
  latestRaidsMessageByUser.set(String(ownerId), normalized);
  setTrackedRaidsMessage(ownerId, normalized);
  return normalized;
}

function forgetTrackedRaidsMessage(ownerId) {
  latestRaidsMessageByUser.delete(String(ownerId));
  clearTrackedRaidsMessage(ownerId);
}

function updateTrackedRaidsUsername(ownerId, username) {
  const tracked = latestRaidsMessageByUser.get(String(ownerId)) || getTrackedRaidsMessage(ownerId);
  if (!tracked) return false;
  rememberTrackedRaidsMessage(ownerId, {
    ...tracked,
    username,
  });
  return true;
}


async function transcribeAudio(filePath) {
  try {
    const { stdout } = await execFileAsync(TRANSCRIBE_CMD, [filePath], { timeout: 120000 });
    return (stdout || '').trim();
  } catch (err) {
    console.error('transcribe failed', err?.message || err);
    return '';
  }
}

async function synthTtsToFile(text, outputPath) {
  const tts = new EdgeTTS({
    voice: EDGE_VOICE,
    lang: 'en-US',
    outputFormat: 'audio-24khz-48kbitrate-mono-mp3',
  });
  await tts.ttsPromise(text.slice(0, 500), outputPath);
}

function makeVoiceReply(transcript) {
  const t = transcript.toLowerCase();
  if (t.includes('time')) {
    return `It is ${new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}.`;
  }
  if (t.includes('how are you')) return `I'm good and I can hear you now.`;
  return `I heard you say: ${transcript}`;
}

function setupVoiceListener(guildId) {
  const state = guildVoiceState.get(guildId);
  if (!state || state.listening) return;

  state.listening = true;
  const receiver = state.connection.receiver;

  receiver.speaking.on('start', (userId) => {
    if (userId === client.user?.id) return;

    const active = guildVoiceState.get(guildId);
    if (!active || active.recordingUserId === userId) return;
    active.recordingUserId = userId;

    const tmpBase = path.join(os.tmpdir(), `vc-${guildId}-${userId}-${Date.now()}`);
    const oggPath = `${tmpBase}.ogg`;
    const mp3Path = `${tmpBase}.mp3`;

    const opusStream = receiver.subscribe(userId, {
      end: {
        behavior: EndBehaviorType.AfterSilence,
        duration: 1200,
      },
    });

    const oggStream = new prism.opus.OggLogicalBitstream({
      opusHead: new prism.opus.OpusHead({
        channelCount: 2,
        sampleRate: 48000,
      }),
      pageSizeControl: {
        maxPackets: 10,
      },
    });

    const write = fs.createWriteStream(oggPath);
    opusStream.pipe(oggStream).pipe(write);

    write.on('finish', async () => {
      try {
        const transcript = await transcribeAudio(oggPath);
        if (!transcript) return;

        const reply = makeVoiceReply(transcript);
        await synthTtsToFile(reply, mp3Path);

        const resource = createAudioResource(fs.createReadStream(mp3Path), {
          inputType: StreamType.Arbitrary,
        });

        const current = guildVoiceState.get(guildId);
        current?.player?.play(resource);

        if (current?.textChannelId) {
          const ch = await client.channels.fetch(current.textChannelId).catch(() => null);
          if (ch?.isTextBased()) {
            await ch.send(`🎤 **Heard:** ${transcript}\n🔊 **Reply:** ${reply}`);
          }
        }
      } catch (e) {
        console.error('voice finish handler error', e);
      } finally {
        active.recordingUserId = null;
        fs.promises.unlink(oggPath).catch(() => {});
        fs.promises.unlink(mp3Path).catch(() => {});
      }
    });

    write.on('error', (err) => {
      console.error('voice write error', err);
      active.recordingUserId = null;
      fs.promises.unlink(oggPath).catch(() => {});
      fs.promises.unlink(mp3Path).catch(() => {});
    });
  });
}

async function enqueueGuildSpeech(guildId, textChannelId, voiceChannel, text) {
  const queue = getOrCreateGuildQueue(guildId);
  queue.textChannelId = textChannelId;
  queue.voiceChannelId = voiceChannel.id;

  if (!queue.connection || queue.connection.joinConfig.channelId !== voiceChannel.id) {
    if (queue.connection) {
      try { queue.connection.destroy(); } catch {}
    }
    queue.connection = joinVoiceChannel({
      channelId: voiceChannel.id,
      guildId,
      adapterCreator: voiceChannel.guild.voiceAdapterCreator,
      selfDeaf: false,
      selfMute: false,
    });

    if (!queue.player) {
      queue.player = createAudioPlayer();
      queue.player.on('error', (err) => console.error('audio player error', err));
      queue.player.on(AudioPlayerStatus.Idle, async () => {
        const q = getOrCreateGuildQueue(guildId);
        q.playing = false;
        if (q.items.length) {
          const next = q.items.shift();
          if (next) {
            await playGuildSpeech(guildId, next.text);
          }
        }
      });
    }

    queue.connection.subscribe(queue.player);
  }

  queue.items.push({ text });

  if (!queue.playing) {
    const next = queue.items.shift();
    if (next) await playGuildSpeech(guildId, next.text);
  }
}

async function playGuildSpeech(guildId, text) {
  const queue = getOrCreateGuildQueue(guildId);
  if (!queue.player) return;

  queue.playing = true;
  const tmpPath = path.join(os.tmpdir(), `edge-${guildId}-${Date.now()}.mp3`);

  try {
    await synthTtsToFile(text, tmpPath);
    const resource = createAudioResource(fs.createReadStream(tmpPath), {
      inputType: StreamType.Arbitrary,
    });
    queue.player.play(resource);
  } catch (err) {
    console.error('tts playback failed', err);
    queue.playing = false;
    if (queue.items.length) {
      const next = queue.items.shift();
      if (next) await playGuildSpeech(guildId, next.text);
    }
  } finally {
    setTimeout(() => {
      fs.promises.unlink(tmpPath).catch(() => {});
    }, 30_000);
  }
}

function upsertSetupSession(userId, data) {
  setupSessions.set(userId, {
    ...(setupSessions.get(userId) || {}),
    ...data,
    updatedAt: Date.now(),
  });
}

function clearSetupSession(userId) {
  setupSessions.delete(userId);
}

function msUntilNextWednesday3am() {
  const now = new Date();
  const next = new Date(now);
  const day = now.getDay(); // 0 Sun .. 3 Wed
  const daysUntilWed = (3 - day + 7) % 7;
  next.setDate(now.getDate() + daysUntilWed);
  next.setHours(3, 0, 0, 0);

  if (next <= now) {
    next.setDate(next.getDate() + 7);
  }

  return next.getTime() - now.getTime();
}

function scheduleWeeklyReset() {
  const delay = msUntilNextWednesday3am();
  setTimeout(() => {
    try {
      resetAllActivityChecks();
      refreshTrackedRaidsMessages().catch(console.error);
      console.log('[weekly reset] activity checks reset');
    } catch (err) {
      console.error('[weekly reset] failed', err);
    } finally {
      scheduleWeeklyReset();
    }
  }, delay);
}

function displayRaid(name) {
  return String(name)
    .replace(/^Kazeros:\s*/i, '')
    .replace(/^Act4:\s*Fortress of Destruction\s*/i, 'Act4: ')
    .replace(/^Act3:\s*/i, 'Act3: ')
    .trim();
}

function activityModeLabel(name) {
  const raw = String(name).trim();
  if (/\((nightmare)\)\s*$/i.test(raw)) return '(NM)';
  if (/\((normal|nm)\)\s*$/i.test(raw)) return '(N)';
  if (/\((hard|hm)\)\s*$/i.test(raw)) return '(H)';
  return '';
}

function compactButtonModeLabel(name) {
  const raw = String(name).trim();
  if (/\((nightmare)\)\s*$/i.test(raw)) return 'NM';
  if (/\((normal|nm)\)\s*$/i.test(raw)) return 'N';
  if (/\((hard|hm)\)\s*$/i.test(raw)) return 'H';
  return '';
}

function displayRaidCompact(name) {
  const base = baseActivityName(name);
  const mode = activityModeLabel(name);

  if (base.includes('serca')) return `SC${mode}`;
  if (base.includes('horizon cathedral')) {
    const raw = String(name);
    const stageMatch = raw.match(/stage\s*([123])/i);
    const stage = stageMatch?.[1] || '';
    return `HC${stage}${mode}`;
  }
  if (base.includes('final act') || base.includes('kazeros')) return `FA${mode}`;
  if (base.includes('armoche') || base.includes('act4')) return `A4${mode}`;
  if (base.includes('mordum') || base.includes('act3')) return `A3${mode}`;
  if (base.includes('brel') || base.includes('act2')) return `A2${mode}`;

  const compactBase = String(name)
    .replace(/\s*\((hm|hard|nm|nightmare|normal)\)\s*$/i, '')
    .trim();

  const condensed = compactBase
    .split(/\s+/)
    .map((part) => part[0] || '')
    .join('')
    .slice(0, 4);

  return `${condensed || compactBase.slice(0, 4)}${mode}`;
}

function displayRaidButtonCompact(name) {
  const base = baseActivityName(name);
  const mode = compactButtonModeLabel(name);

  if (base.includes('horizon cathedral')) {
    const raw = String(name);
    const stageMatch = raw.match(/stage\s*([123])/i);
    const stage = stageMatch?.[1] || '';
    return `HC${stage}${mode}`;
  }
  if (base.includes('final act') || base.includes('kazeros')) return `FA${mode}`;
  if (base.includes('armoche') || base.includes('act4')) return `A4${mode}`;
  if (base.includes('mordum') || base.includes('act3')) return `A3${mode}`;
  if (base.includes('brel') || base.includes('act2')) return `A2${mode}`;
  return displayRaidCompact(name).slice(0, 10);
}

function formatRaidsLeftLine(toon, incompleteActs) {
  const raids = incompleteActs.map((a) => displayRaid(a.name)).join(' / ');
  return `${toon.name} (${toon.ilevel}) - ${raids}`;
}

function buildRaidsLeftMessage(ownerId) {
  const toons = [...getToons(ownerId)]
    .sort((a, b) => (b.ilevel ?? 0) - (a.ilevel ?? 0))
    .slice(0, 6);

  const lines = toons
    .map((toon) => {
      const eligibleAll = uniqueActivitiesByName(eligibleActivitiesForToon(toon.id, toon.ilevel));
      const eligibleBase = pickActivitiesForDisplay(toon.id, eligibleAll, getVisibleRaidCountForToon(toon));
      const incompleteActs = eligibleBase.filter((a) => !a.checked);

      if (!incompleteActs.length) return null;
      return formatRaidsLeftLine(toon, incompleteActs);
    })
    .filter(Boolean);

  if (!lines.length) {
    return 'Raids Left: none';
  }

  return `Raids Left:\n${lines.join('\n')}`;
}


function pickActivitiesForDisplay(toonId, activities, n = 3) {
  const groups = new Map();
  for (const activity of activities) {
    const base = baseActivityName(activity.name);
    if (!groups.has(base)) groups.set(base, []);
    groups.get(base).push(activity);
  }

  const selected = [];
  for (const [base, variants] of groups.entries()) {
    variants.sort((a, b) => {
      if (Number(!!b.checked) !== Number(!!a.checked)) return Number(!!b.checked) - Number(!!a.checked);
      return (b.min_ilevel ?? 0) - (a.min_ilevel ?? 0);
    });

    const prefId = getActivityModePreference(toonId, base);
    const preferred = variants.find(v => v.id === prefId) || variants.find(v => !!v.checked) || variants[0];
    selected.push(preferred);
  }

  return topNActivities(selected, n);
}


function hasMultipleEligibleVariants(activities, activityName, toonIlevel = null) {
  const base = baseActivityName(activityName);
  if (!supportsVariantToggle(base)) return false;
  const variants = activities
    .filter(a => baseActivityName(a.name) === base)
    .filter(a => toonIlevel == null || (a.min_ilevel ?? 0) <= toonIlevel);
  return variants.length > 1;
}

function cycleActivityVariant(toonId, activities, currentActivityId, toonIlevel = null) {
  const current = activities.find(a => String(a.id) === String(currentActivityId));
  if (!current) return null;
  const base = baseActivityName(current.name);
  const variants = activities
    .filter(a => baseActivityName(a.name) === base)
    .filter(a => toonIlevel == null || (a.min_ilevel ?? 0) <= toonIlevel)
    .sort((a, b) => (a.min_ilevel ?? 0) - (b.min_ilevel ?? 0));
  if (variants.length <= 1) return null;
  const idx = variants.findIndex(a => String(a.id) === String(currentActivityId));
  const currentIndex = idx === -1 ? 0 : idx;
  const next = variants[(currentIndex + 1) % variants.length];
  setActivityModePreference(toonId, base, next.id);
  return next;
}

function buildActivitiesView(ownerId, username) {
  const toons = getToons(ownerId);
  const theme = getUserTheme(ownerId) || 'gold';
  const activeTheme = THEMES[theme] || THEMES.gold;

  if (!toons.length) {
    return {
      content: 'No toons yet. Run `/toonsetup` first.',
      embeds: [],
      components: [],
      hasToons: false,
    };
  }

  const ansiRaidColor = (_name) => activeTheme.raidAnsi;
  const ansiCheckbox = (checked) => checked ? '✅' : '⬜';

  const toonStates = toons.map((toon) => {
    const eligibleAll = uniqueActivitiesByName(eligibleActivitiesForToon(toon.id, toon.ilevel));
    const visibleRaidCount = getVisibleRaidCountForToon(toon);
    const eligibleBase = pickActivitiesForDisplay(toon.id, eligibleAll, visibleRaidCount);
    const eligibleForToggle = orderByCompletionForDisplay(eligibleBase);
    const completionCount = eligibleBase.filter(a => !!a.checked).length;
    const hasIncomplete = eligibleBase.length > 0 && completionCount < eligibleBase.length;

    return {
      toon,
      eligibleAll,
      eligibleBase,
      eligibleForToggle,
      completionCount,
      hasIncomplete,
      visibleRaidCount,
    };
  });

  const orderedToonStates = [...toonStates].sort(
    (a, b) => (b.toon.ilevel ?? 0) - (a.toon.ilevel ?? 0),
  );

  const uiState = getRaidUiState(ownerId);
  let selectedToonId = uiState.selectedToonId;

  if (!selectedToonId || !orderedToonStates.some(t => String(t.toon.id) === String(selectedToonId))) {
    const defaultToon = orderedToonStates.find(t => t.hasIncomplete) || orderedToonStates[0];
    selectedToonId = defaultToon ? String(defaultToon.toon.id) : null;
    setRaidUiState(ownerId, { selectedToonId });
  }

  const focusedState =
    orderedToonStates.find(t => String(t.toon.id) === String(selectedToonId)) ||
    orderedToonStates[0] ||
    null;

  const rowRaidSlots = Math.max(
    DEFAULT_VISIBLE_RAID_COUNT,
    Math.min(MAX_RAID_DISPLAY_SLOTS, Math.max(...orderedToonStates.map((state) => state.visibleRaidCount))),
  );
  const useWideCards = rowRaidSlots >= 4;
  const raidRowColumns = useWideCards ? RAIDS_WIDE_ROW_COLUMNS : RAIDS_ROW_COLUMNS;
  const raidLabelMinChars = Math.max(
    RAIDS_FIELD_VALUE_MIN_CHARS,
    ...orderedToonStates.flatMap((state) =>
      state.eligibleBase.map((activity) => displayRaidCompact(activity.name).length),
    ),
  );

  const wideRows = orderedToonStates.map((state) => {
    const raidCells = Array.from({ length: rowRaidSlots }, (_, i) => {
      const a = state.eligibleBase[i];
      if (!a) {
        const emptyLabel = useWideCards ? '—' : padLabelRight('—', raidLabelMinChars + 2, EMBED_SPACER);
        return `\u001b[2;37m${emptyLabel}\u001b[0m`;
      }
      const compactLabel = useWideCards
        ? displayRaidCompact(a.name)
        : padLabelRight(displayRaidCompact(a.name), raidLabelMinChars, EMBED_SPACER);
      return `${ansiCheckbox(a.checked)} ${ansiRaidColor(a.name)}${compactLabel}\u001b[0m`;
    });
    const fieldName = formatToonFieldName(state.toon);

    return {
      name: fieldName,
      row: raidCells.join(useWideCards ? ' ' : '  '),
    };
  });

  const toonCards = wideRows.map((row) => {
    if (useWideCards) {
      return {
        name: row.name,
        value: `\`\`\`ansi\n${row.row}\n\`\`\``,
        inline: false,
      };
    }

    return {
      name: padLabelRight(row.name, RAIDS_FIELD_NAME_MIN_CHARS, EMBED_SPACER),
      value: `\`\`\`ansi\n${row.row}\n\`\`\``,
      inline: true,
    };
  });

  const remainder = toonCards.length % raidRowColumns;
  if (!useWideCards && remainder !== 0) {
    const fillersNeeded = raidRowColumns - remainder;
    for (let i = 0; i < fillersNeeded; i += 1) {
      toonCards.push({
        name: EMBED_SPACER,
        value: EMBED_SPACER,
        inline: true,
      });
    }
  }

  const embed = new EmbedBuilder()
    .setColor(activeTheme.embedColor)
    .setTitle(`Activities — ${toons.length} toons for ${username}`)
    .setFields(toonCards);

  if (focusedState) {
    embed.setDescription(`## Selected Toon: ${focusedState.toon.name}`);
  }
  const components = [];

  if (focusedState) {
    const currentIndex = orderedToonStates.findIndex(t => String(t.toon.id) === String(focusedState.toon.id));
    const prevIndex = currentIndex <= 0 ? orderedToonStates.length - 1 : currentIndex - 1;
    const nextIndex = currentIndex >= orderedToonStates.length - 1 ? 0 : currentIndex + 1;
    const modeActs = focusedState.eligibleBase.filter((a) =>
      hasMultipleEligibleVariants(focusedState.eligibleAll, a.name, focusedState.toon.ilevel),
    );

    const nextIncompleteState = (() => {
      for (let offset = 1; offset <= orderedToonStates.length; offset += 1) {
        const idx = (currentIndex + offset) % orderedToonStates.length;
        if (orderedToonStates[idx]?.hasIncomplete) return orderedToonStates[idx];
      }
      return null;
    })();

    components.push(
  	new ActionRowBuilder().addComponents(
    	  new ButtonBuilder()
      		.setCustomId(cid('toonnav', ownerId, 'prev', orderedToonStates[prevIndex].toon.id))
      		.setLabel('◀')
      		.setStyle(ButtonStyle.Secondary),
    	  new ButtonBuilder()
      		.setCustomId(
        	  cid('toonnav', ownerId, 'nextIncomplete', nextIncompleteState ? nextIncompleteState.toon.id : focusedState.toon.id)
      		)
      		.setLabel('★')
      		.setStyle(ButtonStyle.Primary)
      		.setDisabled(!orderedToonStates.some(t => t.hasIncomplete)),
    	  new ButtonBuilder()
      		.setCustomId(cid('toonnav', ownerId, 'next', orderedToonStates[nextIndex].toon.id))
      		.setLabel('▶')
      		.setStyle(ButtonStyle.Secondary),
        new ButtonBuilder()
          .setCustomId(cid('raidgold', ownerId))
          .setLabel('Gold')
          .setStyle(ButtonStyle.Secondary),
      ),
    );

    const raidCountChoices = allowedVisibleRaidCounts(focusedState.toon.ilevel);
    const countButtons = raidCountChoices.map((count) =>
      new ButtonBuilder()
        .setCustomId(cid('raidcount', ownerId, focusedState.toon.id, count))
        .setLabel(`${count} raids`)
        .setStyle(
          Number(focusedState.visibleRaidCount) === Number(count)
            ? ButtonStyle.Primary
            : ButtonStyle.Secondary,
        ),
    );
    const modeButtons = modeActs.map((a) =>
      new ButtonBuilder()
        .setCustomId(cid('actmode', ownerId, focusedState.toon.id, a.id))
        .setLabel(displayRaidButtonCompact(a.name))
        .setStyle(ButtonStyle.Primary),
    );

    if (countButtons.length && countButtons.length + modeButtons.length <= 5) {
      components.push(
        new ActionRowBuilder().addComponents(...countButtons, ...modeButtons),
      );
    } else if (countButtons.length) {
      components.push(new ActionRowBuilder().addComponents(...countButtons));
    }

  const toggleActs = focusedState.eligibleBase.slice(0, 5);

  if (toggleActs.length) {
    const toggleButtons = toggleActs.map((a) =>
      new ButtonBuilder()
        .setCustomId(cid('actbtn', ownerId, focusedState.toon.id, a.id, a.checked ? 0 : 1))
        .setLabel(`${a.checked ? '✅' : '⬜'} ${displayRaidButtonCompact(a.name)}`)
        .setStyle(a.checked ? ButtonStyle.Success : ButtonStyle.Secondary),
    );

    components.push(new ActionRowBuilder().addComponents(toggleButtons));
  }

  if (modeButtons.length && countButtons.length + modeButtons.length > 5) {
    components.push(new ActionRowBuilder().addComponents(...modeButtons));
  }

  const jumpOptions = orderedToonStates.slice(0, 24).map((state) => ({
    label: `${state.toon.name} (${state.toon.ilevel})`.slice(0, 100),
    description: `${state.completionCount}/${state.eligibleBase.length || 0} complete${state.hasIncomplete ? ' • incomplete' : ''}`.slice(0, 100),
    value: String(state.toon.id),
    default: String(state.toon.id) === String(focusedState.toon.id),
  }));

  if (jumpOptions.length) {
    const jumpSelect = new StringSelectMenuBuilder()
      .setCustomId(cid('toonsel', ownerId))
      .setPlaceholder('Jump to a toon')
      .setMinValues(1)
      .setMaxValues(1)
      .addOptions(jumpOptions);

    components.push(new ActionRowBuilder().addComponents(jumpSelect));
  }
  }

  return {
    content: '',
    embeds: [embed],
    components,
    hasToons: true,
  };
}



function baseActivityName(name) {
  return name
    .normalize('NFKC')
    .toLowerCase()
    // normalize punctuation variants
    .replace(/[：]/g, ':')
    .replace(/[’‘]/g, "'")
    .replace(/[–—]/g, '-')
    // strip known mode suffixes
    .replace(/\s*\((hm|hard|nm|nightmare|normal)\)\s*$/i, '')
    .replace(/\s*stage\s*[123]\s*$/i, '')
    // collapse whitespace
    .replace(/\s+/g, ' ')
    .trim();
}

function activityPriority(activityName) {
  const base = baseActivityName(activityName);
  if (base.includes('horizon cathedral')) return 0;
  if (base.includes('serca')) return 1;
  if (base.includes('final act') || base.includes('kazeros')) return 2;
  if (base.includes('armoche') || base.includes('act4')) return 3;
  if (base.includes('mordum') || base.includes('act3')) return 4;
  if (base.includes('brel') || base.includes('act2')) return 5;
  if (base.includes('echidna')) return 6;
  if (base.includes('thaemine')) return 7;
  if (base.includes('ivory') || base.includes('voldis')) return 8;
  if (base.includes('akkan')) return 9;
  return 9999;
}

function topNActivities(activities, n = 3) {
  return [...activities]
    .sort((a, b) => {
      const pa = activityPriority(a.name);
      const pb = activityPriority(b.name);
      if (pa !== pb) return pa - pb; // lower index = higher priority
      // tie-break: higher min ilevel first, then name
      if ((b.min_ilevel ?? 0) !== (a.min_ilevel ?? 0)) return (b.min_ilevel ?? 0) - (a.min_ilevel ?? 0);
      return a.name.localeCompare(b.name);
    })
    .slice(0, n);
}

function orderByCompletionForDisplay(activities) {
  const allChecked = activities.length > 0 && activities.every(a => !!a.checked);
  if (allChecked) return activities;

  const incomplete = activities.filter(a => !a.checked);
  const complete = activities.filter(a => !!a.checked);
  return [...incomplete, ...complete];
}

function uniqueActivitiesByName(activities) {
  const seen = new Set();
  const out = [];

  for (const activity of activities) {
    const key = String(activity.name).trim().toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(activity);
  }

  return out;
}

client.once(Events.ClientReady, () => {
  console.log(`Logged in as ${client.user.tag}`);
  addOrUpdateActivity('Horizon Cathedral Stage 1', 1700);
  addOrUpdateActivity('Horizon Cathedral Stage 2', 1720);
  addOrUpdateActivity('Horizon Cathedral Stage 3', 1750);
  scheduleWeeklyReset();
  msUntilNextWednesday3am();
  refreshTrackedRaidsMessages().catch(err => {
    console.error('[raids] startup refresh failed', err);
  });
});




client.on(Events.InteractionCreate, async interaction => {
  try {
    // Autocomplete handlers
    if (interaction.isAutocomplete()) {
      const uid = interaction.user.id;

      if (interaction.commandName === 'toondel' || interaction.commandName === 'toonedit') {
        const focused = interaction.options.getFocused()?.toLowerCase?.() || '';
        const choices = getToons(uid)
          .map(t => t.name)
          .filter(n => n.toLowerCase().includes(focused))
          .slice(0, 25)
          .map(n => ({ name: n, value: n }));

        await interaction.respond(choices);
        return;
      }

      if (interaction.commandName === 'delraid') {
        const focused = interaction.options.getFocused()?.toLowerCase?.() || '';
        const choices = listActivities()
          .map(a => a.name)
          .filter(n => n.toLowerCase().includes(focused))
          .slice(0, 25)
          .map(n => ({ name: n, value: n }));

        await interaction.respond(choices);
        return;
      }

    }

    // Slash commands
    if (interaction.isChatInputCommand()) {
      const uid = interaction.user.id;
      console.log(`[cmd] /${interaction.commandName} by ${uid} in guild=${interaction.guildId} channel=${interaction.channelId}`);
      if (!['theme', 'raids'].includes(interaction.commandName)) ensureUser(uid);

      if (interaction.commandName === 'toonsetup') {
        const dm = await interaction.user.createDM();
        setupSessions.set(uid, {
          channelId: dm.id,
          startedAt: Date.now(),
          step: 'count',
        });

        await dm.send('Toon setup started. How many toons? Send a number 1-24.');
        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          content: 'Setup started in DM. Check your private messages.',
        });
        return;
      }

      if (interaction.commandName === 'toons') {
        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          content: fmtToons(uid),
        });
        return;
      }

      // Support / diagnostics commands (priority 4). Disabled by default; the
      // command set isn't even registered unless FLAG_DIAGNOSTICS_ENABLED=true,
      // and these handlers refuse if the flag is somehow off.
      if (['botinfo', 'diag', 'exportmydata'].includes(interaction.commandName)) {
        if (!config.flags.DIAGNOSTICS_ENABLED) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Diagnostics are disabled.' });
          return;
        }
        const dbPath = path.resolve(DB_FILE);

        if (interaction.commandName === 'exportmydata') {
          const data = exportUserData(dbPath, uid);
          const file = new AttachmentBuilder(Buffer.from(JSON.stringify(data, null, 2), 'utf8'), {
            name: `lostark-export-${uid}.json`,
          });
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: `Here is everything this bot stores about you (${data.toons.length} toon(s)).`,
            files: [file],
          });
          return;
        }

        // botinfo + diag are admin-only.
        if (!adminIds.has(uid)) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Admin only.' });
          return;
        }

        if (interaction.commandName === 'botinfo') {
          const health = healthSnapshot(dbPath);
          const lines = [
            `**Lost Ark bot** · profile \`${config.profile}\` · UI v${CUSTOM_ID_VERSION}`,
            `uptime: ${Math.floor(process.uptime())}s · node ${process.version}`,
            `db: \`${health.dbPath}\` — ${health.sizeBytes} bytes (wal ${health.walBytes})`,
            `schema: ${health.schemaVersion ?? 'baseline (unmigrated)'} · integrity: ${health.integrity}`,
            'rows: ' + Object.entries(health.counts).map(([k, v]) => `${k}=${v ?? '-'}`).join(' '),
            'flags: ' + Object.entries(config.flags).map(([k, v]) => `${k}=${v}`).join(' '),
          ];
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: lines.join('\n') });
          return;
        }

        if (interaction.commandName === 'diag') {
          const target = interaction.options.getString('user', true).trim();
          const data = exportUserData(dbPath, target);
          const file = new AttachmentBuilder(Buffer.from(JSON.stringify(data, null, 2), 'utf8'), {
            name: `lostark-diag-${target}.json`,
          });
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: `Export for user \`${target}\`: ${data.toons.length} toon(s).`,
            files: [file],
          });
          return;
        }
      }

      if (interaction.commandName === 'toonadd') {
        const name = interaction.options.getString('name', true).trim();
        const ilevel = interaction.options.getInteger('ilevel', true);

        if (!name) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Toon name is required.' });
          return;
        }
        if (ilevel < 1 || ilevel > 9999) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'iLevel must be between 1 and 9999.' });
          return;
        }

        // Toon-limit abstraction (priority 7). With FLAG_TOON_LIMIT_ENFORCED off
        // (default), effectiveMaxToons() is Infinity, so this always allows and
        // current behavior is unchanged. When enabled it caps adds (never deletes).
        const plan = await entitlements.getPlan(uid);
        const limit = effectiveMaxToons(plan, config);
        const decision = addToonDecision(getToons(uid).length, limit, plan.name);
        if (!decision.allowed) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: decision.reason });
          return;
        }

        try {
          addToon(uid, name, ilevel);
        } catch (e) {
          if (String(e?.message || '').includes('UNIQUE constraint failed')) {
            await interaction.reply({ flags: MessageFlags.Ephemeral, content: `Toon already exists: ${name}` });
            return;
          }
          throw e;
        }

        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          content: `Added toon: ${name} (${ilevel})\n\n${fmtToons(uid)}`,
        });
        updateTrackedRaidsUsername(uid, interaction.user.username);
        refreshTrackedRaidsMessages().catch(err => {
          console.error('[toonadd] refresh tracked raids failed after add', err);
        });
        return;
      }

      if (interaction.commandName === 'toondel') {
        const name = interaction.options.getString('name', true).trim();
        const res = removeToonByName(uid, name);

        if (!res.changes) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: `Toon not found: ${name}` });
          return;
        }

        const state = getRaidUiState(uid);
        if (state.selectedToonId && res.toon?.id === state.selectedToonId) {
          setRaidUiState(uid, { selectedToonId: null });
        }

        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          content: `Removed toon: ${res.toon?.name || name}\n\n${fmtToons(uid)}`,
        });
        updateTrackedRaidsUsername(uid, interaction.user.username);
        refreshTrackedRaidsMessages().catch(err => {
          console.error('[toondel] refresh tracked raids failed after delete', err);
        });
        return;
      }

      if (interaction.commandName === 'toonedit') {
        const toonName = interaction.options.getString('toon', true);
        const field = interaction.options.getString('field', true);
        const value = interaction.options.getString('value', true);

        const toon = getToonByName(uid, toonName);
        if (!toon) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: `Toon not found: ${toonName}`,
          });
          return;
        }

        if (field === 'name') {
          const nextName = value.trim();
          updateToonName(uid, toon.id, nextName);
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: `Updated toon name to ${nextName}`,
          });
          updateTrackedRaidsUsername(uid, interaction.user.username);
          refreshTrackedRaidsMessages().catch(err => {
            console.error('[toonedit] refresh tracked raids failed after name update', err);
          });
          return;
        }

        const rawIlevel = value.trim();
        if (!/^\d+(?:\.\d{1,2})?$/.test(rawIlevel)) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'iLevel must be a positive number with up to 2 decimal places.',
          });
          return;
        }

        const ilevel = Number(rawIlevel);
        if (!Number.isFinite(ilevel) || ilevel < 1) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'iLevel must be a positive number with up to 2 decimal places.',
          });
          return;
        }

        updateToonIlevel(uid, toon.id, ilevel);
        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          content: `Updated ${toon.name} iLevel to ${ilevel}`,
        });
        updateTrackedRaidsUsername(uid, interaction.user.username);
        refreshTrackedRaidsMessages().catch(err => {
          console.error('[toonedit] refresh tracked raids failed after ilevel update', err);
        });
        return;
      }

      if (interaction.commandName === 'addraid') {
        if (!adminIds.has(uid)) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Admin only.' });
          return;
        }

        const name = interaction.options.getString('name', true).trim();
        const minIlevel = interaction.options.getInteger('min_ilevel', true);
        addOrUpdateActivity(name, minIlevel);

        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          content: `Saved activity: ${name} (min ${minIlevel})`,
        });
        return;
      }

      if (interaction.commandName === 'activitylist') {
        if (!adminIds.has(uid)) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Admin only.' });
          return;
        }

        const acts = listActivities();
        if (!acts.length) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'No activities configured.' });
          return;
        }

        const lines = acts.map(a => `- ${a.name} (min ${a.min_ilevel})`);
        await interaction.reply({ flags: MessageFlags.Ephemeral, content: lines.join('\n').slice(0, 1900) });
        return;
      }

      if (interaction.commandName === 'delraid') {
        if (!adminIds.has(uid)) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Admin only.' });
          return;
        }

        const name = interaction.options.getString('name', true).trim();
        const res = deactivateActivity(name);

        if (!res.changes) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: `No activity found named: ${name}` });
          return;
        }

        await interaction.reply({ flags: MessageFlags.Ephemeral, content: `Deactivated activity: ${name}` });
        return;
      }
      if (interaction.commandName === 'editraid') {
        if (!adminIds.has(uid)) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Admin only.' });
          return;
        }

        const oldName = interaction.options.getString('old_name', true).trim();
        const newName = interaction.options.getString('new_name');
        const minIlevel = interaction.options.getInteger('min_ilevel');

        if (!newName && minIlevel == null) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'Provide `new_name`, `min_ilevel`, or both.',
          });
          return;
        }

        if (newName) renameActivity(oldName, newName.trim());
        if (minIlevel != null) setActivityMinIlevel(newName?.trim() || oldName, minIlevel);

        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          content: `Updated activity: ${oldName}`,
        });
        return;
      }

      if (interaction.commandName === 'theme') {
        ensureUser(uid);
        const rawStyle = interaction.options.data?.find?.(o => o.name === 'style' || o.name === 'name')?.value;
        const style = String(rawStyle || '').trim().toLowerCase();

        if (!THEMES[style]) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'Unknown theme. Try one of: gold, pink, teal, blue, slate, red, green, orange, silver, white.',
          });
          return;
        }

        setUserTheme(uid, style);
        console.log('[theme]', { uid, style });

        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          content: `Theme set to **${style}**. Available: gold, pink, teal, blue, slate, red, green, orange, silver, white.`,
        });

        refreshTrackedRaidsMessages().catch(err => {
          console.error('[theme] refresh tracked raids failed', err);
        });
        return;
      }

      if (interaction.commandName === 'raids') {
        ensureUser(uid);

        const tracked = latestRaidsMessageByUser.get(String(uid)) || getTrackedRaidsMessage(uid);
        if (tracked) {
          rememberTrackedRaidsMessage(uid, {
            ...tracked,
            username: interaction.user.username,
          });

          const refreshed = await refreshTrackedRaidsMessage(uid);
          if (refreshed) {
            await interaction.reply({
              flags: MessageFlags.Ephemeral,
              content: 'Refreshed your live /raids view.',
            });
            return;
          }
        }

        const view = buildActivitiesView(uid, interaction.user.username);

        if (!view.hasToons) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: view.content,
            embeds: [],
            components: [],
          });
          return;
        }

        await interaction.reply({
          content: view.content,
          embeds: view.embeds,
          components: view.components,
        });

        const sent = await interaction.fetchReply().catch(() => null);
        if (sent) {
          rememberTrackedRaidsMessage(uid, {
            guildId: interaction.guildId,
            channelId: interaction.channelId,
            messageId: sent.id,
            username: interaction.user.username,
          });
        }

        return;
      }

  if (interaction.commandName === 'raidsleft') {
  await interaction.reply({
    content: buildRaidsLeftMessage(uid),
    flags: MessageFlags.Ephemeral,
  });
  return;
}

      if (interaction.commandName === 'resetraids') {
        resetAllActivityChecks();
        raidsUiStateByUser.delete(uid);
        await refreshTrackedRaidsMessages();
        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          content: 'All raid checkmarks reset.',
        });
        return;
      }

      if (interaction.commandName === 'joinvc') {
        if (!VOICE_CHANNEL_ENABLED) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'Voice channel mode is disabled.',
          });
          return;
        }

        const memberVoice = interaction.member?.voice?.channel;
        if (!memberVoice) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'Join a voice channel first.',
          });
          return;
        }

        if (voiceChannelAllowlist.size && !voiceChannelAllowlist.has(memberVoice.id)) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'That voice channel is not allowed.',
          });
          return;
        }

        const guildId = interaction.guildId;
        const existing = guildVoiceState.get(guildId);
        if (existing?.connection) {
          try { existing.connection.destroy(); } catch {}
        }

        const connection = joinVoiceChannel({
          channelId: memberVoice.id,
          guildId,
          adapterCreator: interaction.guild.voiceAdapterCreator,
          selfDeaf: false,
          selfMute: false,
        });

        const player = createAudioPlayer();
        connection.subscribe(player);

        guildVoiceState.set(guildId, {
          connection,
          player,
          textChannelId: interaction.channelId,
          listening: false,
          recordingUserId: null,
        });

        setupVoiceListener(guildId);

        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          content: `Joined **${memberVoice.name}** and listening.`,
        });
        return;
      }

      if (interaction.commandName === 'leavevc') {
        const guildId = interaction.guildId;
        const state = guildVoiceState.get(guildId);
        if (!state?.connection) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'Not connected to a voice channel.',
          });
          return;
        }

        try { state.connection.destroy(); } catch {}
        guildVoiceState.delete(guildId);

        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          content: 'Left the voice channel.',
        });
        return;
      }

      if (interaction.commandName === 'sayvc') {
        const memberVoice = interaction.member?.voice?.channel;
        if (!memberVoice) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'Join a voice channel first.',
          });
          return;
        }

        const text = interaction.options.getString('text', true).trim();
        await enqueueGuildSpeech(interaction.guildId, interaction.channelId, memberVoice, text);
        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          content: 'Queued TTS.',
        });
        return;
      }
    }

    if (interaction.isStringSelectMenu()) {
      // Decode once; legacy + versioned ids yield the same {kind, owner}.
      const { kind, owner: ownerId } = decodeCustomId(interaction.customId);

      if (kind === 'toonsel') {
        if (interaction.user.id !== ownerId) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'Not your tracker controls.',
          });
          return;
        }

        const selectedToonId = interaction.values?.[0] || null;
        setRaidUiState(ownerId, { selectedToonId });

        const view = buildActivitiesView(ownerId, interaction.user.username);
        await interaction.update({
          content: view.content,
          embeds: view.embeds,
          components: view.components,
        });

        rememberTrackedRaidsMessage(ownerId, {
          guildId: interaction.guildId,
          channelId: interaction.channelId,
          messageId: interaction.message.id,
          username: interaction.user.username,
        });
        return;
      }

      if (kind === 'actsel') {
        if (interaction.user.id !== ownerId) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'Not your tracker controls.',
          });
          return;
        }

        const [payload] = interaction.values;
        const [kind2, payloadOwnerId, toonId, activityId, next] = payload.split(':');
        if (kind2 !== 'act' || payloadOwnerId !== ownerId) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'Malformed toggle payload.',
          });
          return;
        }

        const shouldCheck = next === '1';
        setActivityCheck(Number(toonId), Number(activityId), shouldCheck);
        setRaidUiState(ownerId, { selectedToonId: toonId });

        const view = buildActivitiesView(ownerId, interaction.user.username);
        await interaction.update({
          content: view.content,
          embeds: view.embeds,
          components: view.components,
        });

        rememberTrackedRaidsMessage(ownerId, {
          guildId: interaction.guildId,
          channelId: interaction.channelId,
          messageId: interaction.message.id,
          username: interaction.user.username,
        });
        return;
      }
    }

    if (interaction.isButton()) {
      // Decode once; legacy + versioned ids yield the same {kind, owner, args}.
      const { kind, owner: ownerId, args } = decodeCustomId(interaction.customId);

      if (kind === 'toonnav') {
        const targetToonId = args[1];

        if (interaction.user.id !== ownerId) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'Not your tracker controls.',
          });
          return;
        }

        setRaidUiState(ownerId, { selectedToonId: targetToonId });

        const view = buildActivitiesView(ownerId, interaction.user.username);
        await interaction.update({
          content: view.content,
          embeds: view.embeds,
          components: view.components,
        });

        rememberTrackedRaidsMessage(ownerId, {
          guildId: interaction.guildId,
          channelId: interaction.channelId,
          messageId: interaction.message.id,
          username: interaction.user.username,
        });
        return;
      }

      if (kind === 'actmode') {
        const [toonId, activityId] = args;
        if (interaction.user.id !== ownerId) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Not your tracker controls.' });
          return;
        }

        const toon = getToons(ownerId).find(t => String(t.id) === String(toonId));
        if (!toon) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Toon not found.' });
          return;
        }

        const eligibleAll = uniqueActivitiesByName(eligibleActivitiesForToon(toon.id, toon.ilevel));
        cycleActivityVariant(Number(toonId), eligibleAll, Number(activityId), toon.ilevel);

        const view = buildActivitiesView(ownerId, interaction.user.username);
        await interaction.update({ content: view.content, embeds: view.embeds, components: view.components });
        rememberTrackedRaidsMessage(ownerId, { guildId: interaction.guildId, channelId: interaction.channelId, messageId: interaction.message.id, username: interaction.user.username });
        return;
      }

      if (kind === 'raidgold') {
        if (interaction.user.id !== ownerId) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Not your tracker controls.' });
          return;
        }

        await interaction.reply({
          flags: MessageFlags.Ephemeral,
          embeds: [buildRaidGoldReferenceEmbed(false)],
          components: buildRaidGoldReferenceComponents(ownerId, false),
        });
        return;
      }

      if (kind === 'raidgoldacts') {
        const mode = args[0];
        if (interaction.user.id !== ownerId) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Not your tracker controls.' });
          return;
        }

        const includeLowerActs = mode === 'show';
        await interaction.update({
          embeds: [buildRaidGoldReferenceEmbed(includeLowerActs)],
          components: buildRaidGoldReferenceComponents(ownerId, includeLowerActs),
        });
        return;
      }

      if (kind === 'raidcount') {
        const [toonId, countText] = args;
        if (interaction.user.id !== ownerId) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Not your tracker controls.' });
          return;
        }

        const toon = getToons(ownerId).find(t => String(t.id) === String(toonId));
        if (!toon) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'Toon not found.' });
          return;
        }

        const requestedCount = Number(countText);
        const allowedCounts = allowedVisibleRaidCounts(toon.ilevel);
        if (!allowedCounts.includes(requestedCount)) {
          await interaction.reply({ flags: MessageFlags.Ephemeral, content: 'That raid count is not available for this toon.' });
          return;
        }

        setRaidDisplayPreference(Number(toonId), requestedCount);
        setRaidUiState(ownerId, { selectedToonId: toonId });

        const view = buildActivitiesView(ownerId, interaction.user.username);
        await interaction.update({ content: view.content, embeds: view.embeds, components: view.components });
        rememberTrackedRaidsMessage(ownerId, { guildId: interaction.guildId, channelId: interaction.channelId, messageId: interaction.message.id, username: interaction.user.username });
        return;
      }

      if (kind === 'actbtn' || kind === 'act') {
        const [toonId, activityId, next] = args;

        if (interaction.user.id !== ownerId) {
          await interaction.reply({
            flags: MessageFlags.Ephemeral,
            content: 'Not your tracker controls.',
          });
          return;
        }

        const shouldCheck = next === '1';
        setActivityCheck(Number(toonId), Number(activityId), shouldCheck);

        const updatedStates = getToons(ownerId).map((toon) => {
          const eligibleAll = uniqueActivitiesByName(eligibleActivitiesForToon(toon.id, toon.ilevel));
          const eligibleBase = pickActivitiesForDisplay(toon.id, eligibleAll, getVisibleRaidCountForToon(toon));
          const completionCount = eligibleBase.filter(a => !!a.checked).length;
          return {
            toon,
            hasIncomplete: eligibleBase.length > 0 && completionCount < eligibleBase.length,
          };
        });

        const orderedUpdatedStates = [...updatedStates].sort(
          (a, b) => (b.toon.ilevel ?? 0) - (a.toon.ilevel ?? 0),
        );

        const currentState = orderedUpdatedStates.find(t => String(t.toon.id) === String(toonId));
        let nextFocusedToonId = toonId;

        if (currentState && !currentState.hasIncomplete) {
          const currentIndex = Math.max(
            0,
            orderedUpdatedStates.findIndex(t => String(t.toon.id) === String(toonId)),
          );

          const nextIncompleteState = (() => {
            for (let offset = 1; offset <= orderedUpdatedStates.length; offset += 1) {
              const idx = (currentIndex + offset) % orderedUpdatedStates.length;
              if (orderedUpdatedStates[idx]?.hasIncomplete) return orderedUpdatedStates[idx];
            }
            return null;
          })();

          if (nextIncompleteState) {
            nextFocusedToonId = String(nextIncompleteState.toon.id);
          }
        }

        setRaidUiState(ownerId, { selectedToonId: nextFocusedToonId });

        const view = buildActivitiesView(ownerId, interaction.user.username);
        await interaction.update({
          content: view.content,
          embeds: view.embeds,
          components: view.components,
        });

        rememberTrackedRaidsMessage(ownerId, {
          guildId: interaction.guildId,
          channelId: interaction.channelId,
          messageId: interaction.message.id,
          username: interaction.user.username,
        });
        return;
      }
    }
  } catch (err) {
    // Error IDs + diagnostics (priority 2): mint a ref code, log it structured,
    // persist it (if the interaction_errors table exists), and show ONLY the code
    // to the user so support can grep one string instead of guessing.
    const errorId = newErrorId();
    const desc = describeInteraction(interaction);
    log.error('interaction_failed', { errorId, ...desc, err: err?.message || String(err), stack: err?.stack });
    console.error(`[${errorId}]`, err);
    recordInteractionError({
      errorId,
      userId: desc.userId,
      guildId: desc.guildId,
      command: desc.command,
      customId: desc.customId,
      message: err?.message || String(err),
    });

    // Stale-view self-heal (priority 3): if a component the user owns failed
    // (e.g. clicked on an old panel after a redeploy), re-render a fresh view
    // instead of the generic error. Best-effort; falls through to the ref code.
    if (
      config.flags.STALE_VIEW_HEALING &&
      typeof interaction.isMessageComponent === 'function' &&
      interaction.isMessageComponent() &&
      !interaction.replied &&
      !interaction.deferred
    ) {
      try {
        const { owner } = decodeCustomId(interaction.customId);
        if (owner && interaction.user?.id === owner) {
          const view = buildActivitiesView(owner, interaction.user.username);
          await interaction.update({ content: view.content, embeds: view.embeds, components: view.components });
          log.warn('stale_view_healed', { errorId, owner });
          return;
        }
      } catch (healErr) {
        log.error('self_heal_failed', { errorId, err: healErr?.message || String(healErr) });
      }
    }

    if (interaction.isRepliable()) {
      const msg = userFacingMessage(errorId);
      if (interaction.deferred || interaction.replied) {
        await interaction.editReply(msg).catch(() => {});
      } else {
        await interaction.reply({ flags: MessageFlags.Ephemeral, content: msg }).catch(() => {});
      }
    }
  }
});

// Wizard via normal chat messages
client.on(Events.MessageCreate, async message => {
  try {
    if (message.author.bot) return;

    const session = setupSessions.get(message.author.id);
    if (!session) return;

    // only accept messages in the DM where the wizard started
    if (session.channelId !== message.channelId) return;

    // expire after 5 minutes
    if (Date.now() - session.startedAt > 5 * 60 * 1000) {
      setupSessions.delete(message.author.id);
      await message.reply('Setup expired. Run /toonsetup again from the server to restart.');
      return;
    }

    if (session.step === 'count') {
      const count = Number(message.content.trim());
      if (!Number.isInteger(count) || count < 1 || count > 24) {
        await message.reply('Send a number between 1 and 24.');
        return;
      }
      // Gated toon-limit (priority 7): inert unless FLAG_TOON_LIMIT_ENFORCED.
      const wizardPlan = await entitlements.getPlan(message.author.id);
      const wizardLimit = effectiveMaxToons(wizardPlan, config);
      if (Number.isFinite(wizardLimit) && count > wizardLimit) {
        await message.reply(
          `Your ${wizardPlan.name} plan allows up to ${wizardLimit} toons. ` +
            `Existing toons are never deleted — send a number between 1 and ${wizardLimit}.`,
        );
        return;
      }
      session.count = count;
      session.step = 'names';
      await message.reply(`Got it: ${count}. Now send ${count} names, comma-separated.`);
      return;
    }

    if (session.step === 'names') {
      const names = message.content
        .split(',')
        .map(s => s.trim())
        .filter(Boolean);

      if (names.length !== session.count) {
        await message.reply(`I need exactly ${session.count} names. Try again, comma-separated.`);
        return;
      }

      session.names = names;
      session.step = 'ilevels';
      await message.reply(`Now send ${session.count} iLevels, comma-separated, in the same order.`);
      return;
    }

    if (session.step === 'ilevels') {
      const ilevels = message.content
        .split(',')
        .map(s => Number(s.trim()))
        .filter(n => Number.isFinite(n));

      if (ilevels.length !== session.count) {
        await message.reply(`I need exactly ${session.count} numeric iLevels. Try again.`);
        return;
      }

      resetToons(message.author.id);
      for (let i = 0; i < session.count; i++) {
        addToon(message.author.id, session.names[i], ilevels[i]);
      }
      clearSetupSession(message.author.id);

      await message.reply(`Saved ${session.count} toons.\n\n${fmtToons(message.author.id)}`);
    }
  } catch (err) {
    const errorId = newErrorId();
    log.error('wizard_failed', {
      errorId,
      userId: message.author?.id,
      err: err?.message || String(err),
      stack: err?.stack,
    });
    console.error(`[${errorId}]`, err);
    recordInteractionError({
      errorId,
      userId: message.author?.id,
      command: 'toonsetup-wizard',
      message: err?.message || String(err),
    });
    await message
      .reply(`Setup failed (ref: \`${errorId}\`). If it keeps happening, share this code with support.`)
      .catch(() => {});
  }
});

client.login(token);
