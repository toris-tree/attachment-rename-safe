from __future__ import annotations
from urllib.parse import quote
from .base import CachedHttpProvider, ProviderResult


class YahooChartProvider(CachedHttpProvider):
    provider_name = "yahoo_chart"

    def candles(self, symbol: str, range_: str = "6mo", interval: str = "1d") -> ProviderResult:
        s = quote(symbol.upper())
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{s}"
        return self.get_json(url, params={"range": range_, "interval": interval})

    def chart_events(self, symbol: str, range_: str = "6mo", interval: str = "1d") -> ProviderResult:
        s = quote(symbol.upper())
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{s}"
        return self.get_json(url, params={"range": range_, "interval": interval, "events": "div,splits,earn"})


def parse_yahoo_candles(result: ProviderResult) -> list[dict]:
    if not getattr(result, "available", getattr(result, "ok", False)) or not result.data:
        return []
    chart = result.data.get("chart", {})
    if chart.get("error"):
        return []
    rows = chart.get("result") or []
    if not rows:
        return []
    row = rows[0]
    timestamps = row.get("timestamp") or []
    quote = (row.get("indicators", {}).get("quote") or [{}])[0]
    out = []
    for i, ts in enumerate(timestamps):
        close = (quote.get("close") or [None] * len(timestamps))[i]
        if close is None:
            continue
        out.append({
            "ts": ts,
            "open": (quote.get("open") or [None] * len(timestamps))[i],
            "high": (quote.get("high") or [None] * len(timestamps))[i],
            "low": (quote.get("low") or [None] * len(timestamps))[i],
            "close": close,
            "volume": (quote.get("volume") or [None] * len(timestamps))[i],
        })
    return out


def parse_yahoo_events(result: ProviderResult) -> dict[str, list[dict]]:
    if not getattr(result, "available", getattr(result, "ok", False)) or not result.data:
        return {"dividends": [], "splits": [], "earnings": []}
    rows = result.data.get("chart", {}).get("result") or []
    if not rows:
        return {"dividends": [], "splits": [], "earnings": []}
    events = rows[0].get("events") or {}
    return {
        "dividends": list((events.get("dividends") or {}).values()),
        "splits": list((events.get("splits") or {}).values()),
        "earnings": list((events.get("earnings") or {}).values()),
    }
