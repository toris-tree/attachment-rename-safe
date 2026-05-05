"""Provider consensus for observe-only live data providers."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from live.providers.base import ProviderConfig
from live.provider_health import provider_health_summary


def _price_provider_conflict(health: dict[str, object], price_providers: list[str]) -> bool:
    """Only price-provider flakiness should hard-block price/signal data health.

    News or optional context providers can be degraded without making live price
    data unavailable. Their issues remain visible in provider health/context.
    """
    price_provider_set = set(price_providers)
    for row in health.get("providers", []) or []:
        if not isinstance(row, dict):
            continue
        if row.get("provider") in price_provider_set and row.get("status") == "FLAKY":
            return True
    return False


def compute_provider_consensus(symbol: str) -> dict[str, object]:
    cfg = ProviderConfig(ROOT / "config" / "data_providers.json")
    enabled = sorted(name for name in cfg.providers if cfg.provider_enabled(name))
    price_enabled = [name for name in enabled if cfg.data_type(name) == "price"]
    health = provider_health_summary()
    provider_conflict = _price_provider_conflict(health, price_enabled)
    return {
        "symbol": symbol.upper(),
        "status": "REAL_PROVIDERS_ENABLED" if cfg.external_calls_enabled else "EXTERNAL_CALLS_DISABLED",
        "provider_conflict": provider_conflict,
        "confidence": 45.0 if provider_conflict else (70.0 if price_enabled and cfg.external_calls_enabled else 50.0),
        "external_calls_enabled": cfg.external_calls_enabled,
        "fail_closed": cfg.fail_closed,
        "enabled_providers": enabled,
        "price_providers": price_enabled,
        "health": health,
    }
