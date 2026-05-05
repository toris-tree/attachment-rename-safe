from __future__ import annotations
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from live.providers.http_client import HttpClient, ProviderConfig


def write_config(tmp_path: Path, external: bool = False, stale_after: int = 60) -> Path:
    p = tmp_path / "data_providers.json"
    p.write_text(json.dumps({
        "external_calls_enabled": external,
        "fail_closed": True,
        "cache_dir": str(tmp_path / "cache"),
        "timeout_seconds": 1,
        "retries": 0,
        "default_cache_ttl_seconds": 60,
        "stale_after_seconds": {"price": stale_after},
        "providers": {"yahoo_chart": {"enabled": True, "cache_ttl_seconds": 60, "data_type": "price"}}
    }), encoding="utf-8")
    return p


def test_external_disabled_no_cache_fails_closed(tmp_path):
    cfg = ProviderConfig(write_config(tmp_path, external=False))
    r = HttpClient(cfg, "yahoo_chart").fetch_json("https://example.invalid/data")
    assert not r.ok
    assert r.status == "external_calls_disabled"
    assert r.stale is True
    assert r.data is None


def test_fresh_cache_used_when_external_disabled(tmp_path):
    cfg = ProviderConfig(write_config(tmp_path, external=False))
    c = HttpClient(cfg, "yahoo_chart")
    p = c.cache_path("https://example.invalid/data")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "data": "{\"ok\": true}"}), encoding="utf-8")
    r = c.fetch_json("https://example.invalid/data")
    assert r.ok
    assert r.cached
    assert not r.stale
    assert r.data == {"ok": True}


def test_stale_cache_not_silently_usable(tmp_path):
    cfg = ProviderConfig(write_config(tmp_path, external=False, stale_after=1))
    c = HttpClient(cfg, "yahoo_chart")
    p = c.cache_path("https://example.invalid/data")
    p.parent.mkdir(parents=True, exist_ok=True)
    old = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    p.write_text(json.dumps({"fetched_at": old, "data": "{\"ok\": true}"}), encoding="utf-8")
    r = c.fetch_json("https://example.invalid/data")
    assert not r.ok
    assert r.stale
    assert r.data == "{\"ok\": true}"
