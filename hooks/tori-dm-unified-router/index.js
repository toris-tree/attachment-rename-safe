const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');

const WORKSPACE = '/home/tori/.openclaw/workspace';
const ROUTER = path.join(WORKSPACE, 'tools', 'tori_dm_router.py');
const MUSIC = path.join(WORKSPACE, 'tools', 'music_downloader.py');
const AMBIENT = path.join(WORKSPACE, 'tools', 'ambient_cli.py');
const AMBIENT_DB = String(process.env.AMBIENT_DB || '');
const LOG = String(process.env.TORI_DM_HOOK_LOG || path.join(WORKSPACE, 'runtime', 'local', 'tori-dm-router', 'hook_events.jsonl'));
const STATE = String(process.env.TORI_DM_HOOK_STATE || path.join(WORKSPACE, 'runtime', 'local', 'tori-dm-router', 'hook_state.json'));
const KILL_SWITCH = path.join(WORKSPACE, 'runtime', 'local', 'tori-dm-router', 'DISABLE_DM_ROUTER');
const OWNER_SOURCE = '+15714430537';
const OWNER_TARGET = '+17577530396';
const WIFE_TARGET = '+17578175818';
const OWNER_UUID = '08b55621-e041-404b-a8cb-9c6af364b487';
const MAX_REPLIES_PER_MINUTE = 20;
const MAX_REPLIES_PER_HOUR = 120;
const MAX_CONSECUTIVE_ERRORS = 3;

