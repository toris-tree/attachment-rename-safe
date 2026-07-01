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
const MUSIC_PENDING_DEFAULT = path.join(WORKSPACE, 'runtime', 'local', 'music-downloader', 'pending.json');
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
  if (String(process.env.TORI_DM_CLAIM_DRY_SEND || '') === '1') return;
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
  const ambientDb = String(process.env.AMBIENT_DB || AMBIENT_DB || '');
  if (ambientDb) args.push('--db', ambientDb);
  const raw = execFileSync('/usr/bin/python3', args, {
    cwd: WORKSPACE,
    encoding: 'utf8',
    timeout: 15000,
  });
  return JSON.parse(raw);
}
function musicPendingPath() {
  return String(process.env.MUSIC_DOWNLOADER_PENDING || MUSIC_PENDING_DEFAULT);
}
function hasMusicPendingFollowup(text) {
  const raw = String(text || '').trim().toLowerCase();
  if (!raw) return false;
  const pending = loadJson(musicPendingPath(), null);
  if (!pending || Number(pending.expires_at || 0) < Math.floor(Date.now() / 1000)) return false;
  const normalized = raw.startsWith('music ') ? raw.slice(6).trim() : raw;
  if (/^(cancel|cancel that|cancel it|stop|stop that|stop it|never mind|never mind that|nevermind|nevermind that|confirm|yes|queue|queue them|do it|ok|okay|all|(?:pick\s*)?\d{1,3})$/.test(normalized)) return true;
  if (/\b(mv ok|mvs ok|music video ok|video ok|broadcast ok|performance ok|live ok|stage ok|music show ok|mbc ok|sbs ok|kbs ok)\b/i.test(normalized)) return true;
  return false;
}
function looksMusicText(text) {
  const raw = String(text || '').trim();
  if (!raw) return false;
  if (hasMusicPendingFollowup(raw)) return true;
  const low = raw.toLowerCase();
  if (/\b(private|document|doc|pdf|receipt|bill|statement|file|folder|repo|backup)\b/.test(low)) return false;
  if (/\b(download|get|add|queue)\b/i.test(raw) &&
      /\b(kpop|k-pop|songs?|music|hits?|tracks?|albums?|playlists?|lyrics?|mv|mp3|mp4|audio|video|iu|big\s*bang|bigbang|g-?dragon|taeyang|bts|blackpink|twice|2ne1|wonder girls|girls generation|snsd|canon|cannon)\b/i.test(raw)) {
    return true;
  }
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
  const args = [
    MUSIC,
    'handle',
    '--text', String(text || ''),
    '--signal',
    '--json',
  ];
  if (String(process.env.MUSIC_DOWNLOADER_DRY_RUN || '') === '1') {
    args.splice(args.length - 1, 0, '--dry-run');
  }
  const raw = execFileSync('/usr/bin/python3', args, {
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
function looksGreetingText(text) {
  return /^\s*(hi|hello|hey|yo|sup|good\s+(morning|afternoon|evening))[\s!.?]*$/i.test(String(text || ''));
}
function looksOwnerRouterFirstText(text) {
  const raw = String(text || '').trim();
  if (!raw || looksMusicText(raw)) return false;
  return (
    /\b(how'?s|hows|how\s+is|how\s+are)\s+(?:my\s+)?(?:system|systems|openclaw|tori)\b|\b(?:system|systems|openclaw|tori)\s+(?:status|health)\b/i.test(raw) ||
    /^\s*(?:system\s+)?status\s*[?.!]*$/i.test(raw) ||
    /^\s*system\s+check\s*[?.!]*$/i.test(raw) ||
    /^\s*(?:is\s+)?(?:everything|all)\s+(?:ok|okay|good|healthy|working)\s*[?.!]*$/i.test(raw) ||
    /\b(tori healthy|is tori healthy|health check|gateway status|openclaw status)\b/i.test(raw) ||
    /\bwhat(?:'s| is)?\s+(?:needs?|needing)\s+(?:my\s+)?attention\b|\banything\s+(?:need|needing)\s+attention\b|\bwhat(?:'s| is)?\s+(?:broken|failing|wrong)\b/i.test(raw) ||
    /\bwhat\s+should\s+i\s+look\s+at\b/i.test(raw) ||
    /\bwhat(?:'s| is|s)?\s+on\s+my\s+(?:schedule|calendar)\b|\b(?:my\s+)?(?:schedule|calendar)\s+(?:today|tomorrow|status|brief)\b|\bwhat\s+do\s+i\s+have\s+(?:today|tomorrow|on\s+my\s+calendar)\b/i.test(raw) ||
    /\bwhat\s+can\s+you\s+do\b|\bwhat\s+are\s+you\s+capable\s+of\b|\bwhat\s+do\s+you\s+know(?:\s+right\s+now)?\b|\bcurrent\s+context\b/i.test(raw) ||
    /\bwhat\s+was\s+i\s+working\s+on\b|\bwhat\s+were\s+we\s+working\s+on\b|\bwhat\s+did\s+i\s+ask\s+you\s+earlier\b/i.test(raw) ||
    /^\s*how\s+are\s+things[\s?.!]*$/i.test(raw) ||
    /\bwhat\s+happened\s+overnight\b|\bsummarize\s+my\s+day\b|\bcheck\s+my\s+stuff\b/i.test(raw) ||
    /\b(campus\s+tours?|college\s+visits?|schedule\b.*\b(?:tour|appointment|visit|meeting|dates?)|calendar\s+(?:reminder|event|invite)|put\b.*\bon\s+(?:the\s+)?calendar)\b/i.test(raw) ||
    /\b(todo|to-do|task)\b|\b(?:i|we)\s+(?:need|have)\s+to\b|^\s*(?:i|we)\s+should\s+\w+|^\s*gotta\s+\w+/i.test(raw) ||
    /^\s*(?:i\s+)?(?:already\s+)?(?:finished|did|completed|handled|took\s+care\s+of)\s+(?:those|that|it|them)(?:\s+too)?\s*[.!?]*$/i.test(raw) ||
    /^\s*(?:finished|did|completed|handled)\s+(?:those|that|it|them)(?:\s+too)?\s*[.!?]*$/i.test(raw) ||
    /^\s*(?:those|that|it|they|them)\s+(?:are|is|'re|'s)?\s*(?:done|finished|completed|handled)\s*[.!?]*$/i.test(raw) ||
    /^\s*(?:done|finished|completed|handled)\s*[.!?]*$/i.test(raw) ||
    /^\s*cancel\s+(?:that|it|those|them)\s*[.!?]*$/i.test(raw) ||
    /^\s*remind\s+me\s+later\s*[.!?]*$/i.test(raw) ||
    /\b(responding|replying|answering)\s+so\s+fast\b|\bwhy\s+(?:are|r)\s+you\s+so\s+fast\b/i.test(raw) ||
    /^\s*(how\s+are\s+you|how'?s\s+it\s+going|you\s+ok(?:ay)?|what'?s\s+up|whats\s+up)[\s?.!]*$/i.test(raw)
  );
}
function looksOwnerAmbientText(text) {
  const raw = String(text || '').trim();
  if (!raw || looksMusicText(raw)) return false;
  return (
    /\b(remind\s+(?:me|us)|remember\s+to|don'?t\s+(?:let\s+me\s+)?forget|set\s+(?:a\s+)?reminder)\b/i.test(raw) ||
    /\b(todo|to-do|task)\b|\b(?:i|we)\s+(?:need|have)\s+to\b|^\s*(?:i|we)\s+should\s+\w+|^\s*gotta\s+\w+/i.test(raw)
  );
}
function shouldFallThroughToAssistant(router) {
  return router?.route_result === 'assistant_fallthrough' ||
    router?.status === 'pass_through';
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
    if (isOwnerTarget(key) && (looksGreetingText(text) || looksOwnerRouterFirstText(text))) {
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
      if (shouldFallThroughToAssistant(routed)) {
        log({
          event: 'OWNER_ASSISTANT_FALLTHROUGH',
          target: key,
          messageId,
          question_class: routed.intent || routed.event_class || null,
          route_attempted: routed.route_attempted,
          route_result: routed.route_result,
          status: routed.status,
          latency_ms: Date.now() - routerStart,
          correction_signal: routerCorrectionSignal,
        });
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
        question_class: routed.intent || routed.event_class || null,
        route: routed.route_attempted,
        route_attempted: routed.route_attempted,
        route_result: routed.route_result,
        result: routed.route_result,
        status: routed.status,
        mode: routed.token_mode,
        citation_count: Array.isArray(routed.citations) ? routed.citations.length : 0,
        latency_ms: Date.now() - routerStart,
        correction_signal: routerCorrectionSignal,
      });
      suppress(ctx);
      try {
        await replyInHook(event, ctx, reply);
        recordLastReply(limiter.state, key);
        recordReply(limiter.state, true);
      } catch (err) {
        recordReply(limiter.state, false);
        log({ event: 'HOOK_REPLY_ERROR', target: key, messageId, error: String(err?.message || err).slice(-500) });
        throw err;
      }
      return { handled: true, suppressReply: true, reply: { text: reply } };
    }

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

      if (!music) {
        const limiter = rateLimitCheck();
        if (!limiter.ok) {
          suppress(ctx);
          log({ event: 'MUSIC_RATE_LIMIT_SUPPRESSED', target: key, messageId, reason: limiter.reason });
          return { handled: true, suppressReply: true };
        }
        const reply = "Music downloader hit an internal routing error before it could build the preview. I won't send this to general chat; please try again shortly.";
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
          event: 'MUSIC_TERMINAL_ERROR',
          target: key,
          messageId,
          question_class: 'music_downloader',
          route_attempted: 'music_downloader',
          route_result: 'error',
          latency_ms: Date.now() - musicStart,
        });
        return { handled: true, suppressReply: true, reply: { text: reply } };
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
          question_class: 'music_downloader',
          route_attempted: 'music_downloader',
          route_result: music.route_result,
          status: music.status,
          result: music.route_result,
          latency_ms: Date.now() - musicStart,
        });
        return { handled: true, suppressReply: true, reply: { text: reply } };
      }
    }

    if (isOwnerTarget(key) && !looksOwnerAmbientText(text)) {
      log({ event: 'OWNER_AMBIENT_SKIPPED', target: key, messageId, reason: 'owner_general_or_protected_route' });
    } else {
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
  if (shouldFallThroughToAssistant(routed)) {
    log({
      event: 'OWNER_ASSISTANT_FALLTHROUGH',
      target: key,
      messageId,
      question_class: routed.intent || routed.event_class || null,
      route_attempted: routed.route_attempted,
      route_result: routed.route_result,
      status: routed.status,
      latency_ms: Date.now() - routerStart,
      correction_signal: routerCorrectionSignal,
    });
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
    question_class: routed.intent || routed.event_class || null,
    route: routed.route_attempted,
    route_attempted: routed.route_attempted,
    route_result: routed.route_result,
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

module.exports.looksMusicText = looksMusicText;
module.exports.hasMusicPendingFollowup = hasMusicPendingFollowup;
module.exports.looksOwnerRouterFirstText = looksOwnerRouterFirstText;
