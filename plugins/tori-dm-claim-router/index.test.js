import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { execFileSync } from "node:child_process";
import test from "node:test";

process.env.TORI_DM_CLAIM_DRY_SEND = "1";
const hookStateDir = mkdtempSync(join(tmpdir(), "tori-dm-hook-state-"));
process.env.TORI_DM_HOOK_STATE = join(hookStateDir, "hook_state.json");

const mod = await import("./index.js");
const require = createRequire(import.meta.url);
const unifiedHook = require("../../hooks/tori-dm-unified-router/index.js");
const CLAIM_LOG = "/home/tori/.openclaw/workspace/runtime/local/tori-dm-claim-router/events.jsonl";

function captureBeforeDispatchHandler() {
  let handler = null;
  const api = {
    on(name, cb) {
      if (name === "before_dispatch") handler = cb;
    },
  };
  mod.default.register(api);
  assert.equal(typeof handler, "function");
  return handler;
}

function ambientRows(dbPath) {
  const raw = execFileSync("/usr/bin/python3", [
    "/home/tori/.openclaw/workspace/tools/ambient_cli.py",
    "--inspect", "reminders",
    "--person", "sam",
    "--db", dbPath,
    "--json",
  ], { encoding: "utf8" });
  return JSON.parse(raw).rows;
}

function claimRows(messageId) {
  if (!existsSync(CLAIM_LOG)) return [];
  return readFileSync(CLAIM_LOG, "utf8")
    .trim()
    .split(/\n+/)
    .filter(Boolean)
    .map((line) => JSON.parse(line))
    .filter((row) => row.messageId === messageId);
}

function assertDryDelivery(messageId) {
  const rows = claimRows(messageId);
  assert.equal(rows.some((row) => row.event === "DRY_SEND" && Number(row.len || 0) > 0), true);
}

test("Signal reminder is claimed before agent cron fallback", async () => {
  const dir = mkdtempSync(join(tmpdir(), "tori-dm-claim-"));
  const dbPath = join(dir, "ambient.sqlite");
  process.env.AMBIENT_DB = dbPath;
  try {
    const handler = captureBeforeDispatchHandler();
    const before = ambientRows(dbPath);
    assert.equal(before.length, 0);

    const result = await handler({
      channel: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-reminder-1",
      content: "remind me in 5 minutes to check ambient duplicate guard",
      isGroup: false,
    }, {
      channelId: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-reminder-1",
    });

    assert.equal(result.handled, true);
    assert.match(result.text, /5 minutes|nudge|Noted|Sure thing/i);
    assertDryDelivery("unit-reminder-1");
    const after = ambientRows(dbPath);
    assert.equal(after.length, 1);
    assert.equal(after[0].subject, "ambient duplicate guard");
  } finally {
    delete process.env.AMBIENT_DB;
    rmSync(dir, { recursive: true, force: true });
  }
});

test("Signal owner greeting is claimed without lane_guard block", async () => {
  const dir = mkdtempSync(join(tmpdir(), "tori-dm-claim-hello-"));
  const dbPath = join(dir, "ambient.sqlite");
  process.env.AMBIENT_DB = dbPath;
  try {
    const handler = captureBeforeDispatchHandler();

    const result = await handler({
      channel: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-hello-1",
      content: "hello",
      isGroup: false,
    }, {
      channelId: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-hello-1",
    });

    assert.equal(result.handled, true);
    assert.equal(result.text, "Hey, I'm here.");
    assert.doesNotMatch(result.text, /blocked by signal lane|lane_guard/i);
    assertDryDelivery("unit-hello-1");
  } finally {
    delete process.env.AMBIENT_DB;
    rmSync(dir, { recursive: true, force: true });
  }
});

test("Signal owner speed question uses owner_general_chat", async () => {
  const handler = captureBeforeDispatchHandler();
  assert.equal(unifiedHook.looksOwnerRouterFirstText("How are you responding so fast?"), true);

  const result = await handler({
    channel: "signal",
    accountId: "default",
    conversationId: "+17577530396",
    senderId: "+17577530396",
    messageId: "unit-owner-speed-1",
    content: "How are you responding so fast?",
    isGroup: false,
  }, {
    channelId: "signal",
    accountId: "default",
    conversationId: "+17577530396",
    senderId: "+17577530396",
    messageId: "unit-owner-speed-1",
  });

  assert.equal(result.handled, true);
  assert.equal(result.text, "This came through a deterministic local Signal route, so it did not need a full LLM call.");
  assert.doesNotMatch(result.text, /deterministic-first safe mode|enable LLM fallback/i);
  assertDryDelivery("unit-owner-speed-1");
});