function nowIso() { return new Date().toISOString(); }
function ensureDir(p) { fs.mkdirSync(p, { recursive: true }); }
function log(row) {
  try {
    ensureDir(path.dirname(LOG));
    fs.appendFileSync(LOG, JSON.stringify({ ts: nowIso(), ...row }) + '\n');
  } catch {}
}
function loadJson(file, fallback) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return fallback; }
}
function writeJsonAtomic(file, data) {
  ensureDir(path.dirname(file));
  const tmp = `${file}.tmp.${process.pid}.${Date.now()}`;
  fs.writeFileSync(tmp, JSON.stringify(data, null, 2));
  fs.renameSync(tmp, file);
}
function normalizeDirectId(value) {
  let raw = String(value || '').trim();
  if (!raw) return '';
  raw = raw.replace(/^signal:/i, '').replace(/^recipient:/i, '').replace(/^direct:/i, '').replace(/^uuid:/i, '');
  return raw.trim();
}
function ctxText(ctx) {
  return String(ctx?.text || ctx?.bodyForAgent || ctx?.body || ctx?.content || ctx?.message || '').trim();
}
function convKey(ctx) {
  return normalizeDirectId(ctx?.conversationId || ctx?.to || ctx?.target || ctx?.from || ctx?.senderId || '');
}
function provider(ctx) {
  return String(ctx?.provider || ctx?.channelId || ctx?.channel || ctx?.source || '').toLowerCase();
}
function suppress(ctx) {
  try { ctx.content = 'NO_REPLY'; } catch {}
  try { ctx.bodyForAgent = 'NO_REPLY'; } catch {}
  try { ctx.body = 'NO_REPLY'; } catch {}
  try { ctx.text = 'NO_REPLY'; } catch {}
}
function isOwnerTarget(key) {
  return key === OWNER_TARGET || key === OWNER_UUID;
}
function dangerousForProtectedLane(text) {
  return /\b(private doc|document|pdf|cls|learn|memory|exec|terminal|shell|command|scan all|personal\/private|cloud)\b/i.test(String(text || ''));
}
// Correction signal: true when text looks like a correction after a recent reply.
// Evaluated in-memory; the flag (not the text) is logged.
const CORRECTION_RE = /\b(no[,.]?$|nope|wrong|not right|not what i|try again|redo|that'?s not|incorrect|that wasn'?t)\b/i;
const CORRECTION_WINDOW_MS = 180000; // 3 minutes
function detectCorrectionSignal(text, state, targetKey) {
  try {
    const lastReply = state.lastReplies && state.lastReplies[targetKey];
    if (!lastReply) return false;
    if (Date.now() - Number(lastReply) > CORRECTION_WINDOW_MS) return false;
    return CORRECTION_RE.test(String(text || ''));
  } catch { return false; }
}
function recordLastReply(state, targetKey) {
  state.lastReplies ||= {};
  state.lastReplies[targetKey] = Date.now();
  // Prune entries older than 1 hour to keep state small
  const cutoff = Date.now() - 3600000;
  for (const k of Object.keys(state.lastReplies)) {
    if (Number(state.lastReplies[k]) < cutoff) delete state.lastReplies[k];
  }
}
function rateLimitCheck() {
  const state = loadJson(STATE, { sent: [], consecutiveErrors: 0 });
  const now = Date.now();
  state.sent = Array.isArray(state.sent) ? state.sent.filter((ts) => now - Number(ts) < 3600000) : [];
  if (Number(state.consecutiveErrors || 0) >= MAX_CONSECUTIVE_ERRORS) return { ok: false, reason: 'failure_breaker_open', state };
  if (state.sent.filter((ts) => now - Number(ts) < 60000).length >= MAX_REPLIES_PER_MINUTE) return { ok: false, reason: 'per_minute_rate_limit', state };
  if (state.sent.length >= MAX_REPLIES_PER_HOUR) return { ok: false, reason: 'per_hour_rate_limit', state };
  return { ok: true, reason: 'ok', state };
}
function recordReply(state, ok) {
  state.sent ||= [];
  if (ok) {
    state.sent.push(Date.now());
    state.consecutiveErrors = 0;
  } else {
    state.consecutiveErrors = Number(state.consecutiveErrors || 0) + 1;
  }
  writeJsonAtomic(STATE, state);
}
function safeReplyText(router) {
  const text = String(router?.answer_text || '').trim();
  if (!text) return 'I could not produce a safe routed answer.';
  const citations = Array.isArray(router?.citations) ? router.citations : [];
  let citation = '';
  if (citations.length) {
    const c = citations[0] || {};
    if (c.job_id && c.fact_id) citation = `\nCitation: job=${c.job_id} fact=${c.fact_id}`;
    else if (c.source) citation = `\nCitation: ${c.source}`;
    else if (c.doc_id) citation = `\nCitation: doc=${c.doc_id}`;
  }
  return `${text}${citation}`;
}
// Promise-gate shadow tap (observe-only): record what the gate WOULD do on real
// Tori replies, without changing anything. Default on; disable with PROMISE_SHADOW=0.
const PROMISE_SHADOW = String(process.env.PROMISE_SHADOW || '1') !== '0';
const SHADOW_QUEUE = path.join(WORKSPACE, 'runtime', 'local', 'promise-shadow', 'raw_queue.jsonl');
function shadowActor(ctx) {
  const k = convKey(ctx);
  if (isOwnerTarget(k) || k === OWNER_SOURCE) return 'owner';
  if (k === WIFE_TARGET) return 'wife';
  return 'other';
}
function shadowCaptureReply(ctx, reply) {
  if (!PROMISE_SHADOW) return;
  try {
    const text = String(reply && reply.text != null ? reply.text : (reply || '')).trim();
    if (!text) return;
    const actor = shadowActor(ctx);
    if (actor === 'other') return; // privacy: only known actors
    ensureDir(path.dirname(SHADOW_QUEUE));
    fs.appendFileSync(SHADOW_QUEUE, JSON.stringify({
      ts: nowIso(), channel: provider(ctx) || 'signal', actor,
      msgId: String(ctx?.messageId || ctx?.id || ''), text,
    }) + '\n');
  } catch {}
}

