from __future__ import annotations
from urllib.parse import quote
from .base import CachedHttpProvider, ProviderResult

class FredProvider(CachedHttpProvider):
    provider_name = "fred"
    def series(self, series_id: str) -> ProviderResult:
        key = self.config.api_key(self.provider_name) or ""
        url = f"https://api.stlouisfed.org/fred/series/observations?series_id={quote(series_id)}&api_key={quote(key)}&file_type=json&sort_order=desc&limit=5"
        return self.get_json(url)

class FmpProvider(CachedHttpProvider):
    provider_name = "fmp"
    def profile(self, symbol: str) -> ProviderResult:
        key = self.config.api_key(self.provider_name) or ""
        url = f"https://financialmodelingprep.com/api/v3/profile/{quote(symbol.upper())}?apikey={quote(key)}"
        return self.get_json(url)

class AlphaVantageProvider(CachedHttpProvider):
    provider_name = "alpha_vantage"
    def overview(self, symbol: str) -> ProviderResult:
        key = self.config.api_key(self.provider_name) or ""
        url = f"https://www.alphavantage.co/query?function=OVERVIEW&symbol={quote(symbol.upper())}&apikey={quote(key)}"
        return self.get_json(url)

class FinnhubProvider(CachedHttpProvider):
    provider_name = "finnhub"
    def company_news(self, symbol: str, frm: str, to: str) -> ProviderResult:
        key = self.config.api_key(self.provider_name) or ""
        url = f"https://finnhub.io/api/v1/company-news?symbol={quote(symbol.upper())}&from={quote(frm)}&to={quote(to)}&token={quote(key)}"
        return self.get_json(url)
