import fs from "node:fs";

const RE = /\blink\s+(H\d+)\b/i;
const TARGET_CHAT = "-1003746606971";
const STATE_PATH = "/home/tori/.openclaw/workspace/state/market_links.json";
const DBG = "/tmp/market-link-hook.log";

function log(x: any) {
  try { fs.appendFileSync(DBG, JSON.stringify(x) + "\n"); } catch {}
}

export default async function (event: any) {
  try {
    log({ at: Date.now(), type: event?.type, action: event?.action, ctxKeys: Object.keys(event?.context || {}) });

    if (event?.type !== "message" || event?.action !== "received") return;

    const ctx = event?.context || {};
    const rawChatId = String(ctx.conversationId ?? ctx.chatId ?? ctx.metadata?.chatId ?? "");
    const chatId = rawChatId.startsWith("telegram:") ? rawChatId.slice("telegram:".length) : rawChatId;
    const text = String(ctx.content ?? ctx.text ?? ctx.body ?? ctx.message ?? ctx.metadata?.text ?? "");

    log({ chatId, text });

    if (!(chatId === TARGET_CHAT || chatId.startsWith(TARGET_CHAT + ":topic:"))) return;

    const m = text.match(RE);
    if (!m) return;

    const id = m[1].toUpperCase();
    let state: any;

    try {
      state = JSON.parse(fs.readFileSync(STATE_PATH, "utf-8"));
    } catch {
      event.messages?.push("No link state found yet. Wait for the next briefing.");
      return;
    }

    const item = state?.items?.[id];
    if (!item?.link) {
      event.messages?.push(`Unknown id: ${id}`);
      return;
    }

    event.messages?.push(`${id} link: ${item.link}`);
    log({ matched: id, sent: item.link });
  } catch (e: any) {
    log({ error: String(e) });
  }
}
