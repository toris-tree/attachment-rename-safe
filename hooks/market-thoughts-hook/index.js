import { execFileSync } from "node:child_process";
import { appendFileSync, mkdirSync } from "node:fs";
import { dirname } from "node:path";

const ROOT = "/home/tori/.openclaw/workspace/projects/market-signal-assistant";
const LOG = "/home/tori/.openclaw/workspace/runtime/local/market-thoughts-hook/events.jsonl";

function log(row) {
  try {
    mkdirSync(dirname(LOG), { recursive: true });
    appendFileSync(LOG, JSON.stringify({ ts: new Date().toISOString(), ...row }) + "\n");
  } catch {}
}

function runPy(args) {
  return execFileSync("/usr/bin/python3", args, {
    cwd: ROOT,
    encoding: "utf8",
    timeout: 30000,
  }).trim();
}

function textFromEvent(event) {
  const ctx = event?.context || event || {};
  return String(ctx.text || ctx.bodyForAgent || ctx.body || ctx.content || ctx.message || "");
}

function providerFromEvent(event) {
  const ctx = event?.context || event || {};
  return String(ctx.provider || ctx.channel || ctx.channelId || ctx.metadata?.provider || "").toLowerCase();
}

function isSignalPreprocessed(event) {
  return String(event?.type || "").toLowerCase() === "message"
    && String(event?.action || "").toLowerCase() === "preprocessed"
    && providerFromEvent(event) === "signal";
}

function tickerFrom(text) {
  const m = String(text || "").match(/\bthoughts\s+on\s+([A-Za-z][A-Za-z0-9.\-]{0,9})\b/i);
  return m ? m[1].toUpperCase() : null;
}

export default async function handler(event) {
  if (!isSignalPreprocessed(event)) return;

  const text = textFromEvent(event);
  const ticker = tickerFrom(text);
  if (!ticker) return;

  const output = runPy(["cli/thoughts.py", ticker]);
  log({ event: "THOUGHTS_REPLY", ticker, observeOnly: true, deliveredByHook: true });

  if (event?.context?.reply) {
    await event.context.reply(output);
  } else if (Array.isArray(event?.messages)) {
    event.messages.push(output);
  }

  try { event.context.content = "NO_REPLY"; } catch {}
  try { event.context.bodyForAgent = "NO_REPLY"; } catch {}
  try { event.context.body = "NO_REPLY"; } catch {}

  return { handled: true, suppressReply: true };
}
