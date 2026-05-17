#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from live.news_context import compute_news_context
from live.providers.base import ProviderConfig
from live.providers.sec import SecSubmissionsProvider, parse_recent_filings, ticker_to_cik
from live.provider_health import record_provider_result

WATCHLIST = ROOT / "config" / "watchlist.json"
HOLDINGS = ROOT / "holdings" / "holdings.json"
RADAR_STATE = ROOT / "data" / "candidate-radar" / "state.json"
HIGH_RISK_FLAGS = {"dilution", "offering", "merger", "bankruptcy", "auditor_change"}
WATCH_FORMS = {"8-K", "4", "SC 13D", "SC 13G", "10-Q", "10-K"}
MAX_AGE_DAYS = 4


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def active_holdings() -> set[str]:
    data = load_json(HOLDINGS, {"holdings": []})
    return {
        str(h.get("symbol", "")).upper()
        for h in data.get("holdings", [])
        if isinstance(h, dict) and h.get("active", True) and h.get("symbol")
    }


def watchlist() -> set[str]:
    data = load_json(WATCHLIST, {"tickers": []})
    return {str(t).upper() for t in data.get("tickers", []) if str(t).strip()}


def recent_candidates() -> set[str]:
    data = load_json(RADAR_STATE, {})
    out = set()
    for row in data.get("last_top5", []) or []:
        if isinstance(row, dict) and row.get("ticker"):
            out.add(str(row["ticker"]).upper())
    return out


def age_days(value: Any) -> int | None:
    try:
        filed = date.fromisoformat(str(value))
        return (datetime.now(timezone.utc).date() - filed).days
    except Exception:
        return None


def sec_recent_events(symbol: str) -> dict[str, Any]:
    cfg = ProviderConfig(ROOT / "config" / "data_providers.json")
    if not cfg.external_calls_enabled or not cfg.provider_enabled("sec_submissions"):
        return {"available": False, "reason": "sec_submissions_disabled"}
    provider = SecSubmissionsProvider(cfg)
    tickers = provider.company_tickers()
    record_provider_result(tickers)
    cik = ticker_to_cik(tickers, symbol)
    if not cik:
        return {"available": False, "reason": "cik_not_found"}
    submissions = provider.submissions(cik)
    record_provider_result(submissions)
    filings = parse_recent_filings(submissions, forms=WATCH_FORMS, limit=8)
    recent: list[dict[str, Any]] = []
    for filing in filings:
        days = age_days(filing.get("filing_date"))
        if days is None or days > MAX_AGE_DAYS:
            continue
        row = dict(filing)
        row["age_days"] = days
        # Weekend scan is designed to be lightweight. Do not fetch full filing
        # documents here; surface recent filing types for review and let deeper
        # MSA/Sam review inspect the filing if needed.
        row["event_flags"] = []
        recent.append(row)
    return {"available": bool(submissions.available), "cik": cik, "filings": recent}


def summarize_symbol(symbol: str, source: str) -> str | None:
    sec = sec_recent_events(symbol)
    news = compute_news_context(symbol)
    lines: list[str] = []
    for filing in sec.get("filings", []) or []:
        form = filing.get("form")
        flags = set(filing.get("event_flags") or [])
        hard = bool(flags & HIGH_RISK_FLAGS)
        # 8-K/Form 4/13D/G are not automatically bad, but are weekend-worthy context.
        if hard or form in {"8-K", "4", "SC 13D", "SC 13G"}:
            why = f"SEC {form} filed {filing.get('filing_date')}"
            if flags:
                why += f" flags={','.join(sorted(flags))}"
            lines.append(why)
    if news.get("binary_event_risk") and news.get("headlines"):
        terms = ",".join(news.get("event_terms") or [])
        title = str((news.get("headlines") or [{}])[0].get("title") or "headline available")
        lines.append(f"News event terms={terms}: {title[:140]}")
    if not lines:
        return None
    return f"- {symbol} ({source}): " + " | ".join(lines[:3])


def main() -> int:
    p = argparse.ArgumentParser(description="Weekend/lightweight MSA SEC/news event watch")
    p.add_argument("--max-symbols", type=int, default=12)
    args = p.parse_args()
    groups = {
        "holding": active_holdings(),
        "watchlist": watchlist(),
        # Recent candidates are useful, but lower priority than owned/watchlist.
        "recent_candidate": recent_candidates(),
    }
    seen: set[str] = set()
    alerts: list[str] = []
    checked = 0
    for source, symbols in groups.items():
        for sym in sorted(symbols):
            if sym in seen:
                continue
            seen.add(sym)
            checked += 1
            if checked > args.max_symbols:
                break
            line = summarize_symbol(sym, source)
            if line:
                alerts.append(line)
        if checked >= args.max_symbols:
            break
    if alerts:
        print(f"Generated: {now_iso()}")
        print(f"SEC freshness status: <= {MAX_AGE_DAYS} days only")
        print("News freshness status: latest provider headlines/context when available")
        print("Verdict: fresh if recent filings/headlines exist; otherwise no actionable weekend event output")
        print("MSA weekend/news watch — material events found")
        print("This is news/SEC context only, not a 15-minute market scan and not a trade instruction.")
        print("\n".join(alerts[:12]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
