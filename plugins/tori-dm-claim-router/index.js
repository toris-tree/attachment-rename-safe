import { appendFileSync, mkdirSync, writeFileSync } from "node:fs";
import { request as httpRequest } from "node:http";
import { dirname } from "node:path";
import { createRequire } from "node:module";
import { definePluginEntry } from "/home/tori/.openclaw/npm/node_modules/openclaw/dist/plugin-sdk/plugin-entry.js";

const require = createRequire(import.meta.url);
const handleInternalToriDm = require("../../hooks/tori-dm-unified-router/index.js");

const ROOT = "/home/tori/.openclaw/workspace";
const LOG = `${ROOT}/runtime/local/tori-dm-claim-router/events.jsonl`;
const MUSIC_LAST_FAILED_REPLY = `${ROOT}/runtime/local/music-downloader/last_failed_reply.json`;
const TORI_SIGNAL_ACCOUNT = "+15714430537";
const OWNER_TARGET = "+17577530396";
const OWNER_UUID = "08b55621-e041-404b-a8cb-9c6af364b487";
const SIGNAL_CLI_RPC = "http://127.0.0.1:8080/api/v1/rpc";
const SIGNAL_ACCOUNT_MAP = { default: TORI_SIGNAL_ACCOUNT, groups: "+15719103288" };

function log(row) {
  try {
    mkdirSync(dirname(LOG), { recursive: true });
    appendFileSync(LOG, JSON.stringify({ ts: new Date().toISOString(), ...row }) + "\n");
  } catch {}
}

function gatewayLog(row) {
  if (process.env.TORI_DM_CLAIM_DRY_SEND === "1" || testishMessageId(row?.messageId)) return;
  try {
    console.log(`[tori-dm-claim-router] ${JSON.stringify(row)}`);
  } catch {}
}

function persistMusicFailedReply(row, message) {
  if (row?.route_attempted !== "music_downloader") return;
  try {
    mkdirSync(dirname(MUSIC_LAST_FAILED_REPLY), { recursive: true });
    writeFileSync(MUSIC_LAST_FAILED_REPLY, JSON.stringify({
      timestamp: new Date().toISOString(),
      provider: "signal",
      route_attempted: "music_downloader",
      messageId: row.messageId || "",
      text_sha256: row.text_sha256 || null,
      target: row.target || "",
      error: String(row.error || "").slice(-500),
      reply_text: String(message || "").slice(0, 4000),
    }, null, 2) + "\n");
  } catch {}
}

function textFrom(event) {
  return String(event?.bodyForAgent || event?.body || event?.content || event?.text || "");
}

function providerFrom(event, ctx) {
  return String(
    event?.channel ||
    event?.provider ||
    event?.channelId ||
    ctx?.channelId ||
    ctx?.provider ||
    ctx?.messageProvider ||
    ""
  ).toLowerCase();
}

function signalish(provider, event, ctx) {
  const haystack = [
    provider,
    event?.channel,
    event?.provider,
    event?.channelId,
    event?.sessionKey,
    ctx?.channelId,
    ctx?.provider,
    ctx?.sessionKey,
    ctx?.conversationId,
  ].map((x) => String(x || "").toLowerCase()).join(" ");
  return /\bsignal\b|signal[-_:]/i.test(haystack);
}

function resolveTarget(event, ctx) {
  if (event?.isGroup) return null;
  const senderId = String(event?.senderId || ctx?.senderId || event?.conversationId || ctx?.conversationId || "")
    .replace(/^signal:/i, "")
    .trim();
  if (!senderId) return null;
  return { target: senderId, accountId: ctx?.accountId || event?.accountId || "default" };
}

function isOwnerTarget(target) {
  const raw = String(target || "").replace(/^uuid:/i, "").trim();
  return raw === OWNER_TARGET || raw === OWNER_UUID;
}

function looksMusicText(text) {
  try {
    return Boolean(handleInternalToriDm.looksMusicText?.(text));
  } catch {
    return false;
  }
}

function replyText(reply) {
  return typeof reply === "string" ? reply : String(reply?.text || "");
}

function resolveSignalAccount(accountId) {
  return SIGNAL_ACCOUNT_MAP[accountId] || SIGNAL_ACCOUNT_MAP.default;
}

function safeMessageId(event, ctx) {
  return String(event?.messageId || ctx?.messageId || "").trim();
}

function testishMessageId(messageId) {
  return /^(unit|dry|test|probe|post-restart)-/i.test(String(messageId || ""));
}

