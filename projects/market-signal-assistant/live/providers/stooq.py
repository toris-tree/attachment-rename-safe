from __future__ import annotations
from urllib.parse import quote
from .base import CachedHttpProvider, ProviderResult


class StooqProvider(CachedHttpProvider):
    provider_name = "stooq"

    def candles(self, symbol: str) -> ProviderResult:
        stooq_symbol = symbol.lower()
        if "." not in stooq_symbol:
            stooq_symbol = f"{stooq_symbol}.us"
        url = "https://stooq.com/q/d/l/"
        return self.get_csv(url, params={"s": quote(stooq_symbol), "i": "d"})


def parse_stooq_candles(result: ProviderResult) -> list[dict]:
    if not getattr(result, "available", getattr(result, "ok", False)) or not isinstance(result.data, list):
        return []
    out = []
    for row in result.data:
        try:
            out.append({
                "date": row.get("Date"),
                "open": float(row["Open"]),
                "high": float(row["High"]),
                "low": float(row["Low"]),
                "close": float(row["Close"]),
                "volume": int(float(row.get("Volume") or 0)),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return out
