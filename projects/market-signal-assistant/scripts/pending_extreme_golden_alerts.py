#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
OUTBOX = ROOT / 'data' / 'extreme-golden' / 'alerts_outbox.jsonl'
RUNTIME = Path('/home/tori/.openclaw/workspace/runtime/local/msa-extreme-golden-alerts')
STATE_PATH = RUNTIME / 'state.json'
MARKET_TZ = ZoneInfo('America/New_York')
REGULAR_MARKET_OPEN = time(9, 30)
REGULAR_MARKET_CLOSE = time(16, 0)


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def is_regular_market_hours(now: datetime | None = None) -> bool:
    local = (now or datetime.now(MARKET_TZ)).astimezone(MARKET_TZ)
    if local.weekday() >= 5:
        return False
    return REGULAR_MARKET_OPEN <= local.time() < REGULAR_MARKET_CLOSE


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


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return default


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    tmp.replace(path)


def alert_key(row: dict[str, Any], idx: int) -> str:
    ticker = str(row.get('ticker') or 'UNKNOWN').upper()
    ts = str(row.get('ts') or '')
    event = str(row.get('event') or row.get('type') or '')
    title = str(row.get('title') or '')
    return f'{idx}:{ticker}:{ts}:{event}:{title}'


def build_alerts(mark: bool = False, limit: int = 5) -> str:
    state = load_json(STATE_PATH, {'sent_keys': []})
    if not is_regular_market_hours():
        state['last_checked_at'] = now_iso()
        state['market_hours_only'] = True
        if mark:
            write_json(STATE_PATH, state)
        return ''
    sent = set(state.get('sent_keys', []))
    rows = read_jsonl(OUTBOX)
    pending: list[tuple[str, dict[str, Any]]] = []
    for idx, row in enumerate(rows):
        key = alert_key(row, idx)
        if key in sent:
            continue
        if row.get('type') != 'instant_notification':
            continue
        if row.get('research_only') is not True or row.get('manual_review_required') is not True:
            continue
        pending.append((key, row))
        if len(pending) >= limit:
            break

    if not pending:
        state['last_checked_at'] = now_iso()
        if mark:
            write_json(STATE_PATH, state)
        return ''

    messages = []
    for key, row in pending:
        msg = str(row.get('message') or row.get('title') or '').strip()
        if not msg:
            continue
        messages.append(msg + '\nObserve-only. Telegram alert delivery only; no trade was placed.')
        if mark:
            sent.add(key)

    state['last_checked_at'] = now_iso()
    state['sent_keys'] = sorted(sent)[-1000:]
    state['outbox_path'] = str(OUTBOX)
    if mark:
        write_json(STATE_PATH, state)

    if not messages:
        return ''
    return 'MSA Extreme Golden alert\n\n' + '\n\n---\n\n'.join(messages)


def main() -> int:
    ap = argparse.ArgumentParser(description='Emit pending Extreme Golden alerts for Telegram delivery.')
    ap.add_argument('--mark-sent', action='store_true', help='record emitted outbox alerts as sent')
    ap.add_argument('--limit', type=int, default=5, help='maximum alerts to emit at once')
    args = ap.parse_args()
    msg = build_alerts(mark=args.mark_sent, limit=max(1, args.limit))
    if msg:
        print(msg)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
