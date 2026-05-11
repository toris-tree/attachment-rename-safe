import fs from 'node:fs';
import path from 'node:path';

const WORKSPACE = '/home/tori/.openclaw/workspace';
const ROUTER_INBOX = path.join(WORKSPACE, 'projects', 'router', 'inbox');
const LOG = '/tmp/dm-image-router-enqueue.log';
const ACCOUNT_ID = 'default';

const ALLOWED_SENDERS = new Set([
  '+17577530396',
  '+17578175818',
  'uuid:08b55621-e041-404b-a8cb-9c6af364b487',
]);

function nowIso() { return new Date().toISOString(); }
function log(obj) {
  try { fs.appendFileSync(LOG, JSON.stringify({ ts: nowIso(), ...obj }) + '\n'); } catch {}
}
function writeJsonAtomic(filePath, obj) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmp = `${filePath}.tmp.${process.pid}.${Date.now()}`;
  fs.writeFileSync(tmp, JSON.stringify(obj, null, 2));
  fs.renameSync(tmp, filePath);
}
function convKey(ctx) {
  return String(ctx?.conversationId || ctx?.from || ctx?.senderId || ctx?.to || ctx?.target || '');
}
function suppressAgent(ctx) {
  try { ctx.content = 'NO_REPLY'; } catch {}
  try { ctx.bodyForAgent = 'NO_REPLY'; } catch {}
  try { ctx.body = 'NO_REPLY'; } catch {}
  try { ctx.transcript = ''; } catch {}
}

export default async function handler(event) {
  const et = String(event?.type || '').toLowerCase();
  const ea = String(event?.action || '').toLowerCase();
  if (!(et === 'message' && ea === 'preprocessed')) return;

  const ctx = event?.context || {};
  if (String(ctx?.provider || '').toLowerCase() !== 'signal') return;
  if (ctx?.isGroup) return;

  const senderId = String(ctx?.senderId || ctx?.from || '').replace(/^signal:/, '');
  if (senderId && !ALLOWED_SENDERS.has(senderId)) {
    log({ event: 'SKIP', reason: 'sender_not_allowed', messageId: String(ctx?.messageId || ''), senderId });
    return;
  }

  const mediaType = String(ctx?.mediaType || '');
  const mediaPath = String(ctx?.mediaPath || '');
  const messageId = String(ctx?.messageId || '');
  const target = convKey(ctx);

  if (!messageId || !mediaType.startsWith('image/') || !mediaPath || !fs.existsSync(mediaPath)) {
    log({
      event: 'SKIP',
      reason: 'missing_media',
      messageId,
      mediaType,
      mediaPath,
      hasMediaPath: Boolean(mediaPath),
    });
    return;
  }

  const job = {
    version: 1,
    createdAt: nowIso(),
    provider: 'signal',
    accountId: String(ctx?.accountId || ACCOUNT_ID),
    isGroup: false,
    conversationId: target,
    messageId,
    senderId,
    senderName: String(ctx?.senderName || ''),
    mediaPath,
    mediaType,
    caption: String(ctx?.text || ctx?.bodyForAgent || ctx?.body || '').trim(),
    reply: {
      account: String(ctx?.accountId || ACCOUNT_ID),
      target,
      replyTo: messageId,
      isGroup: false,
    },
  };

  const jobPath = path.join(ROUTER_INBOX, `${messageId}.json`);
  if (fs.existsSync(jobPath)) {
    log({ event: 'DEDUP', messageId, jobPath });
    suppressAgent(ctx);
    return { handled: true, suppressReply: true };
  }

  writeJsonAtomic(jobPath, job);
  log({ event: 'ENQUEUED', messageId, jobPath, mediaPath, target, mediaType });

  suppressAgent(ctx);
  return { handled: true, suppressReply: true };
}
