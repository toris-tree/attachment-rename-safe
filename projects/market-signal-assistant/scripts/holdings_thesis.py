#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / 'state' / 'holdings_thesis.jsonl'

from state_layer_utils import append_jsonl, latest_rows, now_iso, read_jsonl, stable_id, with_common_fields


TERMINAL_STATES = {'exited'}


def all_rows(path: Path = STATE_PATH) -> list[dict[str, Any]]:
    return read_jsonl(path)


def latest_by_holding(path: Path = STATE_PATH) -> dict[str, dict[str, Any]]:
    return latest_rows(all_rows(path), 'holding_id')


def latest_active_by_ticker(path: Path = STATE_PATH) -> dict[str, dict[str, Any]]:
    rows = latest_by_holding(path).values()
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        ticker = str(row.get('ticker') or '').upper()
        if not ticker or row.get('status') in TERMINAL_STATES:
            continue
        prev = out.get(ticker)
        if prev is None or str(row.get('updated_at') or row.get('created_at') or '') >= str(prev.get('updated_at') or prev.get('created_at') or ''):
            out[ticker] = row
    return out


def build_holding_id(ticker: str, entry_date: str, source: str) -> str:
    return f'{ticker.upper()}-{entry_date}-{source}'


def add_row(args: argparse.Namespace, path: Path = STATE_PATH) -> dict[str, Any]:
    created_at = args.created_at or now_iso()
    holding_id = args.holding_id or build_holding_id(args.ticker, args.entry_date, args.source)
    row = {
        'holding_id': holding_id,
        'ticker': args.ticker.upper(),
        'status': args.status,
        'source': args.source,
        'entry_date': args.entry_date,
        'entry_price': args.entry_price,
        'position_size_note': args.position_size_note,
        'entry_reason': args.entry_reason or [],
        'original_grade': args.original_grade,
        'expected_hold_window_days': {'min': args.hold_min, 'max': args.hold_max},
        'invalidation_triggers': args.invalidate or [],
        'risk_notes': args.risk_note or [],
        'last_reviewed_at': created_at,
        'current_thesis_state': args.current_thesis_state,
        'review_reason': args.review_reason or 'initial_add',
        'missing_thesis': False,
        'linked_candidate_id': args.linked_candidate_id,
        'closed_at': None,
        'exit_price': None,
        'updated_at': created_at,
    }
    row = with_common_fields(row, 'holding_thesis_added', source_snapshot_id=args.source_snapshot_id, created_at=created_at)
    append_jsonl(path, [row])
    return row


def update_state(args: argparse.Namespace, path: Path = STATE_PATH) -> dict[str, Any]:
    current = latest_active_by_ticker(path).get(args.ticker.upper())
    if not current:
        raise SystemExit(f'no active thesis found for {args.ticker.upper()}')
    created_at = args.created_at or now_iso()
    row = dict(current)
    row.update({
        'status': 'exited' if args.state == 'exited' else current.get('status', 'active'),
        'current_thesis_state': args.state,
        'last_reviewed_at': created_at,
        'review_reason': args.review_reason or 'manual_update',
        'updated_at': created_at,
    })
    row = with_common_fields(row, 'holding_thesis_state_updated', source_snapshot_id=args.source_snapshot_id, created_at=created_at)
    append_jsonl(path, [row])
    return row


def mark_exited(args: argparse.Namespace, path: Path = STATE_PATH) -> dict[str, Any]:
    current = latest_active_by_ticker(path).get(args.ticker.upper())
    if not current:
        raise SystemExit(f'no active thesis found for {args.ticker.upper()}')
    created_at = args.created_at or now_iso()
    row = dict(current)
    row.update({
        'status': 'exited',
        'current_thesis_state': 'exited',
        'closed_at': args.closed_at or created_at,
        'exit_price': args.exit_price,
        'last_reviewed_at': created_at,
        'review_reason': args.review_reason or 'manual_exit',
        'updated_at': created_at,
    })
    row = with_common_fields(row, 'holding_thesis_exited', source_snapshot_id=args.source_snapshot_id, created_at=created_at)
    append_jsonl(path, [row])
    return row


def export_active(path: Path = STATE_PATH) -> dict[str, Any]:
    active = latest_active_by_ticker(path)
    return {
        'schema_version': 1,
        'event_type': 'holdings_thesis_export',
        'created_at': now_iso(),
        'source_snapshot_id': None,
        'rows': list(active.values()),
    }


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description='Append-only holdings thesis tracker.')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_list = sub.add_parser('list')
    p_list.add_argument('--state-path')
    p_show = sub.add_parser('show')
    p_show.add_argument('--ticker', required=True)
    p_show.add_argument('--state-path')

    p_add = sub.add_parser('add')
    p_add.add_argument('--holding-id')
    p_add.add_argument('--ticker', required=True)
    p_add.add_argument('--status', default='active')
    p_add.add_argument('--source', choices=['manual', 'msa_alert', 'import'], required=True)
    p_add.add_argument('--entry-date', required=True)
    p_add.add_argument('--entry-price', type=float, required=True)
    p_add.add_argument('--position-size-note')
    p_add.add_argument('--entry-reason', action='append')
    p_add.add_argument('--original-grade', choices=['GOLDEN', 'EXTREME_GOLDEN', 'MANUAL', 'WATCH'], required=True)
    p_add.add_argument('--hold-min', type=int, required=True)
    p_add.add_argument('--hold-max', type=int, required=True)
    p_add.add_argument('--invalidate', action='append')
    p_add.add_argument('--risk-note', action='append')
    p_add.add_argument('--current-thesis-state', choices=['valid', 'weakening', 'broken', 'exited'], default='valid')
    p_add.add_argument('--review-reason')
    p_add.add_argument('--linked-candidate-id')
    p_add.add_argument('--created-at')
    p_add.add_argument('--source-snapshot-id')
    p_add.add_argument('--state-path')

    p_up = sub.add_parser('update-state')
    p_up.add_argument('--ticker', required=True)
    p_up.add_argument('--state', choices=['valid', 'weakening', 'broken', 'exited'], required=True)
    p_up.add_argument('--review-reason')
    p_up.add_argument('--created-at')
    p_up.add_argument('--source-snapshot-id')
    p_up.add_argument('--state-path')

    p_export = sub.add_parser('export-active')
    p_export.add_argument('--state-path')

    p_exit = sub.add_parser('mark-exited')
    p_exit.add_argument('--ticker', required=True)
    p_exit.add_argument('--exit-price', type=float, required=True)
    p_exit.add_argument('--closed-at')
    p_exit.add_argument('--review-reason')
    p_exit.add_argument('--created-at')
    p_exit.add_argument('--source-snapshot-id')
    p_exit.add_argument('--state-path')
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    path = Path(args.state_path) if getattr(args, 'state_path', None) else STATE_PATH
    if args.cmd == 'list':
        print(json.dumps(list(latest_active_by_ticker(path).values()), indent=2))
    elif args.cmd == 'show':
        rows = [r for r in all_rows(path) if str(r.get('ticker') or '').upper() == args.ticker.upper()]
        print(json.dumps(rows, indent=2))
    elif args.cmd == 'add':
        print(json.dumps(add_row(args, path), indent=2))
    elif args.cmd == 'update-state':
        print(json.dumps(update_state(args, path), indent=2))
    elif args.cmd == 'export-active':
        print(json.dumps(export_active(path), indent=2))
    elif args.cmd == 'mark-exited':
        print(json.dumps(mark_exited(args, path), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
