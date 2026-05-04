import { appendFileSync, mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";

const ENGINE_DB = "/home/tori/.openclaw/workspace/projects/market-signal-assistant/state/engine_state.sqlite";
const LOG = "/home/tori/.openclaw/workspace/runtime/local/market-thoughts-router/events.jsonl";

function log(row) {
  try {
    mkdirSync(dirname(LOG), { recursive: true });
    appendFileSync(LOG, JSON.stringify({ ts: new Date().toISOString(), ...row }) + "\n");
  } catch {}
}

function readLatestSnapshots() {
  const db = new DatabaseSync(ENGINE_DB, { readOnly: true });
  try {
    return db.prepare(`
      SELECT s.*
      FROM state_snapshots s
      JOIN (
        SELECT symbol, MAX(id) AS max_id
        FROM state_snapshots
        GROUP BY symbol
      ) latest ON latest.symbol = s.symbol AND latest.max_id = s.id
      ORDER BY s.symbol
    `).all();
  } finally {
    db.close();
  }
}

function cleanTicker(s) {
  return String(s || "").trim().toUpperCase().replace(/[^A-Z0-9.-]/g, "");
}

function parseJsonList(raw) {
  try {
    const value = JSON.parse(raw || "[]");
    return Array.isArray(value) ? value : [];
  } catch {
    return [];
  }
}

function humanState(finalState) {
  const mapping = {
    ACTIONABLE_GOLDEN: ["Strong signal", "This is one of the better setups right now, but still observe-only."],
    GOLDEN_PENDING_CONFIRMATION: ["Strong, waiting", "Looks promising, but needs another confirmation before ranking higher."],
    CONFIRMED: ["Good setup", "The setup looks good, but not top-tier yet."],
    TRIGGERED: ["Early watch", "There are early positive signs, but not enough for a strong signal yet."],
    WATCH: ["Watch only", "Not enough strength right now."],
    GOLDEN_SUPPRESSED: ["Strong but risky", "The setup is strong, but market conditions are holding it back."],
    GOLDEN_ENTRY_BLOCKED: ["Bad entry", "The setup exists, but the entry quality is not good."],
    GOLDEN_EXHAUSTED: ["Too extended", "The move may already be stretched."],
  };
  return mapping[finalState] || ["No clear signal", "No strong read right now."];
}

function humanReasons(items) {
  const mapping = {
    golden_volume_zscore: "unusually strong buying volume",
    relative_strength_positive: "acting stronger than its benchmark",
    trend_above_20ma: "price is above its short-term trend",
    confirmed_volume_zscore: "volume is better than normal",
    no_abnormal_volume: "volume is not strong enough yet",
    extended_but_expanding: "move is extended, but volume supports the breakout",
    extended_move_risk: "price may be stretched",
    suppressed_by_regime: "market conditions are not supportive",
    macro_unavailable: "macro/news checks are unavailable",
  };
  return (items || []).map((x) => mapping[x] || String(x).replaceAll("_", " "));
}

function formatRow(row) {
  const stateVector = JSON.parse(row.state_vector_json || "{}");
  const sym = row.symbol;
  const finalState = row.final_state || "UNKNOWN";
  const [label, explanation] = humanState(finalState);

  const whyNow = humanReasons(parseJsonList(row.why_now_json));
  const whyNot = humanReasons(parseJsonList(row.why_not_json));
  const blockers = humanReasons(parseJsonList(row.blockers_json));

  const regime = stateVector.regime_state || row.regime_state || "UNKNOWN";
  const execution = stateVector.execution_state || row.execution_state || "UNKNOWN";
  const quality = stateVector.signal_quality ?? row.signal_quality ?? "n/a";

  const regimeText = {
    RISK_ON: "market supportive",
    TRANSITION: "market improving but not fully clear",
    CHOP: "choppy market",
    RISK_OFF: "risk-off market",
    PANIC: "high-risk market",
  }[regime] || String(regime).toLowerCase();

  const executionText = {
    CLEAN: "easy to enter",
    ACCEPTABLE: "entry looks acceptable",
    CAUTION: "entry needs caution",
    LIQUIDITY_MIRAGE: "entry may be misleading",
    BLOCKED: "entry is blocked",
  }[execution] || String(execution).toLowerCase();

  const lines = [
    `${sym}: ${label}`,
    explanation,
    "",
    `Market: ${regimeText}. Entry: ${executionText}. Score: ${quality}/100.`,
  ];

  if (whyNow.length) lines.push(`Positive: ${whyNow.slice(0, 3).join("; ")}.`);
  if (whyNot.length) lines.push(`Caution: ${whyNot.slice(0, 3).join("; ")}.`);
  if (blockers.length) lines.push(`Blocked by: ${blockers.slice(0, 3).join("; ")}.`);

  lines.push("", "Observe-only. Not financial advice.");
  return lines.join("\n");
}

function thoughts(ticker) {
  const rows = readLatestSnapshots();
  const row = rows.find((r) => String(r.symbol || "").toUpperCase() === ticker);
  if (!row) {
    const known = rows.map((r) => r.symbol).filter(Boolean).sort().join(", ");
    return `${ticker}: not in current watchlist. Available: ${known}`;
  }
  return formatRow(row);
}

function providerFrom(event, ctx) {
  return String(
    event?.channel ||
    event?.provider ||
    event?.channelId ||
    ctx?.channelId ||
    ctx?.messageProvider ||
    ctx?.provider ||
    ""
  ).toLowerCase();
}

function textFrom(event) {
  return String(event?.body || event?.content || event?.text || event?.bodyForAgent || "");
}

function tickerFrom(text) {
  const m = String(text || "").match(/\bthoughts\s+on\s+([A-Za-z][A-Za-z0-9.\-]{0,9})\b/i);
  return m ? cleanTicker(m[1]) : null;
}

export default definePluginEntry({
  id: "market-thoughts-router",
  name: "Market Thoughts Router",
  description: "Signal-only deterministic replies for market-signal assistant thoughts requests.",
  register(api) {
    api.on("before_dispatch", async (event, ctx) => {
      const provider = providerFrom(event, ctx);
      if (provider !== "signal") return;

      const text = textFrom(event);
      const ticker = tickerFrom(text);
      if (!ticker) return;

      try {
        const output = thoughts(ticker);
        log({ event: "THOUGHTS_CLAIMED", ticker, observeOnly: true, handled: true, provider });
        return { handled: true, text: output };
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        log({ event: "THOUGHTS_ERROR", ticker, observeOnly: true, handled: false, provider, error: message });
        return {
          handled: true,
          text: `I hit an error generating observe-only thoughts for ${ticker}: ${message}`,
        };
      }
    }, { priority: 100, timeoutMs: 35000 });
  },
});
