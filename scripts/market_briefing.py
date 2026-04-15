#!/usr/bin/env python3
from __future__ import annotations

import argparse, datetime as dt, json, os, re, subprocess, urllib.request, xml.etree.ElementTree as ET
from collections import defaultdict

TICKER_RE = re.compile(r"\$?\b([A-Z]{1,5})\b")

STOP = {
    "A","I","AN","AND","ARE","AS","AT","BE","BY","CEO","CFO","CO","DAY","ETF","ETFS","FED","FOR","FROM","GDP",
    "IN","IPO","IS","IT","LA","LT","NEW","NYSE","OF","ON","OR","PM","SEC","THE","TO","US","USA","VIX","WSJ","WITH",
}

POS_KW = [
    "beats","beat","raises","raise","raised","upgrade","upgraded","outperform","buy rating","profit jumps",
    "revenue jumps","record","surge","surges","wins","win","contract","partnership","strong demand"
]
NEG_KW = [
    "misses","miss","cuts","cut","downgrade","downgraded","underperform","sell rating","probe","investigation",
    "lawsuit","charges","fine","breach","hacked","plunge","plunges","falls","fall","weak demand","guidance cut"
]

def fetch(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "openclaw-market-briefing/1.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def parse_rss(xml_bytes: bytes) -> list[dict]:
    root = ET.fromstring(xml_bytes)
    items = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = (item.findtext("description") or "").strip()
        if title and link:
            items.append({"title": title, "link": link, "description": desc})
    return items

def extract_tickers(text: str) -> set[str]:
    out: set[str] = set()
    for m in TICKER_RE.finditer(text):
        t = m.group(1)
        if t in STOP: 
            continue
        if len(t) == 1:
            continue
        out.add(t)
    return out

def sentiment_tag(text: str) -> str:
    t = text.lower()
    pos = any(k in t for k in POS_KW)
    neg = any(k in t for k in NEG_KW)
    if pos and not neg:
        return "🟢"
    if neg and not pos:
        return "🔴"
    return "⚪"

def sh(cmd: list[str]) -> None:
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or f"Command failed: {' '.join(cmd)}")

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--mode", choices=["am","pm"], required=True)
    args = ap.parse_args()

    cfg = json.load(open(args.config, "r", encoding="utf-8"))
    target = str(cfg["telegramTarget"])
    watch = list(cfg.get("watchlist", []))
    watch_set = set(watch)
    sources = cfg.get("news", {}).get("sources", [])
    max_headlines = int(cfg.get("news", {}).get("maxHeadlines", 10))

    headlines: list[dict] = []
    for u in sources:
        try:
            for it in parse_rss(fetch(u))[:max_headlines]:
                it["source"] = u
                headlines.append(it)
        except Exception:
            continue

    # de-dupe by link
    dedup, seen = [], set()
    for h in headlines:
        if h["link"] in seen: 
            continue
        seen.add(h["link"])
        dedup.append(h)
    headlines = dedup[:max_headlines]

    # Build ID->link state (24h TTL handled by overwriting daily)
    state_path = "/home/tori/.openclaw/workspace/state/market_links.json"
    now = dt.datetime.now(dt.timezone.utc)
    state = {
        "generatedAt": now.isoformat(),
        "mode": args.mode,
        "target": target,
        "items": {}
    }

    # Trending tickers + watchlist mentions
    freq = defaultdict(int)
    watch_hits: dict[str, list[dict]] = {t: [] for t in watch}

    for idx, h in enumerate(headlines, start=1):
        hid = f"H{idx}"
        state["items"][hid] = {"title": h["title"], "link": h["link"]}
        ts = extract_tickers(h["title"] + " " + h.get("description",""))
        for t in ts:
            freq[t] += 1
        for t in watch_set:
            if t in ts or re.search(rf"\b{re.escape(t)}\b", h["title"]):
                watch_hits[t].append({"id": hid, **h})

    # trending (exclude watchlist)
    trending = [(t,n) for t,n in sorted(freq.items(), key=lambda kv: (-kv[1], kv[0])) if t not in watch_set][:8]

    # Compose concise message (no links)
    title = "Market briefing (AM)" if args.mode == "am" else "Market briefing (PM)"
    day = now.astimezone(dt.timezone.utc).strftime("%Y-%m-%d")
    lines = [f"{title} — {day}", "", "Headlines (reply 'link H#' for a link):"]
    for idx, h in enumerate(headlines, start=1):
        hid = f"H{idx}"
        tag = sentiment_tag(h["title"])
        lines.append(f"{hid}) {tag} {h['title']}")

    lines.append("")
    lines.append("Trending tickers in headlines (non-watchlist):")
    if trending:
        lines += [f"- {t} ({n})" for t,n in trending]
    else:
        lines.append("- (none detected)")

    lines.append("")
    lines.append("Watchlist highlights:")
    any_watch = False
    for t in watch:
        hs = watch_hits.get(t) or []
        if not hs:
            continue
        any_watch = True
        # take up to 2 items
        for h in hs[:2]:
            tag = sentiment_tag(h["title"])
            lines.append(f"- {t}: {tag} {h['title']} [{h['id']}]")
            state["items"][h["id"]] = {"title": h["title"], "link": h["link"], "ticker": t}
    if not any_watch:
        lines.append("- (no watchlist mentions in the selected feeds)")

    # Sentiment summary based on displayed headline tags (what you can visibly verify)
    pos_count = 0
    neg_count = 0
    for h in headlines:
        tag = sentiment_tag(h["title"])
        if tag == "🟢":
            pos_count += 1
        elif tag == "🔴":
            neg_count += 1

    lines.append("")
    lines.append(
        f"Based on today's briefing, there are {pos_count} positive / {neg_count} negative headlines."
    )

    lines.append("")
    lines.append("Notes: sources are from a fixed RSS allowlist; informational only.")

    msg = "\n".join(lines)[:3500]

    # Save state
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, sort_keys=True)

    sh(["openclaw","message","send","--channel","telegram","--target",target,"--message",msg])
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
