import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";

const TRIGGER = "respond in voice";
const STATE_PATH = "/home/node/.openclaw/workspace/.state/voice-only-telegram.json";

function loadState() {
  try { return JSON.parse(fs.readFileSync(STATE_PATH, "utf-8")); } catch { return {}; }
}
function saveState(state) {
  fs.mkdirSync(path.dirname(STATE_PATH), { recursive: true });
  fs.writeFileSync(STATE_PATH, JSON.stringify(state, null, 2));
}
function getConvKey(ctx) {
  return (ctx?.conversationId ?? ctx?.metadata?.conversationId ?? ctx?.to ?? null);
}
function run(cmd, args) {
  execFileSync(cmd, args, { stdio: ["ignore", "ignore", "pipe"] });
}

export default async function handler(event) {
  if (event?.type !== "message") return;

  const ctx = event.context || {};
  if (ctx.channelId !== "telegram") return;

  const conv = getConvKey(ctx);
  if (!conv) return;

  const state = loadState();

  if (event.action === "received") {
    const content = String(ctx.content || "");
    const norm = content.toLowerCase();
    if (norm.includes(TRIGGER)) {
      state[conv] = { voiceNext: true, at: Date.now() };
      saveState(state);
    }
    return;
  }

  if (event.action === "sent") {
    if (!state[conv]?.voiceNext) return;

    const content = String(ctx.content || "");
    if (!content.trim()) return;

    const messageId = ctx.messageId;
    if (!messageId) return;

    const outDir = "/home/node/.openclaw/workspace/out";
    fs.mkdirSync(outDir, { recursive: true });

    const base = `voice-reply-${Date.now()}`;
    const wav = path.join(outDir, `${base}.wav`);
    const ogg = path.join(outDir, `${base}.ogg`);
    const txt = path.join(outDir, `${base}.txt`);
    fs.writeFileSync(txt, content);

    const piper = "/home/node/.openclaw/tts/piper/bin/piper";
    const model = "/home/node/.openclaw/tts/piper/models/en_US-amy/model.onnx";

    execFileSync("sh", ["-lc", `cat "${txt}" | "${piper}" -m "${model}" -f "${wav}" --quiet`], {
      stdio: ["ignore", "ignore", "pipe"],
    });

    run("ffmpeg", ["-y", "-i", wav, "-c:a", "libopus", "-b:a", "24k", ogg]);

    const node = process.execPath;
    const openclaw = "/app/openclaw.mjs";

    run(node, [openclaw, "message", "send", "--channel", "telegram", "--target", String(conv), "--media", ogg, "--message", ""]);
    run(node, [openclaw, "message", "delete", "--channel", "telegram", "--target", String(conv), "--message-id", String(messageId)]);

    delete state[conv];
    saveState(state);
  }
}
