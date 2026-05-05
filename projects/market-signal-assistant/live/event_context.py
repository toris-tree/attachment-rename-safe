"""Event context derived from currently enabled no-key sources."""
from __future__ import annotations

from live.news_context import compute_news_context
from live.sec_filings_context import compute_sec_filings_context
from live.corporate_actions_context import compute_corporate_actions_context


def compute_event_context(symbol: str, news_context: dict[str, object] | None = None) -> dict[str, object]:
    news = news_context or compute_news_context(symbol)
    sec = compute_sec_filings_context(symbol)
    corp = compute_corporate_actions_context(symbol)
    events = []
    if news.get("binary_event_risk"):
        events.append({"type": "news_event_context", "terms": news.get("event_terms", []), "source": "gdelt", "hard_blocker": False})
    if sec.get("binary_event_risk"):
        events.append({"type": "sec_filing_event_risk", "flags": sec.get("event_flags", []), "source": "SEC"})
    if corp.get("blockers"):
        events.append({"type": "corporate_action_or_earnings_risk", "blockers": corp.get("blockers", []), "source": "yahoo_chart"})
    return {
        "symbol": symbol.upper(),
        "available": bool(news.get("available") or sec.get("available") or corp.get("available")),
        "binary_event_window": bool(sec.get("binary_event_risk") or corp.get("blockers")),
        "event_mode": bool(events),
        "events": events,
        "source_status": {"news": news.get("status"), "sec": sec.get("status"), "corporate_actions": corp.get("status")},
        "sec": sec,
        "corporate_actions": corp,
        "blockers": sorted(set(corp.get("blockers", []))),
    }
