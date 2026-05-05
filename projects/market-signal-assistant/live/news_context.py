"""News context from no-key GDELT.

News is informational/observe-only. Provider errors or stale cache become an
explicit unavailable context instead of quietly becoming "no news".
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from live.providers.base import ProviderConfig
from live.providers.gdelt import GdeltProvider, parse_articles
from live.provider_health import record_provider_result


EVENT_TERMS = (
    "earnings", "guidance", "lawsuit", "sec", "investigation", "merger",
    "acquisition", "bankruptcy", "offering", "downgrade", "upgrade", "recall",
)


def compute_news_context(symbol: str) -> dict[str, object]:
    sym = symbol.upper()
    cfg = ProviderConfig(ROOT / "config" / "data_providers.json")
    if not cfg.external_calls_enabled or not cfg.provider_enabled("gdelt"):
        return {"status": "DATA_BLOCKED", "available": False, "symbol": sym, "binary_event_risk": False, "headlines": [], "reason": "gdelt_unavailable"}

    # Keep the GDELT query deliberately simple. Complex quoted OR queries can
    # produce non-JSON error bodies, which this layer correctly treats as
    # unavailable; simpler ticker+stock searches are more reliable for no-key
    # context.
    result = GdeltProvider(cfg).news_mentions(f"{sym} stock", maxrecords=10)
    record_provider_result(result)
    articles = parse_articles(result)
    if not result.available:
        return {
            "status": "DATA_BLOCKED",
            "available": False,
            "symbol": sym,
            "binary_event_risk": False,
            "headlines": [],
            "provider_status": result.status,
            "error": result.error,
            "cached": result.cached,
            "stale": result.stale,
        }

    titles = [str(a.get("title") or "") for a in articles]
    joined = " ".join(titles).lower()
    event_hits = sorted({term for term in EVENT_TERMS if term in joined})
    return {
        "status": "OK",
        "available": True,
        "symbol": sym,
        "binary_event_risk": bool(event_hits),
        "event_terms": event_hits,
        "headlines": articles[:5],
        "provider": "gdelt",
        "cached": result.cached,
        "fetched_at": result.fetched_at,
    }
