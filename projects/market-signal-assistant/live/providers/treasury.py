from __future__ import annotations
from .base import CachedHttpProvider, ProviderResult
from datetime import datetime, timezone


class TreasuryCsvProvider(CachedHttpProvider):
    provider_name = "treasury_csv"

    def daily_treasury_rates(self, year: int | None = None) -> ProviderResult:
        year = year or datetime.now(timezone.utc).year
        return self.get_csv(
            f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{year}/all",
            params={"type": "daily_treasury_yield_curve", "field_tdr_date_value": year, "page": "", "_format": "csv"},
        )


def parse_latest_yield_curve(result: ProviderResult) -> dict | None:
    if not getattr(result, "available", getattr(result, "ok", False)) or not isinstance(result.data, list):
        return None
    for row in result.data:
        try:
            return {
                "date": row.get("Date"),
                "3m": float(row.get("3 Mo") or 0),
                "2y": float(row.get("2 Yr") or 0),
                "10y": float(row.get("10 Yr") or 0),
                "30y": float(row.get("30 Yr") or 0),
            }
        except (TypeError, ValueError):
            continue
    return None