test("Signal owner status and schedule questions use assistant routes", async () => {
  const handler = captureBeforeDispatchHandler();
  const cases = [
    ["unit-owner-system-1", "hows my system", /System status:|Gateway|Signal daemon/i, /owner|system|status/i],
    ["unit-owner-system-2", "System status?", /System status:|Gateway|Signal daemon/i, /owner|system|status/i],
    ["unit-owner-system-3", "status?", /System status:|Gateway|Signal daemon/i, /owner|system|status/i],
    ["unit-owner-system-4", "status", /System status:|Gateway|Signal daemon/i, /owner|system|status/i],
    ["unit-owner-system-5", "system check", /System status:|Gateway|Signal daemon/i, /owner|system|status/i],
    ["unit-owner-health-1", "is everything ok", /Gateway|Signal daemon|Attention:/i, /ok|attention|needs/i],
    ["unit-owner-attention-1", "what needs attention", /Attention:|Registry:/i, /attention/i],
    ["unit-owner-attention-2", "what needs my attention", /Attention:|Registry:/i, /attention/i],
    ["unit-owner-schedule-1", "what's on my schedule", /Schedule:|Calendar context|calendar/i, /schedule|calendar/i],
  ];

  for (const [messageId, content, expected, mustContain] of cases) {
    assert.equal(unifiedHook.looksOwnerRouterFirstText(content), true);
    const result = await handler({
      channel: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId,
      content,
      isGroup: false,
    }, {
      channelId: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId,
    });

    assert.equal(result.handled, true);
    assert.match(result.text, expected);
    assert.doesNotMatch(result.text, /Do you want me to answer, track it, or turn it into a reminder|deterministic-first safe mode/i);
    assert.match(result.text, mustContain);
    assertDryDelivery(messageId);
  }
});

test("Signal owner general assistant questions use local Tori context", async () => {
  const handler = captureBeforeDispatchHandler();
  const cases = [
    ["unit-owner-general-capabilities-1", "what can you do", /Tori\/OpenClaw|Signal\/gateway|calendar|reminders/i],
    ["unit-owner-general-context-1", "what do you know right now", /Current local context|Signal:|Calendar:|Active reminders/i],
    ["unit-owner-general-overnight-1", "what happened overnight", /Things look|Things need attention|Signal:|Attention:/i],
    ["unit-owner-general-things-1", "how are things", /Things look|Things need attention|Signal:|Calendar:/i],
    ["unit-owner-general-stuff-1", "check my stuff", /Signal:|Calendar:|Attention:/i],
    ["unit-owner-general-day-1", "summarize my day", /Signal:|Calendar:|Attention:/i],
    ["unit-owner-general-work-1", "what was I working on", /Recent local work|Recent owner-DM context|Active reminders/i],
    ["unit-owner-general-earlier-1", "what did I ask you earlier", /Recent local work|Recent owner-DM context|Active reminders/i],
  ];

  assert.equal(unifiedHook.looksOwnerRouterFirstText("what can you do"), true);
  assert.equal(unifiedHook.looksOwnerRouterFirstText("what was I working on"), true);
  assert.equal(unifiedHook.looksOwnerRouterFirstText("what should I look at"), true);

  for (const [messageId, content, expected] of cases) {
    const result = await handler({
      channel: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId,
      content,
      isGroup: false,
    }, {
      channelId: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId,
    });

    assert.equal(result.handled, true);
    assert.match(result.text, expected);
    assert.doesNotMatch(result.text, /Do you want me to answer, track it, or turn it into a reminder|deterministic-first safe mode/i);
    assertDryDelivery(messageId);
  }
});