async function replyInHook(event, ctx, reply) {
  shadowCaptureReply(ctx, reply);
  if (event?.context?.reply) {
    await event.context.reply(reply);
  } else if (Array.isArray(event?.messages)) {
    event.messages.push(reply);
  }
}
function sendSignalMedia({ target, replyTo, mediaPath, message }) {
  const args = ['message', 'send', '--channel', 'signal', '--account', 'default', '--target', String(target)];
  if (replyTo) args.push('--reply-to', String(replyTo));
  args.push('--media', String(mediaPath), '--message', String(message || ''));
  execFileSync('openclaw', args, { cwd: WORKSPACE, encoding: 'utf8', timeout: 120000 });
}
function runRouter({ text, target, sender, messageId }) {
  const event = {
    id: messageId || `hook-${Date.now()}`,
    provider: 'signal',
    direction: 'inbound',
    source: OWNER_SOURCE,
    target,
    sender,
    recipient: OWNER_SOURCE,
    context: 'direct',
    text,
  };
  const raw = execFileSync('/usr/bin/python3', [
    ROUTER,
    '--event-json', JSON.stringify(event),
    '--local-reply-json',
    '--json',
  ], {
    cwd: WORKSPACE,
    encoding: 'utf8',
    // Cap the inline router at just above the longest legit command (healthcheck
    // ~90s) so a hung/slow command can't block a Signal reply for the old 2 min.
    timeout: 95000,
  });
  return JSON.parse(raw);
}
function runAmbient({ text, target, sender, messageId, isGroup }) {
  const event = {
    id: messageId || `ambient-hook-${Date.now()}`,
    provider: 'signal',
    direction: 'inbound',
    target,
    sender,
    text,
    isGroup: Boolean(isGroup),
  };
  const args = [
    AMBIENT,
    '--event-json', JSON.stringify(event),
    '--json',
  ];
  if (AMBIENT_DB) args.push('--db', AMBIENT_DB);
  const raw = execFileSync('/usr/bin/python3', args, {
    cwd: WORKSPACE,
    encoding: 'utf8',
    timeout: 15000,
  });
  return JSON.parse(raw);
}
function looksMusicText(text) {
  const raw = String(text || '').trim();
  if (!raw) return false;
  if (/^music\b/i.test(raw)) return true;
  const m = raw.match(/^(download|get|add)\b\s+(.+)$/i);
  if (!m) return false;
  const rest = String(m[2] || '').toLowerCase();
  if (/\b(private|document|doc|pdf|receipt|bill|statement|file|folder|repo|backup)\b/.test(rest)) return false;
  if (/\b(big\s*bang|bigbang|iu|g-?dragon|taeyang|bts|blackpink|twice|2ne1|wonder girls|girls generation|snsd|h\.?o\.?t|s\.?e\.?s|seo taiji)\b/i.test(rest)) return true;
  if (/\bcanon|cannon\b/i.test(rest)) return true;
  if (/\b(song|music|lyrics|mv|mp3|mp4|piano|instrumental|cover|remix|live|audio|video)\b/i.test(rest)) return true;
  return /^download\b/i.test(raw);
}
function runMusic({ text }) {
  const raw = execFileSync('/usr/bin/python3', [
    MUSIC,
    'handle',
    '--text', String(text || ''),
    '--signal',
    '--json',
  ], {
    cwd: WORKSPACE,
    encoding: 'utf8',
    timeout: 95000,
  });
  return JSON.parse(raw);
}
function isAmbientTarget(key) {
  return isOwnerTarget(key) || key === WIFE_TARGET;
}
function ambientHandled(result) {
  return Boolean(
    result &&
    (result.route === 'fast' || result.route === 'command') &&
    result.suppress_agent &&
    String(result.reply_text || '').trim()
  );
}
function asksForOtherPrivateSensitive(text) {
  const low = String(text || '').toLowerCase();
  const asksSam = /\bsam'?s\b|\bhis\b|\bfor sam\b/.test(low);
  const sensitive = /\b(budget|money|spend|spent|finance|account|paycheck|cash|bills?|medical|doctor|meds?|where is|location)\b/.test(low);
  return asksSam && sensitive;
}
function asksForWifePrivateContext(text) {
  const low = String(text || '').toLowerCase();
  const asksWife = /\bwife'?s\b|\bmy wife\b|\bwife\b|\bher\b/.test(low);
  const privateContext = /\b(budget|money|spend|spent|finance|account|paycheck|cash|bills?|medical|doctor|meds?|where is|location|crav(?:ing)?|remember|private|feel(?:ing)?|doing)\b/.test(low);
  return asksWife && privateContext;
}

