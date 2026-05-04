const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const ROOT = "/home/tori/.openclaw/workspace/projects/market-signal-assistant";
const LOG = "/home/tori/.openclaw/workspace/runtime/local/openclaw-market-assistant/events.jsonl";

function log(row) {
  try {
    fs.mkdirSync(path.dirname(LOG), { recursive: true });
    fs.appendFileSync(LOG, JSON.stringify({ ts: new Date().toISOString(), ...row }) + "\n");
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
  return String(
    ctx.text ||
    ctx.bodyForAgent ||
    ctx.body ||
    ctx.content ||
    ctx.message ||
    ""
  );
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

function replyFn(event) {
  const ctx = event?.context || {};
  return ctx.reply || event?.reply || null;
}

function tickerFrom(text, patterns) {
  for (const re of patterns) {
    const m = String(text || "").match(re);
    if (m) return m[1].replace(/[^A-Za-z0-9.\-]/g, "").toUpperCase();
  }
  return null;
}

async function handler(event) {
  if (!isSignalPreprocessed(event)) return;

  const text = textFromEvent(event);

  let ticker = tickerFrom(text, [
    /\bthoughts\s+on\s+([A-Za-z][A-Za-z0-9.\-]{0,9})\b/i,
  ]);

  let output = null;

  if (ticker) {
    // Dedicated owner: market-thoughts-hook handles "thoughts on TICKER".
    // Leave this broader assistant focused on holdings add/remove/monitoring to avoid duplicate Signal replies.
    return;
  } else {
    ticker = tickerFrom(text, [
      /\bi\s+(?:bought|own|added)\s+["'“”‘’]?([A-Za-z][A-Za-z0-9.\-]{0,9})["'“”‘’]?\b/i,
      /\badd\s+["'“”‘’]?([A-Za-z][A-Za-z0-9.\-]{0,9})["'“”‘’]?\s+to\s+holdings\b/i,
    ]);
    if (ticker) {
      const add = runPy(["cli/holdings.py", "add", ticker]);
      const monitor = runPy(["cli/monitor_holdings.py"]);
      output = `${add}\n\n${monitor}`;
      log({ event: "HOLDING_ADDED", ticker, observeOnly: true });
    }
  }

  if (!output) {
    ticker = tickerFrom(text, [
      /\bi\s+(?:sold|closed|exited)\s+["'“”‘’]?([A-Za-z][A-Za-z0-9.\-]{0,9})["'“”‘’]?\b/i,
      /\bremove\s+["'“”‘’]?([A-Za-z][A-Za-z0-9.\-]{0,9})["'“”‘’]?\s+from\s+holdings\b/i,
    ]);
    if (ticker) {
      output = runPy(["cli/holdings.py", "remove", ticker]);
      log({ event: "HOLDING_REMOVED", ticker, observeOnly: true });
    }
  }

  if (!output && /\bholdings\b/i.test(text)) {
    output = runPy(["cli/monitor_holdings.py"]);
    log({ event: "HOLDINGS_MONITOR", observeOnly: true });
  }

  if (!output) return;

  const reply = replyFn(event);
  if (reply) await reply(output);
  else if (Array.isArray(event?.messages)) event.messages.push(output);

  try { event.context.content = "NO_REPLY"; } catch {}
  try { event.context.bodyForAgent = "NO_REPLY"; } catch {}
  try { event.context.body = "NO_REPLY"; } catch {}

  return { handled: true, suppressReply: true, text: output };
}

module.exports = handler;
