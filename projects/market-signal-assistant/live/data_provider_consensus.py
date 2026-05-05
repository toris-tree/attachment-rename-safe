"""Provider consensus for observe-only live data providers."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from live.providers.base import ProviderConfig

def compute_provider_consensus(symbol: str) -> dict[str, object]:
    cfg = ProviderConfig(ROOT / "config" / "data_providers.json")
    enabled = sorted(name for name in cfg.providers if cfg.provider_enabled(name))
    price_enabled = [name for name in enabled if cfg.data_type(name) == "price"]
    return {
        "symbol": symbol.upper(),
        "status": "REAL_PROVIDERS_ENABLED" if cfg.external_calls_enabled else "EXTERNAL_CALLS_DISABLED",
        "provider_conflict": False,
        "confidence": 70.0 if price_enabled and cfg.external_calls_enabled else 50.0,
        "external_calls_enabled": cfg.external_calls_enabled,
        "fail_closed": cfg.fail_closed,
        "enabled_providers": enabled,
        "price_providers": price_enabled,
    }
