"""Event context derived from currently enabled no-key sources."""
from __future__ import annotations

from live.news_context import compute_news_context


def compute_event_context(symbol: str, news_context: dict[str, object] | None = None) -> dict[str, object]:
    news = news_context or compute_news_context(symbol)
    events = []
    if news.get("binary_event_risk"):
        events.append({"type": "news_event_risk", "terms": news.get("event_terms", []), "source": "gdelt"})
    return {
        "symbol": symbol.upper(),
        "available": bool(news.get("available")),
        "binary_event_window": bool(events),
        "event_mode": bool(events),
        "events": events,
        "source_status": news.get("status"),
    }
