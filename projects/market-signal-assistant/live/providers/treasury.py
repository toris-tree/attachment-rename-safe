from __future__ import annotations
from .base import CachedHttpProvider, ProviderResult


class TreasuryCsvProvider(CachedHttpProvider):
    provider_name = "treasury_csv"

    def daily_treasury_rates(self) -> ProviderResult:
        # Disabled by default until a stable endpoint/shape is selected in config.
        return self.get_csv("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml", params={"data": "daily_treasury_real_long_term_rate"})
