const fs = require('node:fs');
const path = require('node:path');
const { execFileSync, spawn } = require('node:child_process');

const ROOT = '/home/tori/.openclaw/workspace/runtime/local/signal-dm-voice-reply';
const STATE_PATH = path.join(ROOT, 'state.json');
const EVENTS_PATH = path.join(ROOT, 'events.jsonl');
const OUT_DIR = path.join(ROOT, 'out');
const PIPER = '/home/tori/.openclaw/tts/piper/bin/piper';
const MODEL = '/home/tori/.openclaw/tts/piper/models/en_US-amy/model.onnx';
const MAX_AGE_MS = 15 * 60 * 1000;
const FAST_LINE = '+17577530396';
const UNIFIED_RUNNER = '/home/tori/.openclaw/workspace/hooks/signal-dm-voice-reply/voice_unified_runner.js';

function nowIso() { return new Date().toISOString(); }
function ensureDir(p) { fs.mkdirSync(p, { recursive: true }); }
function log(obj) {
  try {
    ensureDir(ROOT);
    fs.appendFileSync(EVENTS_PATH, JSON.stringify({ ts: nowIso(), ...obj }) + '\n');
  } catch {}
}
function loadState() {
  try { return JSON.parse(fs.readFileSync(STATE_PATH, 'utf-8')); } catch { return { conversations: {} }; }
}
function saveState(state) {
  ensureDir(ROOT);
  const tmp = `${STATE_PATH}.tmp.${process.pid}.${Date.now()}`;
  fs.writeFileSync(tmp, JSON.stringify(state, null, 2));
  fs.renameSync(tmp, STATE_PATH);
}
function convKey(ctx) {
  return String(ctx?.conversationId || ctx?.to || ctx?.target || '');
}
function textForSent(ctx) {
  return String(ctx?.content || ctx?.body || ctx?.text || '').trim();
}
function sanitizeSpoken(text) {
  return String(text || '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`[^`]*`/g, ' ')
    .replace(/\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/https?:\/\/\S+/g, ' ')
    .replace(/[#*_~>|]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}
function run(cmd, args) {
  return execFileSync(cmd, args, { stdio: ['ignore', 'pipe', 'pipe'], timeout: 120000 });
}
function sendSignalVoice({ target, replyTo, oggPath }) {
  const args = ['message', 'send', '--channel', 'signal', '--account', 'default', '--target', String(target)];
  if (replyTo) args.push('--reply-to', String(replyTo));
  args.push('--media', oggPath, '--message', '');
  run('openclaw', args);
}
function synthesizeToOgg(text, baseName) {
  ensureDir(OUT_DIR);
  const txt = path.join(OUT_DIR, `${baseName}.txt`);
  const wav = path.join(OUT_DIR, `${baseName}.wav`);
  const ogg = path.join(OUT_DIR, `${baseName}.ogg`);
  fs.writeFileSync(txt, text);
  const piperStart = Date.now();
  execFileSync('sh', ['-lc', `cat "${txt}" | "${PIPER}" -m "${MODEL}" -f "${wav}" --quiet`], { stdio: ['ignore', 'pipe', 'pipe'], timeout: 120000 });
  const piperMs = Date.now() - piperStart;
  const encodeStart = Date.now();
  run('ffmpeg', ['-y', '-i', wav, '-c:a', 'libopus', '-b:a', '24k', ogg]);
  const encodeMs = Date.now() - encodeStart;
  return { ogg, piperMs, encodeMs };
}
function spawnUnifiedRunner(payload) {
  const child = spawn(process.execPath, [UNIFIED_RUNNER, JSON.stringify(payload)], {
    detached: true,
    stdio: 'ignore',
  });
  child.unref();
}

module.exports = async function handler(event) {
  if (event?.type !== 'message') return;
  const action = String(event?.action || '').toLowerCase();
  if (action !== 'preprocessed' && action !== 'sent') return;
  const ctx = event?.context || {};
  if (String(ctx?.provider || ctx?.channelId || '').toLowerCase() !== 'signal') return;
  if (ctx?.isGroup) return;

  const key = convKey(ctx);
  if (!key) return;

  const state = loadState();
  state.conversations ||= {};
  const current = state.conversations[key] || {};

  if (action === 'preprocessed') {
    const mediaType = String(ctx?.mediaType || '').toLowerCase();
    const mediaPath = String(ctx?.mediaPath || '');
    if (!mediaType.startsWith('audio/') || !mediaPath) return;
    const mode = key === FAST_LINE ? 'unified' : 'legacy';
    state.conversations[key] = {
      voiceNext: true,
      mode,
      armedAt: Date.now(),
      inboundMessageId: String(ctx?.messageId || ''),
      target: key,
      provider: 'signal',
      mediaPath,
    };
    saveState(state);
    log({ event: 'ARMED', conversationId: key, messageId: String(ctx?.messageId || ''), mediaType, mediaPath, mode });
    if (mode === 'unified') {
      spawnUnifiedRunner({
        target: key,
        replyTo: String(ctx?.messageId || ''),
        mediaPath,
        conversationId: key,
        messageId: String(ctx?.messageId || ''),
      });
      log({ event: 'UNIFIED_DISPATCHED', conversationId: key, messageId: String(ctx?.messageId || '') });
    }
    return;
  }

  if (!current?.voiceNext) return;
  if (Date.now() - Number(current?.armedAt || 0) > MAX_AGE_MS) {
    delete state.conversations[key];
    saveState(state);
    log({ event: 'EXPIRED', conversationId: key });
    return;
  }

  if (current?.mode === 'unified') {
    delete state.conversations[key];
    saveState(state);
    log({ event: 'LEGACY_SENT_SKIPPED_UNIFIED', conversationId: key, messageId: String(ctx?.messageId || '') });
    return;
  }

  const body = sanitizeSpoken(textForSent(ctx));
  if (!body) return;
  if (!body.trim()) return;

  try {
    const base = `signal-dm-voice-${Date.now()}`;
    const ttsStart = Date.now();
    const { ogg, piperMs, encodeMs } = synthesizeToOgg(body, base);
    delete state.conversations[key];
    saveState(state);
    const sendStart = Date.now();
    sendSignalVoice({ target: current.target || key, replyTo: current.inboundMessageId || null, oggPath: ogg });
    log({ event: 'VOICE_SENT', conversationId: key, replyTo: current.inboundMessageId || null, ogg, textChars: body.length, ttsMs: Date.now() - ttsStart, piperMs, encodeMs, sendMs: Date.now() - sendStart });
  } catch (e) {
    log({ event: 'VOICE_SEND_FAIL', conversationId: key, error: String(e?.stderr || e?.message || e) });
  }
};
