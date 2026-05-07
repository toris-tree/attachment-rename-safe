from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from .base import CachedHttpProvider, ProviderResult


class MassiveProvider(CachedHttpProvider):
    provider_name = "massive"
    base_url = "https://api.massive.com"

    def _headers(self) -> dict[str, str]:
        key = self.config.api_key(self.provider_name) or ""
        return {"Authorization": f"Bearer {key}"} if key else {}

    def aggregates(
        self,
        symbol: str,
        from_date: str | None = None,
        to_date: str | None = None,
        multiplier: int = 1,
        timespan: str = "day",
        limit: int = 50000,
    ) -> ProviderResult:
        to_date = to_date or datetime.now(timezone.utc).date().isoformat()
        from_date = from_date or (datetime.now(timezone.utc).date() - timedelta(days=220)).isoformat()
        s = quote(symbol.upper())
        url = f"{self.base_url}/v2/aggs/ticker/{s}/range/{multiplier}/{quote(timespan)}/{quote(from_date)}/{quote(to_date)}"
        return self.get_json(
            url,
            headers=self._headers(),
            params={"adjusted": "true", "sort": "asc", "limit": str(limit)},
        )

    def previous_close(self, symbol: str) -> ProviderResult:
        s = quote(symbol.upper())
        url = f"{self.base_url}/v2/aggs/ticker/{s}/prev"
        return self.get_json(url, headers=self._headers(), params={"adjusted": "true"})

    def snapshot(self, symbol: str) -> ProviderResult:
        s = quote(symbol.upper())
        url = f"{self.base_url}/v2/snapshot/locale/us/markets/stocks/tickers/{s}"
        return self.get_json(url, headers=self._headers())

    def ticker_details(self, symbol: str) -> ProviderResult:
        s = quote(symbol.upper())
        url = f"{self.base_url}/v3/reference/tickers/{s}"
        return self.get_json(url, headers=self._headers())


def parse_massive_aggs(result: ProviderResult) -> list[dict]:
    if not getattr(result, "available", getattr(result, "ok", False)) or not isinstance(result.data, dict):
        return []
    rows = result.data.get("results") or []
    out: list[dict] = []
    for row in rows:
        try:
            out.append({
                "ts": int(row["t"]) / 1000,
                "open": float(row["o"]),
                "high": float(row["h"]),
                "low": float(row["l"]),
                "close": float(row["c"]),
                "volume": int(float(row.get("v") or 0)),
                "vwap": float(row["vw"]) if row.get("vw") is not None else None,
                "transactions": int(row["n"]) if row.get("n") is not None else None,
            })
        except (KeyError, TypeError, ValueError):
            continue
    return out


def parse_massive_snapshot(result: ProviderResult) -> dict:
    if not getattr(result, "available", getattr(result, "ok", False)) or not isinstance(result.data, dict):
        return {}
    ticker = result.data.get("ticker") if isinstance(result.data.get("ticker"), dict) else {}
    last_quote = ticker.get("lastQuote") if isinstance(ticker.get("lastQuote"), dict) else {}
    day = ticker.get("day") if isinstance(ticker.get("day"), dict) else {}
    prev_day = ticker.get("prevDay") if isinstance(ticker.get("prevDay"), dict) else {}
    return {
        "bid": last_quote.get("p"),
        "ask": last_quote.get("P"),
        "bid_size": last_quote.get("s"),
        "ask_size": last_quote.get("S"),
        "day": day,
        "prev_day": prev_day,
    }


def parse_massive_ticker_details(result: ProviderResult) -> dict:
    if not getattr(result, "available", getattr(result, "ok", False)) or not isinstance(result.data, dict):
        return {}
    row = result.data.get("results") if isinstance(result.data.get("results"), dict) else {}
    return {
        "exchange": row.get("primary_exchange"),
        "market_cap": row.get("market_cap"),
        "name": row.get("name"),
        "type": row.get("type"),
        "active": row.get("active"),
    }