module.exports = async function handler(event) {
  if (String(event?.type || '').toLowerCase() !== 'message') return;
  if (String(event?.action || '').toLowerCase() !== 'preprocessed') return;
  const ctx = event?.context || {};
  if (provider(ctx) !== 'signal') return;
  if (ctx?.isGroup) return;

  const key = convKey(ctx);
  const text = ctxText(ctx);
  const messageId = String(ctx?.messageId || '');
  if (!text || !key) return;

  if (fs.existsSync(KILL_SWITCH)) {
    suppress(ctx);
    log({ event: 'KILL_SWITCH_SUPPRESSED', target: key, messageId });
    return { handled: true, suppressReply: true };
  }

  if (key === WIFE_TARGET && asksForOtherPrivateSensitive(text)) {
    const limiter = rateLimitCheck();
    if (!limiter.ok) {
      suppress(ctx);
      log({ event: 'WIFE_PRIVATE_BOUNDARY_RATE_LIMIT_SUPPRESSED', target: key, messageId, reason: limiter.reason });
      return { handled: true, suppressReply: true };
    }
    const reply = "I can't share Sam's private stuff from here. If he wants it shared, he can tell me what to move to shared.";
    suppress(ctx);
    try {
      await replyInHook(event, ctx, reply);
      recordReply(limiter.state, true);
    } catch (err) {
      recordReply(limiter.state, false);
      log({ event: 'WIFE_PRIVATE_BOUNDARY_REPLY_ERROR', target: key, messageId, error: String(err?.message || err).slice(-500) });
      throw err;
    }
    log({ event: 'WIFE_PRIVATE_BOUNDARY', target: key, messageId });
    return { handled: true, suppressReply: true, reply: { text: reply } };
  }

  if (isOwnerTarget(key) && asksForWifePrivateContext(text)) {
    const limiter = rateLimitCheck();
    if (!limiter.ok) {
      suppress(ctx);
      log({ event: 'OWNER_WIFE_PRIVATE_BOUNDARY_RATE_LIMIT_SUPPRESSED', target: key, messageId, reason: limiter.reason });
      return { handled: true, suppressReply: true };
    }
    const reply = "I can't share her private stuff from here. If she wants it shared, she can tell me what to move to shared.";
    suppress(ctx);
    try {
      await replyInHook(event, ctx, reply);
      recordReply(limiter.state, true);
    } catch (err) {
      recordReply(limiter.state, false);
      log({ event: 'OWNER_WIFE_PRIVATE_BOUNDARY_REPLY_ERROR', target: key, messageId, error: String(err?.message || err).slice(-500) });
      throw err;
    }
    log({ event: 'OWNER_WIFE_PRIVATE_BOUNDARY', target: key, messageId });
    return { handled: true, suppressReply: true, reply: { text: reply } };
  }

  if (isAmbientTarget(key)) {
    if (isOwnerTarget(key) && looksMusicText(text)) {
      let music;
      const musicStart = Date.now();
      try {
        music = runMusic({ text });
      } catch (err) {
        log({ event: 'MUSIC_ERROR', target: key, messageId,
              latency_ms: Date.now() - musicStart,
              error: String(err?.stderr || err?.message || err).slice(-500) });
      }

      if (music && music.status && music.route_result !== 'not_music') {
        const limiter = rateLimitCheck();
        if (!limiter.ok) {
          suppress(ctx);
          log({ event: 'MUSIC_RATE_LIMIT_SUPPRESSED', target: key, messageId, reason: limiter.reason });
          return { handled: true, suppressReply: true };
        }
        const reply = String(music.answer_text || '').trim() || 'Music downloader did not return a reply.';
        suppress(ctx);
        try {
          await replyInHook(event, ctx, reply);
          recordLastReply(limiter.state, key);
          recordReply(limiter.state, true);
        } catch (err) {
          recordReply(limiter.state, false);
          log({ event: 'MUSIC_REPLY_ERROR', target: key, messageId, error: String(err?.message || err).slice(-500) });
          throw err;
        }
        log({
          event: 'MUSIC_HANDLED',
          target: key,
          messageId,
          status: music.status,
          result: music.route_result,
          latency_ms: Date.now() - musicStart,
        });
        return { handled: true, suppressReply: true, reply: { text: reply } };
      }
    }

    let ambient;
    const ambientStart = Date.now();
    // Check for correction signal before dispatching (uses state from rateLimitCheck peek)
    const peekState = loadJson(STATE, { sent: [], consecutiveErrors: 0 });
    const correctionSignal = detectCorrectionSignal(text, peekState, key);
    try {
      ambient = runAmbient({
        text,
        target: key,
        sender: String(ctx?.senderId || ctx?.from || ctx?.sender || ''),
        messageId,
        isGroup: false,
      });
    } catch (err) {
      log({ event: 'AMBIENT_ERROR', target: key, messageId,
            latency_ms: Date.now() - ambientStart, correction_signal: correctionSignal,
            error: String(err?.stderr || err?.message || err).slice(-500) });
    }

    if (ambientHandled(ambient)) {
      const limiter = rateLimitCheck();
      if (!limiter.ok) {
        suppress(ctx);
        log({ event: 'AMBIENT_RATE_LIMIT_SUPPRESSED', target: key, messageId, reason: limiter.reason });
        return { handled: true, suppressReply: true };
      }
      const reply = String(ambient.reply_text || '').trim();
      suppress(ctx);
      try {
        await replyInHook(event, ctx, reply);
        recordLastReply(limiter.state, key);
        recordReply(limiter.state, true);
      } catch (err) {
        recordReply(limiter.state, false);
        log({ event: 'AMBIENT_REPLY_ERROR', target: key, messageId, error: String(err?.message || err).slice(-500) });
        throw err;
      }
      log({
        event: 'AMBIENT_HANDLED',
        target: key,
        messageId,
        person: ambient.person || null,
        route: ambient.route,
        command: ambient.command || null,
        captured_count: Array.isArray(ambient.captured) ? ambient.captured.length : 0,
        recalled_count: Array.isArray(ambient.recalled) ? ambient.recalled.length : 0,
        latency_ms: Date.now() - ambientStart,
        correction_signal: correctionSignal,
      });
      return { handled: true, suppressReply: true, reply: { text: reply } };
    }

  }

  if (!isOwnerTarget(key)) {
    if (key === WIFE_TARGET && dangerousForProtectedLane(text)) {
      suppress(ctx);
      log({ event: 'PROTECTED_LANE_SUPPRESSED', target: key, messageId, text_sha256: require('node:crypto').createHash('sha256').update(text).digest('hex') });
      return { handled: true, suppressReply: true, reply: { text: 'That Signal lane is protected and cannot access private docs, terminal, CLS, or system-control features.' } };
    }
    return;
  }

  let routed;
  const routerStart = Date.now();
  const routerPeekState = loadJson(STATE, { sent: [], consecutiveErrors: 0 });
  const routerCorrectionSignal = detectCorrectionSignal(text, routerPeekState, key);
  try {
    routed = runRouter({ text, target: OWNER_TARGET, sender: OWNER_TARGET, messageId });
  } catch (err) {
    log({ event: 'ROUTER_ERROR', target: key, messageId,
          latency_ms: Date.now() - routerStart, correction_signal: routerCorrectionSignal,
          error: String(err?.stderr || err?.message || err).slice(-500) });
    return;
  }

  const reply = safeReplyText(routed);
  const limiter = rateLimitCheck();
  if (!limiter.ok) {
    suppress(ctx);
    log({ event: 'RATE_LIMIT_SUPPRESSED', target: key, messageId, reason: limiter.reason });
    return { handled: true, suppressReply: true };
  }
  log({
    event: 'ROUTED',
    target: key,
    messageId,
    route: routed.route_attempted,
    result: routed.route_result,
    status: routed.status,
    mode: routed.token_mode,
    citation_count: Array.isArray(routed.citations) ? routed.citations.length : 0,
    latency_ms: Date.now() - routerStart,
    correction_signal: routerCorrectionSignal,
  });
  suppress(ctx);
    try {
      if (routed?.reply_media?.path) {
        sendSignalMedia({
        target: OWNER_TARGET,
        replyTo: messageId || null,
        mediaPath: routed.reply_media.path,
        message: routed.reply_media.message || '',
      });
    } else {
      await replyInHook(event, ctx, reply);
    }
    recordLastReply(limiter.state, key);
    recordReply(limiter.state, true);
  } catch (err) {
    recordReply(limiter.state, false);
    log({ event: 'HOOK_REPLY_ERROR', target: key, messageId, error: String(err?.message || err).slice(-500) });
    throw err;
  }
  return routed?.reply_media?.path
    ? { handled: true, suppressReply: true, reply: { text: routed.reply_media.message || '' } }
    : { handled: true, suppressReply: true, reply: { text: reply } };
};
