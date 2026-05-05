"""Lightweight provider health scoring for fail-closed research contexts."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from common import STATE_DIR
from live.providers.base import FetchResult, utc_now_iso

HEALTH_PATH = STATE_DIR / "provider_health.json"


def _load() -> dict[str, Any]:
    if not HEALTH_PATH.exists():
        return {"providers": {}}
    try:
        return json.loads(HEALTH_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"providers": {}}


def _save(data: dict[str, Any]) -> None:
    HEALTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    HEALTH_PATH.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def record_provider_result(result: FetchResult | None) -> None:
    if result is None or not result.provider:
        return
    data = _load()
    providers = data.setdefault("providers", {})
    row = providers.setdefault(result.provider, {"successes": 0, "failures": 0, "consecutive_failures": 0})
    row["last_checked_at"] = utc_now_iso()
    row["last_status"] = result.status
    row["last_error"] = result.error
    row["last_cached"] = result.cached
    row["last_stale"] = result.stale
    if result.available:
        row["successes"] = int(row.get("successes", 0)) + 1
        row["consecutive_failures"] = 0
        row["last_success_at"] = utc_now_iso()
    else:
        row["failures"] = int(row.get("failures", 0)) + 1
        row["consecutive_failures"] = int(row.get("consecutive_failures", 0)) + 1
    _save(data)


def provider_health_summary() -> dict[str, Any]:
    data = _load()
    providers = data.get("providers", {})
    rows = []
    for name, row in sorted(providers.items()):
        failures = int(row.get("failures", 0))
        successes = int(row.get("successes", 0))
        total = failures + successes
        fail_rate = failures / total if total else 0.0
        consecutive = int(row.get("consecutive_failures", 0))
        if consecutive >= 3 or fail_rate >= 0.5:
            status = "FLAKY"
            score = 45.0
        elif consecutive > 0 or fail_rate >= 0.2:
            status = "DEGRADED"
            score = 70.0
        else:
            status = "OK"
            score = 95.0 if total else 80.0
        rows.append({"provider": name, "status": status, "health_score": score, **row})
    overall = "OK"
    if any(r["status"] == "FLAKY" for r in rows):
        overall = "FLAKY"
    elif any(r["status"] == "DEGRADED" for r in rows):
        overall = "DEGRADED"
    return {"status": overall, "providers": rows, "path": str(HEALTH_PATH)}
