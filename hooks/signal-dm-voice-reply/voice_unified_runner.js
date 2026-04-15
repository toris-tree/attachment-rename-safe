const fs = require('node:fs');
const path = require('node:path');
const { execFileSync, spawn } = require('node:child_process');

const ROOT = '/home/tori/.openclaw/workspace/runtime/local/signal-dm-voice-reply';
const EVENTS_PATH = path.join(ROOT, 'events.jsonl');
const OUT_DIR = path.join(ROOT, 'out');
const PIPER = '/home/tori/.openclaw/tts/piper/bin/piper';
const MODEL = '/home/tori/.openclaw/tts/piper/models/en_US-amy/model.onnx';
const VOICE_ROUNDTRIP = '/home/tori/.openclaw/workspace/scripts/voice_roundtrip.sh';
const AGENT_ID = 'signal-fast52';

function nowIso() { return new Date().toISOString(); }
function ensureDir(p) { fs.mkdirSync(p, { recursive: true }); }
function log(obj) {
  try {
    ensureDir(ROOT);
    fs.appendFileSync(EVENTS_PATH, JSON.stringify({ ts: nowIso(), ...obj }) + '\n');
  } catch {}
}
function msSince(t0) { return Date.now() - t0; }
function run(cmd, args, opts = {}) {
  return execFileSync(cmd, args, { stdio: ['ignore', 'pipe', 'pipe'], timeout: 240000, ...opts });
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
function synthesizeToOgg(text, baseName) {
  ensureDir(OUT_DIR);
  const txt = path.join(OUT_DIR, `${baseName}.txt`);
  const wav = path.join(OUT_DIR, `${baseName}.wav`);
  const ogg = path.join(OUT_DIR, `${baseName}.ogg`);
  fs.writeFileSync(txt, text);
  const tPiper = Date.now();
  execFileSync('sh', ['-lc', `cat "${txt}" | "${PIPER}" -m "${MODEL}" -f "${wav}" --quiet`], { stdio: ['ignore', 'pipe', 'pipe'], timeout: 240000 });
  const piperMs = msSince(tPiper);
  const tEnc = Date.now();
  run('ffmpeg', ['-y', '-i', wav, '-c:a', 'libopus', '-b:a', '24k', ogg]);
  const encodeMs = msSince(tEnc);
  return { ogg, piperMs, encodeMs };
}
function sendSignalVoice({ target, replyTo, oggPath }) {
  const args = ['message', 'send', '--channel', 'signal', '--account', 'default', '--target', String(target)];
  if (replyTo) args.push('--reply-to', String(replyTo));
  args.push('--media', oggPath, '--message', '');
  run('openclaw', args);
}

function main() {
  const payload = JSON.parse(process.argv[2]);
  const totalStart = Date.now();
  const { target, replyTo, mediaPath, conversationId, messageId } = payload;
  log({ event: 'UNIFIED_PIPELINE_START', conversationId, messageId, mediaPath });

  const tStt = Date.now();
  let stt;
  try {
    const raw = run(VOICE_ROUNDTRIP, [mediaPath], { env: process.env }).toString('utf8');
    stt = JSON.parse(raw);
  } catch (e) {
    log({ event: 'STT_FAIL', conversationId, messageId, error: String(e?.stderr || e?.message || e) });
    return;
  }
  const sttMs = msSince(tStt);
  const transcript = sanitizeSpoken(stt?.text || '');
  log({ event: 'STT_DONE', conversationId, messageId, sttMs, transcriptChars: transcript.length, transcriptPreview: transcript.slice(0, 160) });
  if (!transcript) {
    log({ event: 'UNIFIED_ABORT_EMPTY_TRANSCRIPT', conversationId, messageId, totalMs: msSince(totalStart) });
    return;
  }

  const tLlm = Date.now();
  let agent;
  try {
    const raw = run('openclaw', ['agent', '--agent', AGENT_ID, '--channel', 'signal', '--to', String(target), '--message', transcript, '--json', '--timeout', '180'], { env: process.env }).toString('utf8');
    agent = JSON.parse(raw);
  } catch (e) {
    log({ event: 'LLM_FAIL', conversationId, messageId, error: String(e?.stderr || e?.message || e), totalMs: msSince(totalStart) });
    return;
  }
  const llmMs = msSince(tLlm);
  const replyText = sanitizeSpoken(agent?.payloads?.map(p => p?.text || '').filter(Boolean).join(' ') || '');
  log({ event: 'LLM_DONE', conversationId, messageId, llmMs, replyChars: replyText.length, model: agent?.meta?.agentMeta?.model || 'unknown' });
  if (!replyText) {
    log({ event: 'UNIFIED_ABORT_EMPTY_REPLY', conversationId, messageId, totalMs: msSince(totalStart) });
    return;
  }

  let ogg, piperMs, encodeMs;
  try {
    const synth = synthesizeToOgg(replyText, `signal-unified-${Date.now()}`);
    ogg = synth.ogg; piperMs = synth.piperMs; encodeMs = synth.encodeMs;
    log({ event: 'TTS_DONE', conversationId, messageId, piperMs, encodeMs, ogg });
  } catch (e) {
    log({ event: 'TTS_FAIL', conversationId, messageId, error: String(e?.stderr || e?.message || e), totalMs: msSince(totalStart) });
    return;
  }

  const tSend = Date.now();
  try {
    sendSignalVoice({ target, replyTo, oggPath: ogg });
  } catch (e) {
    log({ event: 'VOICE_SEND_FAIL', conversationId, messageId, error: String(e?.stderr || e?.message || e), totalMs: msSince(totalStart) });
    return;
  }
  const sendMs = msSince(tSend);
  log({ event: 'UNIFIED_VOICE_SENT', conversationId, messageId, sttMs, llmMs, piperMs, encodeMs, sendMs, totalMs: msSince(totalStart), replyTo, ogg });
}

main();