test("Signal owner campus-tour task and follow-up use deterministic classes", async () => {
  const dir = mkdtempSync(join(tmpdir(), "tori-dm-claim-owner-task-"));
  const capturePath = join(dir, "owner_task_captures.jsonl");
  process.env.TORI_DM_TASK_CAPTURE_LOG = capturePath;
  try {
    const handler = captureBeforeDispatchHandler();
    const first = await handler({
      channel: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-owner-campus-1",
      content: "Don't forget to schedule JMU, VT, and W&M campus tours.",
      isGroup: false,
    }, {
      channelId: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-owner-campus-1",
    });

    assert.equal(first.handled, true);
    assert.match(first.text, /JMU, VT, and W&M campus tours/);
    assert.match(first.text, /calendar reminder|help find dates/i);
    assert.doesNotMatch(first.text, /deterministic-first safe mode|Saved schedule JMU/i);
    assert.equal(existsSync(capturePath), true);
    assert.match(readFileSync(capturePath, "utf8"), /calendar_planning_request/);
    assertDryDelivery("unit-owner-campus-1");

    const follow = await handler({
      channel: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-owner-followup-1",
      content: "i already finished that...",
      isGroup: false,
    }, {
      channelId: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-owner-followup-1",
    });

    assert.equal(follow.handled, true);
    assert.match(follow.text, /marking the JMU, VT, and W&M campus-tour scheduling task as done/i);
    assert.doesNotMatch(follow.text, /deterministic-first safe mode|enable LLM fallback|lasagna|orange chicken/i);
    assertDryDelivery("unit-owner-followup-1");

    const already = await handler({
      channel: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-owner-followup-2",
      content: "finished that too",
      isGroup: false,
    }, {
      channelId: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-owner-followup-2",
    });

    assert.equal(already.handled, true);
    assert.match(already.text, /already have the JMU, VT, and W&M campus-tour scheduling task marked done/i);
    assert.doesNotMatch(already.text, /lasagna|orange chicken/i);
    assertDryDelivery("unit-owner-followup-2");

    const didIt = await handler({
      channel: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-owner-followup-3",
      content: "i already did it",
      isGroup: false,
    }, {
      channelId: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-owner-followup-3",
    });

    assert.equal(didIt.handled, true);
    assert.match(didIt.text, /already have the JMU, VT, and W&M campus-tour scheduling task marked done/i);
    assert.doesNotMatch(didIt.text, /lasagna|orange chicken/i);
    assertDryDelivery("unit-owner-followup-3");
  } finally {
    delete process.env.TORI_DM_TASK_CAPTURE_LOG;
    rmSync(dir, { recursive: true, force: true });
  }
});

