from __future__ import annotations
import json
from pathlib import Path
from live.providers.http_client import ProviderConfig
from live.context.price_context import build as price_context
from live.context.data_provider_consensus import assess


def write_config(tmp_path: Path) -> Path:
    p = tmp_path / "data_providers.json"
    p.write_text(json.dumps({
        "external_calls_enabled": False,
        "fail_closed": True,
        "cache_dir": str(tmp_path / "cache"),
        "timeout_seconds": 1,
        "retries": 0,
        "default_cache_ttl_seconds": 60,
        "stale_after_seconds": {"price": 60},
        "providers": {
            "yahoo_chart": {"enabled": True, "cache_ttl_seconds": 60, "data_type": "price"},
            "stooq": {"enabled": True, "cache_ttl_seconds": 60, "data_type": "price"}
        }
    }), encoding="utf-8")
    return p


def test_price_context_blocks_without_provider_data(tmp_path):
    ctx = price_context("MSFT", ProviderConfig(write_config(tmp_path)))
    assert ctx["available"] is False
    assert ctx["status"] == "DATA_BLOCKED"
    assert ctx["confidence"] == 0.0


def test_consensus_blocks_golden_without_price_macro():
    assert assess([])["golden_allowed"] is False
    assert assess([])["ok_to_auto_apply"] is False