async function sendSignalReply(signalTarget, message, meta = {}) {
  const cleanMessage = String(message || "").trim();
  if (!signalTarget?.target || !cleanMessage) return { ok: false, error: "missing target or message" };
  const account = resolveSignalAccount(signalTarget.accountId);
  const baseRow = {
    provider: "signal",
    target: signalTarget.target,
    accountId: signalTarget.accountId || "default",
    account,
    route_attempted: meta.route_attempted || null,
    messageId: meta.messageId || "",
    text_sha256: meta.text_sha256 || null,
    len: cleanMessage.length,
  };

  if (process.env.TORI_DM_CLAIM_DRY_SEND === "1" || testishMessageId(meta.messageId)) {
    log({ event: "DRY_SEND", ...baseRow });
    return { ok: true, dry: true };
  }

  const params = { account, recipient: [signalTarget.target], message: cleanMessage };
  const body = JSON.stringify({ jsonrpc: "2.0", method: "send", id: Date.now(), params });
  return new Promise((resolve) => {
    const req = httpRequest(SIGNAL_CLI_RPC, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Content-Length": Buffer.byteLength(body),
      },
    }, (res) => {
      let data = "";
      res.on("data", (chunk) => { data += chunk; });
      res.on("end", () => {
        try {
          const parsed = JSON.parse(data || "{}");
          if (parsed.error) {
            const error = String(parsed.error.message || parsed.error).slice(-500);
            const row = { event: "DIRECT_REPLY_FAILED", ...baseRow, error };
            log(row);
            gatewayLog(row);
            persistMusicFailedReply(row, cleanMessage);
            resolve({ ok: false, error });
          } else {
            const row = { event: "DIRECT_REPLY_SENT", ...baseRow, ts_sent: parsed.result?.timestamp || null };
            log(row);
            gatewayLog(row);
            resolve({ ok: true, timestamp: parsed.result?.timestamp || null });
          }
        } catch (err) {
          const error = String(err?.message || err).slice(-500);
          const row = { event: "DIRECT_REPLY_FAILED", ...baseRow, error };
          log(row);
          gatewayLog(row);
          persistMusicFailedReply(row, cleanMessage);
          resolve({ ok: false, error });
        }
      });
    });
    req.on("error", (err) => {
      const error = String(err?.message || err).slice(-500);
      const row = { event: "DIRECT_REPLY_FAILED", ...baseRow, error };
      log(row);
      gatewayLog(row);
      persistMusicFailedReply(row, cleanMessage);
      resolve({ ok: false, error });
    });
    req.setTimeout(10000, () => {
      req.destroy();
      const row = { event: "DIRECT_REPLY_FAILED", ...baseRow, error: "timeout" };
      log(row);
      gatewayLog(row);
      persistMusicFailedReply(row, cleanMessage);
      resolve({ ok: false, error: "timeout" });
    });
    req.write(body);
    req.end();
  });
}

function buildInternalEvent(event, ctx, text, signalTarget, replyCapture) {
  const conversationId = event?.conversationId || ctx?.conversationId || signalTarget?.target || "";
  return {
    type: "message",
    action: "preprocessed",
    context: {
      provider: "signal",
      channelId: event?.channelId || ctx?.channelId || "signal",
      accountId: event?.accountId || ctx?.accountId || "default",
      conversationId,
      source: TORI_SIGNAL_ACCOUNT,
      source_account: TORI_SIGNAL_ACCOUNT,
      accountNumber: TORI_SIGNAL_ACCOUNT,
      localNumber: TORI_SIGNAL_ACCOUNT,
      target: conversationId,
      to: conversationId,
      recipient: TORI_SIGNAL_ACCOUNT,
      from: event?.senderId || ctx?.senderId || "",
      senderId: event?.senderId || ctx?.senderId || "",
      sender: event?.senderId || ctx?.senderId || "",
      senderName: event?.senderName || "",
      senderUsername: event?.senderUsername || "",
      messageId: event?.messageId || ctx?.messageId || "",
      text,
      body: text,
      bodyForAgent: text,
      content: text,
      isGroup: false,
      reply: async (reply) => {
        const text = replyText(reply).trim();
        if (text) replyCapture.text = text;
      },
    },
  };
}

export default definePluginEntry({
  id: "tori-dm-claim-router",
  name: "Tori DM Claim Router",
  description: "Claims Tori Signal DM deterministic routes before the LLM path so Ambient reminders cannot also register legacy cron jobs.",
  register(api) {
    api.on("before_dispatch", async (event, ctx) => {
      const provider = providerFrom(event, ctx);
      if (!signalish(provider, event, ctx)) return;
      if (event?.isGroup) return;
      const text = textFrom(event).trim();
      if (!text) return;
      const signalTarget = resolveTarget(event, ctx);
      if (!signalTarget) return;
      const messageId = safeMessageId(event, ctx);
      const textHash = await sha256(text);

      let result;
      const replyCapture = { text: "" };
      try {
        result = await handleInternalToriDm(buildInternalEvent(event, ctx, text, signalTarget, replyCapture));
      } catch (err) {
        const terminalMusic = isOwnerTarget(signalTarget.target) && looksMusicText(text);
        const errorText = "Music downloader hit an internal routing error before it could build the preview. I won't send this to general chat; please try again shortly.";
        log({
          event: "CLAIM_ERROR",
          handled: terminalMusic,
          provider,
          route_attempted: terminalMusic ? "music_downloader" : null,
          messageId,
          text_sha256: textHash,
          error: String(err?.message || err).slice(-500),
        });
        if (terminalMusic) {
          await sendSignalReply(signalTarget, errorText, {
            route_attempted: "music_downloader",
            messageId,
            text_sha256: textHash,
          });
          return { handled: true, text: errorText };
        }
        return undefined;
      }
      if (!result?.handled) return;
      const replyText = String(result?.reply?.text || replyCapture.text || "").trim();
      const routeAttempted = looksMusicText(text) ? "music_downloader" : null;
      log({
        event: "CLAIMED",
        provider,
        handled: true,
        has_reply: Boolean(replyText),
        route_attempted: routeAttempted,
        messageId,
        text_sha256: textHash,
      });
      if (replyText) {
        await sendSignalReply(signalTarget, replyText, {
          route_attempted: routeAttempted,
          messageId,
          text_sha256: textHash,
        });
      }
      return { handled: true, text: replyText || "NO_REPLY" };
    }, { priority: 40, timeoutMs: 120000 });
  },
});

async function sha256(text) {
  const crypto = await import("node:crypto");
  return crypto.createHash("sha256").update(String(text || "")).digest("hex");
}
