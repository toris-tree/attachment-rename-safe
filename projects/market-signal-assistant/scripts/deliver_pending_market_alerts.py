#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_DIR = Path('/home/tori/.openclaw/workspace/runtime/local/msa-market-alerts')
DELIVERY_DIR = RUNTIME_DIR / 'delivery'
STANDARD_OUTBOX = RUNTIME_DIR / 'standard_alerts_outbox.jsonl'
EXTREME_OUTBOX = ROOT / 'data' / 'extreme-golden' / 'alerts_outbox.jsonl'
STATE_PATH = DELIVERY_DIR / 'delivery_state.json'
LOG_PATH = DELIVERY_DIR / 'delivery.log'

import sys
sys.path.insert(0, str(ROOT / 'scripts'))
from pending_signal_alerts import load_json, now_iso, parse_iso, write_json  # noqa: E402
from pending_extreme_golden_alerts import alert_key as extreme_alert_key  # noqa: E402


PRIORITY_LABELS = {
    1: 'exit-reduce-avoid',
    2: 'material-invalidation',
    3: 'extreme-golden',
    4: 'golden-entry',
    5: 'review',
}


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


def log_line(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as f:
        f.write(f"{datetime.now(timezone.utc).isoformat()} {text}\n")


def standard_entries(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        if not row.get('message'):
            continue
        out.append({
            'id': str(row.get('id') or ''),
            'event_key': str(row.get('event_key') or row.get('id') or ''),
            'priority': int(row.get('priority') or 5),
            'message': str(row.get('message')),
            'target': str(row.get('delivery_target') or '-5180476946'),
            'channel': str(row.get('delivery_channel') or 'telegram'),
            'cooldown_minutes': int(row.get('cooldown_minutes') or 240),
            'created_at': str(row.get('created_at') or ''),
            'observed_at': str(row.get('observed_at') or ''),
            'source_snapshot_id': row.get('source_snapshot_id'),
            'reference_price': row.get('reference_price'),
            'candidate_id': row.get('candidate_id'),
            'holding_id': row.get('holding_id'),
            'source': 'standard',
        })
    return out


def extreme_entries(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        if row.get('type') != 'instant_notification':
            continue
        if row.get('research_only') is not True or row.get('manual_review_required') is not True:
            continue
        msg = str(row.get('message') or row.get('title') or '').strip()
        if not msg:
            continue
        out.append({
            'id': extreme_alert_key(row, idx),
            'event_key': f"extreme:{str(row.get('ticker') or 'UNKNOWN').upper()}:{str(row.get('event') or row.get('type') or 'instant_notification')}",
            'priority': 3,
            'message': 'MSA Extreme Golden alert\n\n' + msg + '\n\nObserve-only. Research/manual-review only; no trade was placed.',
            'target': '-1003746606971',
            'channel': 'telegram',
            'cooldown_minutes': int(row.get('dedupe_minutes') or 24 * 60),
            'created_at': str(row.get('ts') or ''),
            'observed_at': str(row.get('ts') or ''),
            'source_snapshot_id': row.get('source_snapshot_id'),
            'reference_price': row.get('reference_price'),
            'candidate_id': row.get('candidate_id'),
            'holding_id': row.get('holding_id'),
            'source': 'extreme',
        })
    return out


def pending(entries: list[dict[str, Any]], state: dict[str, Any]) -> list[dict[str, Any]]:
    sent_ids = set(state.get('sent_ids', []))
    delivered = state.get('delivered_by_key', {}) if isinstance(state.get('delivered_by_key'), dict) else {}
    ready: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_keys: set[str] = set()
    for entry in entries:
        if entry['id'] in seen_ids or entry['event_key'] in seen_keys:
            continue
        if entry['id'] in sent_ids:
            continue
        prior = delivered.get(entry['event_key'], {})
        last_sent = parse_iso(prior.get('sent_at'))
        if last_sent:
            age_min = (datetime.now(timezone.utc) - last_sent).total_seconds() / 60
            if age_min < entry['cooldown_minutes']:
                continue
        ready.append(entry)
        seen_ids.add(entry['id'])
        seen_keys.add(entry['event_key'])
    ready.sort(key=lambda e: (e['priority'], e.get('observed_at') or e.get('created_at') or '', e['source'], e['event_key']))
    return ready


def send_message(entry: dict[str, Any], openclaw_bin: str, dry_run: bool) -> tuple[bool, str]:
    if dry_run:
        return True, 'dry-run'
    proc = subprocess.run([
        openclaw_bin,
        'message', 'send',
        '--channel', entry['channel'],
        '--target', entry['target'],
        '--message', entry['message'],
        '--silent',
    ], text=True, capture_output=True)
    ok = proc.returncode == 0
    detail = (proc.stdout or proc.stderr or '').strip()
    return ok, detail


def deliver(standard_outbox: Path, extreme_outbox: Path, state_path: Path, log_path: Path, openclaw_bin: str, dry_run: bool) -> dict[str, Any]:
    state = load_json(state_path, {'sent_ids': [], 'delivered_by_key': {}})
    entries = standard_entries(read_jsonl(standard_outbox)) + extreme_entries(read_jsonl(extreme_outbox))
    todo = pending(entries, state)
    if not todo:
        log_line(log_path, f'empty-delivery pending=0 dry_run={str(dry_run).lower()}')
        if not dry_run:
            state['last_checked_at'] = now_iso()
            write_json(state_path, state)
        return {'pending': 0, 'sent': 0, 'items': []}

    sent = 0
    sent_ids = set(state.get('sent_ids', []))
    delivered_by_key = state.get('delivered_by_key', {}) if isinstance(state.get('delivered_by_key'), dict) else {}
    outcomes: list[dict[str, Any]] = []
    for entry in todo:
        ok, detail = send_message(entry, openclaw_bin=openclaw_bin, dry_run=dry_run)
        outcomes.append({'id': entry['id'], 'priority': entry['priority'], 'source': entry['source'], 'ok': ok, 'detail': detail[:240]})
        if not ok:
            log_line(log_path, f"send-failed id={entry['id']} key={entry['event_key']} detail={detail[:240]}")
            continue
        sent += 1
        sent_ids.add(entry['id'])
        delivered_by_key[entry['event_key']] = {
            'sent_at': now_iso(),
            'priority': entry['priority'],
            'source': entry['source'],
            'id': entry['id'],
            'source_snapshot_id': entry.get('source_snapshot_id'),
            'reference_price': entry.get('reference_price'),
            'candidate_id': entry.get('candidate_id'),
            'holding_id': entry.get('holding_id'),
        }
        log_line(log_path, f"sent id={entry['id']} priority={entry['priority']} ({PRIORITY_LABELS.get(entry['priority'], 'unknown')}) source={entry['source']} dry_run={str(dry_run).lower()}")

    state['sent_ids'] = sorted(sent_ids)[-5000:]
    state['delivered_by_key'] = delivered_by_key
    state['last_checked_at'] = now_iso()
    write_json(state_path, state)
    return {'pending': len(todo), 'sent': sent, 'items': outcomes}


def main() -> int:
    ap = argparse.ArgumentParser(description='Deliver pending deterministic MSA market alerts without agent/model turns.')
    ap.add_argument('--standard-outbox', default=str(STANDARD_OUTBOX))
    ap.add_argument('--extreme-outbox', default=str(EXTREME_OUTBOX))
    ap.add_argument('--state', default=str(STATE_PATH))
    ap.add_argument('--log', default=str(LOG_PATH))
    ap.add_argument('--openclaw-bin', default='/home/tori/.nvm/versions/node/v22.22.0/bin/openclaw')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()
    result = deliver(Path(args.standard_outbox), Path(args.extreme_outbox), Path(args.state), Path(args.log), args.openclaw_bin, args.dry_run)
    print(json.dumps({'ok': True, **result}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