test("Signal broad music request is terminal before Ambient", async () => {
  const dir = mkdtempSync(join(tmpdir(), "tori-dm-claim-music-"));
  const dbPath = join(dir, "ambient.sqlite");
  const fixturePath = join(dir, "music-search.json");
  const pendingPath = join(dir, "pending.json");
  const auditPath = join(dir, "audit.jsonl");
  process.env.AMBIENT_DB = dbPath;
  process.env.MUSIC_DOWNLOADER_SEARCH_FIXTURE = fixturePath;
  process.env.MUSIC_DOWNLOADER_PENDING = pendingPath;
  process.env.MUSIC_DOWNLOADER_AUDIT = auditPath;
  try {
    writeFileSync(fixturePath, JSON.stringify({
      search: {
        "*": [
          {
            title: "Kpop Artist - Clean Hit (Official Audio)",
            uploader: "Kpop Artist - Topic",
            webpage_url: "https://youtu.be/clean-hit",
            duration: 210,
          },
          {
            title: "Kpop Top Hits Nonstop Mix",
            uploader: "Fan Mixes",
            webpage_url: "https://youtu.be/nonstop",
            duration: 3600,
          },
        ],
      },
    }));
    const text = "download this week's top kpop hits";
    assert.equal(unifiedHook.looksMusicText(text), true);
    assert.equal(unifiedHook.looksMusicText("can you download this week's top kpop hits?"), true);
    assert.equal(unifiedHook.looksMusicText("download IU Good Day"), true);

    const handler = captureBeforeDispatchHandler();
    const result = await handler({
      channel: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-music-broad-1",
      content: text,
      isGroup: false,
    }, {
      channelId: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-music-broad-1",
    });

    assert.equal(result.handled, true);
    assert.match(result.text, /clean-audio/i);
    assert.match(result.text, /Reply `10`, `30`, `all`, `confirm`/i);
    assert.doesNotMatch(result.text, /copyrighted tracks|official streaming links|Spotify\/YouTube\/Apple Music/i);
    assert.doesNotMatch(result.text, /You'd mentioned|You mentioned/i);
    assertDryDelivery("unit-music-broad-1");

    process.env.MUSIC_DOWNLOADER_DRY_RUN = "1";
    const allResult = await handler({
      channel: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-music-all-1",
      content: "All",
      isGroup: false,
    }, {
      channelId: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-music-all-1",
    });
    assert.equal(allResult.handled, true);
    assert.match(allResult.text, /Would queue 1 clean-audio track/i);
    assert.match(allResult.text, /Not downloaded\/exported yet/i);
    assert.doesNotMatch(allResult.text, /deterministic-first safe mode|You'd mentioned|You mentioned|exported \d+ file/i);
    assertDryDelivery("unit-music-all-1");
  } finally {
    delete process.env.AMBIENT_DB;
    delete process.env.MUSIC_DOWNLOADER_SEARCH_FIXTURE;
    delete process.env.MUSIC_DOWNLOADER_PENDING;
    delete process.env.MUSIC_DOWNLOADER_AUDIT;
    delete process.env.MUSIC_DOWNLOADER_DRY_RUN;
    rmSync(dir, { recursive: true, force: true });
  }
});

test("Signal music preview numeric follow-up is claimed before Ambient", () => {
  const dir = mkdtempSync(join(tmpdir(), "tori-dm-claim-music-followup-"));
  const pendingPath = join(dir, "pending.json");
  process.env.MUSIC_DOWNLOADER_PENDING = pendingPath;
  try {
    writeFileSync(pendingPath, JSON.stringify({
      type: "preview",
      expires_at: Math.floor(Date.now() / 1000) + 300,
      accepted: [{ artist: "A", title: "B", request: "download top kpop hits" }],
      skipped: [],
    }));
    assert.equal(unifiedHook.hasMusicPendingFollowup("10"), true);
    assert.equal(unifiedHook.hasMusicPendingFollowup("music pick 10"), true);
    assert.equal(unifiedHook.looksMusicText("10"), true);
    assert.equal(unifiedHook.looksMusicText("all"), true);
    assert.equal(unifiedHook.looksMusicText("MV ok"), true);
  } finally {
    delete process.env.MUSIC_DOWNLOADER_PENDING;
    rmSync(dir, { recursive: true, force: true });
  }
});

test("Signal music choice numeric follow-up selects pending candidate", async () => {
  const dir = mkdtempSync(join(tmpdir(), "tori-dm-claim-music-choice-"));
  const pendingPath = join(dir, "pending.json");
  const auditPath = join(dir, "audit.jsonl");
  process.env.MUSIC_DOWNLOADER_PENDING = pendingPath;
  process.env.MUSIC_DOWNLOADER_AUDIT = auditPath;
  process.env.MUSIC_DOWNLOADER_DRY_RUN = "1";
  try {
    writeFileSync(pendingPath, JSON.stringify({
      type: "choices",
      expires_at: Math.floor(Date.now() / 1000) + 300,
      candidates: [{
        artist: "ILLIT",
        title: "It's Me",
        request: "ILLIT It's Me",
        want_mp3: true,
        want_mp4: false,
        mp3_query: "https://www.youtube.com/watch?v=example",
        mp4_query: "",
        confidence: 1,
        source: "ytsearch",
      }],
    }));

    const handler = captureBeforeDispatchHandler();
    const result = await handler({
      channel: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-music-choice-1",
      content: "1",
      isGroup: false,
    }, {
      channelId: "signal",
      accountId: "default",
      conversationId: "+17577530396",
      senderId: "+17577530396",
      messageId: "unit-music-choice-1",
    });

    assert.equal(result.handled, true);
    assert.match(result.text, /Would queue: ILLIT - It's Me/i);
    assert.match(result.text, /Not downloaded\/exported yet/i);
    assert.doesNotMatch(result.text, /internal routing error|deterministic-first safe mode|turn it into a reminder/i);
    assertDryDelivery("unit-music-choice-1");
  } finally {
    delete process.env.MUSIC_DOWNLOADER_PENDING;
    delete process.env.MUSIC_DOWNLOADER_AUDIT;
    delete process.env.MUSIC_DOWNLOADER_DRY_RUN;
    rmSync(dir, { recursive: true, force: true });
  }
});
