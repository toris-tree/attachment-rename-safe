import { execFileSync } from "node:child_process";
import { appendFileSync, mkdirSync, existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";

const ROOT = "/home/tori/.openclaw/workspace/projects/market-signal-assistant";
const ENGINE_DB = `${ROOT}/state/engine_state.sqlite`;
const HOLDINGS = `${ROOT}/holdings/holdings.json`;
const WATCHLIST = `${ROOT}/config/watchlist.json`;
const LOG = "/home/tori/.openclaw/workspace/runtime/local/market-thoughts-router/events.jsonl";

function log(row) {
  try {
    mkdirSync(dirname(LOG), { recursive: true });
    appendFileSync(LOG, JSON.stringify({ ts: new Date().toISOString(), ...row }) + "\n");
  } catch {}
}


function loadHoldingsData() {
  if (!existsSync(HOLDINGS)) return { holdings: [] };
  try {
    const parsed = JSON.parse(readFileSync(HOLDINGS, "utf8"));
    if (!Array.isArray(parsed.holdings)) parsed.holdings = [];
    return parsed;
  } catch {
    return { holdings: [] };
  }
}

function saveHoldingsData(data) {
  mkdirSync(dirname(HOLDINGS), { recursive: true });
  writeFileSync(HOLDINGS, JSON.stringify(data, null, 2) + "\n");
}

function loadWatchlistData() {
  if (!existsSync(WATCHLIST)) return { tickers: [] };
  try {
    const parsed = JSON.parse(readFileSync(WATCHLIST, "utf8"));
    if (!Array.isArray(parsed.tickers)) parsed.tickers = [];
    return parsed;
  } catch {
    return { tickers: [] };
  }
}

function saveWatchlistData(data) {
  mkdirSync(dirname(WATCHLIST), { recursive: true });
  writeFileSync(WATCHLIST, JSON.stringify(data, null, 2) + "\n");
}

function removeFromWatchlist(ticker) {
  const data = loadWatchlistData();
  const before = data.tickers.map(cleanTicker).filter(Boolean);
  const after = before.filter((sym) => sym !== ticker);
  if (after.length === before.length) return false;
  data.tickers = after;
  saveWatchlistData(data);
  return true;
}

function addWatchlist(ticker) {
  const data = loadWatchlistData();
  const holdings = new Set(activeHoldings());
  const current = data.tickers.map(cleanTicker).filter(Boolean);
  if (holdings.has(ticker)) return `${ticker}: already in active holdings; not duplicated on watchlist`;
  if (!current.includes(ticker)) current.push(ticker);
  data.tickers = [...new Set(current)].sort();
  saveWatchlistData(data);
  return `${ticker}: added to watchlist`;
}

function removeWatchlist(ticker) {
  return removeFromWatchlist(ticker) ? `${ticker}: removed from watchlist` : `${ticker}: not found on watchlist`;
}

function addHolding(ticker) {
  const data = loadHoldingsData();
  const now = new Date().toISOString();
  const existing = data.holdings.find((h) => String(h.symbol || "").toUpperCase() === ticker);
  if (existing) {
    existing.symbol = ticker;
    existing.active = true;
    existing.updated_at = now;
    saveHoldingsData(data);
    const moved = removeFromWatchlist(ticker);
    return `${ticker}: already tracked; marked active${moved ? "; removed from watchlist" : ""}`;
  }
  data.holdings.push({ symbol: ticker, active: true, added_at: now, updated_at: now, source: "manual" });
  saveHoldingsData(data);
  const moved = removeFromWatchlist(ticker);
  return `${ticker}: added to holdings monitor${moved ? "; removed from watchlist" : ""}`;
}

function removeHolding(ticker) {
  const data = loadHoldingsData();
  const now = new Date().toISOString();
  let found = false;
  for (const h of data.holdings) {
    if (String(h.symbol || "").toUpperCase() === ticker) {
      h.symbol = ticker;
      h.active = false;
      h.updated_at = now;
      found = true;
    }
  }
  saveHoldingsData(data);
  return `${ticker}: ${found ? "deactivated" : "not found"}`;
}

function activeHoldings() {
  return loadHoldingsData().holdings
    .filter((h) => h.active !== false)
    .map((h) => cleanTicker(h.symbol))
    .filter(Boolean);
}

function sellReview(row) {
  const sv = JSON.parse(row.state_vector_json || "{}");
  const reasons = [];
  let severity = "HOLD";
  const finalState = row.final_state;
  const price = sv.contexts?.price || {};
  const regime = sv.regime_state || row.regime_state;
  const execution = sv.execution_state || row.execution_state;

  if (["WATCH", "GOLDEN_EXHAUSTED", "GOLDEN_ENTRY_BLOCKED"].includes(finalState)) {
    reasons.push("signal has weakened");
    severity = "REVIEW";
  }
  if (price.trend_state === "BELOW_20MA") {
    reasons.push("price broke below short-term trend");
    severity = "REVIEW";
  }
  if ((price.latest_close || 0) < (price.ma20 || 0) && (price.volume_zscore || 0) >= 1.5) {
    reasons.push("weakness is happening on elevated volume");
    severity = "EXIT_BIAS";
  }
  if (["RISK_OFF", "PANIC"].includes(regime)) {
    reasons.push("market regime has turned risky");
    severity = "EXIT_BIAS";
  }
  if (["LIQUIDITY_MIRAGE", "BLOCKED"].includes(execution)) {
    reasons.push("exit/entry quality has degraded");
    if (severity === "HOLD") severity = "CAUTION";
  }
  if (finalState === "TRIGGERED" && severity === "HOLD") {
    reasons.push("signal is only early-stage now");
    severity = "CAUTION";
  }
  if (!reasons.length) reasons.push("no major sell-review warning");

  return { symbol: row.symbol, status: severity, finalState, regime, execution, reasons };
}

function formatSellReview(review) {
  const label = {
    HOLD: "Hold",
    CAUTION: "Caution",
    REVIEW: "Review sell/trim",
    EXIT_BIAS: "Exit bias",
  }[review.status] || review.status;
  return `${review.symbol}: ${label}\nSignal: ${review.finalState} | Market: ${review.regime} | Execution: ${review.execution}\nReason: ${review.reasons.slice(0, 3).join("; ")}`;
}

function monitorSymbols(symbols) {
  const unique = [...new Set((symbols || []).map(cleanTicker).filter(Boolean))];
  if (!unique.length) return "No active holdings tracked.";
  const rows = readLatestSnapshots();
  const bySymbol = new Map(rows.map((r) => [String(r.symbol || "").toUpperCase(), r]));
  const reviewed = [];
  const missing = [];
  for (const sym of unique) {
    const row = bySymbol.get(sym);
    if (row) reviewed.push(formatSellReview(sellReview(row)));
    else missing.push(sym);
  }
  const parts = [];
  if (reviewed.length) parts.push(reviewed.join("\n\n"));
  if (missing.length) parts.push(`No sell-review signal yet for: ${missing.join(", ")} — tracked as holdings, but not in the scan watchlist.`);
  return parts.join("\n\n");
}

function monitorHoldings() {
  return monitorSymbols(activeHoldings());
}

const TICKER_STOPWORDS = new Set([
  "I", "BOUGHT", "BUY", "OWN", "ADDED", "ADD", "PICKED", "UP", "SHARES", "SHARE", "STOCK", "STOCKS",
  "OF", "THE", "A", "AN", "AND", "TO", "IN", "MY", "HOLDING", "HOLDINGS", "PORTFOLIO",
  "TODAY", "YESTERDAY", "THIS", "MORNING", "AFTERNOON", "EVENING", "NOW", "ALSO",
  "JUST", "SOME", "MORE", "LOTS", "LOT", "POSITION", "POSITIONS", "CALL", "CALLS", "PUT", "PUTS",
]);

function tickersFromSegment(segment) {
  const cleaned = String(segment || "")
    .replace(/[“”‘’]/g, "'")
    .replace(/\band\b/gi, ",")
    .replace(/&/g, ",");
  const out = [];
  for (const match of cleaned.matchAll(/["']?\b([A-Za-z][A-Za-z0-9.-]{0,9})\b["']?/g)) {
    const ticker = cleanTicker(match[1]);
    if (!ticker || TICKER_STOPWORDS.has(ticker)) continue;
    if (!out.includes(ticker)) out.push(ticker);
  }
  return out;
}

function boughtTickersFrom(text) {
  const patterns = [
    /\bi\s+(?:just\s+|also\s+)?(?:bought|own|added|picked\s+up)\s+(?:some\s+|more\s+|shares\s+of\s+|stock\s+in\s+)?(.+?)(?:[.!?]|$)/i,
    /\badd\s+(.+?)\s+to\s+(?:the\s+|my\s+)?holdings\b/i,
  ];
  for (const re of patterns) {
    const m = String(text || "").match(re);
    if (m) return tickersFromSegment(m[1]);
  }
  return [];
}

function soldTickersFrom(text) {
  const patterns = [
    /\bi\s+(?:just\s+|also\s+)?(?:sold|closed|exited)\s+(?:some\s+|shares\s+of\s+|stock\s+in\s+)?(.+?)(?:[.!?]|$)/i,
    /\bremove\s+(.+?)\s+from\s+(?:the\s+|my\s+)?holdings\b/i,
  ];
  for (const re of patterns) {
    const m = String(text || "").match(re);
    if (m) return tickersFromSegment(m[1]);
  }
  return [];
}

function addWatchlistTickersFrom(text) {
  const patterns = [
    /\badd\s+(.+?)\s+to\s+(?:the\s+|my\s+)?watchlist\b/i,
    /\bwatchlist\s+add\s+(.+?)(?:[.!?]|$)/i,
  ];
  for (const re of patterns) {
    const m = String(text || "").match(re);
    if (m) return tickersFromSegment(m[1]);
  }
  return [];
}

function removeWatchlistTickersFrom(text) {
  const patterns = [
    /\bremove\s+(.+?)\s+from\s+(?:the\s+|my\s+)?watchlist\b/i,
    /\bwatchlist\s+remove\s+(.+?)(?:[.!?]|$)/i,
  ];
  for (const re of patterns) {
    const m = String(text || "").match(re);
    if (m) return tickersFromSegment(m[1]);
  }
  return [];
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
  return execFileSync(
    "/usr/bin/python3",
    ["live/cli.py", "ticker", ticker, "--brief"],
    { cwd: ROOT, encoding: "utf8", timeout: 120000 }
  ).trim();
}

function candidateMorning() {
  return execFileSync(
    "/usr/bin/python3",
    ["scripts/candidate_radar.py", "morning"],
    { cwd: ROOT, encoding: "utf8", timeout: 180000 }
  ).trim();
}

function candidateIntraday() {
  return execFileSync(
    "/usr/bin/python3",
    ["scripts/candidate_radar.py", "intraday"],
    { cwd: ROOT, encoding: "utf8", timeout: 180000 }
  ).trim() || "MSA has no new candidate/watchlist/exit escalation right now.";
}

function msaHelp() {
  return [
    "MSA Signal commands I understand:",
    "- msa report — current opening/top-candidate report",
    "- msa candidates — current add/remove/exit escalations",
    "- msa status — holdings, watchlist, and last top candidates",
    "- thoughts on TICKER — ticker-specific MSA read",
    "- add TICKER to watchlist / remove TICKER from watchlist",
    "- add TICKER to holdings / remove TICKER from holdings",
    "",
    "Note: this Signal router is deterministic. It can run MSA commands, but it is not a live relay into Tori's webchat brain yet. If you say 'tell Tori', I will say that explicitly instead of pretending it worked."
  ].join("\n");
}

function msaStatus() {
  let lastTop = [];
  try {
    const state = JSON.parse(readFileSync(`${ROOT}/data/candidate-radar/state.json`, "utf8"));
    lastTop = Array.isArray(state.last_top5) ? state.last_top5 : [];
  } catch {}
  const holdings = activeHoldings();
  const watch = loadWatchlistData().tickers.map(cleanTicker).filter(Boolean);
  const lines = [
    "MSA status:",
    `Holdings: ${holdings.length ? holdings.join(", ") : "none"}`,
    `Watchlist: ${watch.length ? watch.join(", ") : "none"}`,
  ];
  if (lastTop.length) {
    lines.push("Last top candidates:");
    for (const r of lastTop.slice(0, 5)) lines.push(`- ${r.ticker}: ${r.confidence}% (${r.status})`);
  } else {
    lines.push("Last top candidates: none recorded yet");
  }
  return lines.join("\n");
}

function msaCommand(text) {
  const s = String(text || "").trim();
  if (/\b(?:relay|tell|message)\s+(?:tori|you)\b/i.test(s)) {
    return "I can run deterministic MSA commands from Signal, but I cannot reliably relay this into Tori's current webchat session yet. Use webchat for manager-level changes, or use: msa help / msa report / msa candidates / msa status.";
  }
  if (!/\b(?:msa|market\s+signal|market-signal)\b/i.test(s)) return null;
  if (/\b(help|commands?|what can you do)\b/i.test(s)) return msaHelp();
  if (/\b(status|summary|state)\b/i.test(s)) return msaStatus();
  if (/\b(candidates?|scan|escalations?|alerts?)\b/i.test(s)) return candidateIntraday();
  if (/\b(report|morning|opening|top\s*5|top candidates?)\b/i.test(s)) return candidateMorning();
  return msaHelp();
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


function marketish(text) {
  return /\b(msa|market\s+signal|market-signal|thoughts\s+on|i\s+(?:just\s+|also\s+)?(?:bought|own|added|picked\s+up|sold|closed|exited)|add\s+.+\s+to\s+(?:my\s+)?holdings|remove\s+.+\s+from\s+(?:my\s+)?holdings|add\s+.+\s+to\s+(?:the\s+|my\s+)?watchlist|remove\s+.+\s+from\s+(?:the\s+|my\s+)?watchlist|watchlist\s+(?:add|remove)|holdings|(?:relay|tell|message)\s+(?:tori|you))\b/i.test(String(text || ""));
}

function safeKeys(obj) {
  if (!obj || typeof obj !== "object") return [];
  return Object.keys(obj).sort().slice(0, 40);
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

export default definePluginEntry({
  id: "market-thoughts-router",
  name: "Market Thoughts Router",
  description: "Signal-only deterministic replies for market-signal assistant thoughts requests.",
  register(api) {
    api.on("before_dispatch", async (event, ctx) => {
      const provider = providerFrom(event, ctx);
      const text = textFrom(event);
      if (marketish(text)) {
        log({
          event: "MARKETISH_SEEN",
          provider,
          signalish: signalish(provider, event, ctx),
          eventKeys: safeKeys(event),
          ctxKeys: safeKeys(ctx),
          textSample: text.slice(0, 160),
        });
      }
      if (!signalish(provider, event, ctx)) return;

      const msaOutput = msaCommand(text);
      const ticker = msaOutput ? null : tickerFrom(text);
      const bought = msaOutput || ticker ? [] : boughtTickersFrom(text);
      const sold = ticker || bought.length ? [] : soldTickersFrom(text);
      const watchAdd = ticker || bought.length || sold.length ? [] : addWatchlistTickersFrom(text);
      const watchRemove = ticker || bought.length || sold.length || watchAdd.length ? [] : removeWatchlistTickersFrom(text);
      const wantsHoldings = !ticker && !bought.length && !sold.length && !watchAdd.length && !watchRemove.length && /\bholdings\b/i.test(text);
      if (!ticker && !bought.length && !sold.length && !watchAdd.length && !watchRemove.length && !wantsHoldings) return;

      try {
        let output;
        if (msaOutput) {
          output = msaOutput;
          log({ event: "MSA_COMMAND_CLAIMED", observeOnly: true, handled: true, provider, textSample: text.slice(0, 120) });
        } else if (ticker) {
          output = thoughts(ticker);
          log({ event: "THOUGHTS_CLAIMED", ticker, observeOnly: true, handled: true, provider });
        } else if (bought.length) {
          const adds = bought.map(addHolding);
          const review = monitorSymbols(bought);
          output = `${adds.join("\n")}${review ? `\n\n${review}` : ""}`;
          log({ event: "HOLDINGS_ADDED_CLAIMED", tickers: bought, observeOnly: true, handled: true, provider });
        } else if (sold.length) {
          const removes = sold.map(removeHolding);
          output = removes.join("\n");
          log({ event: "HOLDINGS_REMOVED_CLAIMED", tickers: sold, observeOnly: true, handled: true, provider });
        } else if (watchAdd.length) {
          output = watchAdd.map(addWatchlist).join("\n");
          log({ event: "WATCHLIST_ADDED_CLAIMED", tickers: watchAdd, observeOnly: true, handled: true, provider });
        } else if (watchRemove.length) {
          output = watchRemove.map(removeWatchlist).join("\n");
          log({ event: "WATCHLIST_REMOVED_CLAIMED", tickers: watchRemove, observeOnly: true, handled: true, provider });
        } else {
          output = monitorHoldings();
          log({ event: "HOLDINGS_MONITOR_CLAIMED", observeOnly: true, handled: true, provider });
        }
        return { handled: true, text: output };
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        log({ event: "MARKET_ROUTER_ERROR", ticker, bought, sold, observeOnly: true, handled: false, provider, error: message });
        return {
          handled: true,
          text: `I hit an error handling that observe-only market request: ${message}`,
        };
      }
    }, { priority: 100, timeoutMs: 35000 });
  },
});
