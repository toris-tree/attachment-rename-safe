from __future__ import annotations
from .base import CachedHttpProvider, ProviderResult


class GdeltProvider(CachedHttpProvider):
    provider_name = "gdelt"

    def news_mentions(self, query: str, maxrecords: int = 20) -> ProviderResult:
        return self.get_json(
            "https://api.gdeltproject.org/api/v2/doc/doc",
            params={"query": query, "mode": "ArtList", "format": "json", "maxrecords": int(maxrecords), "sort": "HybridRel"},
        )


def parse_articles(result: ProviderResult) -> list[dict]:
    if not getattr(result, "available", getattr(result, "ok", False)) or not isinstance(result.data, dict):
        return []
    articles = result.data.get("articles") or []
    out = []
    for a in articles:
        out.append({
            "title": a.get("title"),
            "url": a.get("url"),
            "domain": a.get("domain"),
            "seen_at": a.get("seendate"),
            "source_country": a.get("sourcecountry"),
        })
    return [x for x in out if x.get("title") or x.get("url")]
