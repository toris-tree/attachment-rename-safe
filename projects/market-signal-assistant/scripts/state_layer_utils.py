#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = 1


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def append_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open('a', encoding='utf-8') as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + '\n')
            count += 1
    return count


def with_common_fields(row: dict[str, Any], event_type: str, source_snapshot_id: str | None = None, created_at: str | None = None) -> dict[str, Any]:
    out = dict(row)
    out['schema_version'] = SCHEMA_VERSION
    out['event_type'] = event_type
    out['created_at'] = created_at or now_iso()
    out['source_snapshot_id'] = source_snapshot_id
    return out


def latest_rows(rows: list[dict[str, Any]], key_field: str, updated_field: str = 'updated_at') -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row.get(key_field) or '').strip()
        if not key:
            continue
        prev = latest.get(key)
        ts = str(row.get(updated_field) or row.get('created_at') or '')
        prev_ts = str(prev.get(updated_field) or prev.get('created_at') or '') if prev else ''
        if prev is None or ts >= prev_ts:
            latest[key] = row
    return latest


def stable_id(*parts: Any) -> str:
    clean = [str(p).strip() for p in parts if str(p).strip()]
    base = '|'.join(clean)
    return hashlib.sha256(base.encode('utf-8')).hexdigest()[:16]


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    tmp.replace(path)
