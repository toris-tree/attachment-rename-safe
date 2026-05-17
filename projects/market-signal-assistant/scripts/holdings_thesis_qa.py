#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
THESIS_PATH = ROOT / 'state' / 'holdings_thesis.jsonl'
QA_PATH = ROOT / 'state' / 'holdings_thesis_qa.jsonl'
HOLDINGS_PATH = ROOT / 'holdings' / 'holdings.json'

import sys
sys.path.insert(0, str(ROOT / 'scripts'))
from holdings_thesis import latest_active_by_ticker  # noqa: E402
from pending_signal_alerts import load_active_holdings  # noqa: E402
from state_layer_utils import append_jsonl, now_iso, read_jsonl, with_common_fields  # noqa: E402


def latest_missing_by_ticker(path: Path = QA_PATH) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in read_jsonl(path):
        ticker = str(row.get('ticker') or '').upper()
        if not ticker:
            continue
        prev = out.get(ticker)
        ts = str(row.get('created_at') or '')
        if prev is None or ts >= str(prev.get('created_at') or ''):
            out[ticker] = row
    return out


def audit_missing(thesis_path: Path = THESIS_PATH, qa_path: Path = QA_PATH, source_snapshot_id: str | None = None) -> dict[str, Any]:
    active_holdings = set(load_active_holdings())
    theses = latest_active_by_ticker(thesis_path)
    prior = latest_missing_by_ticker(qa_path)
    today = datetime.now(timezone.utc).date().isoformat()
    rows: list[dict[str, Any]] = []
    for ticker in sorted(active_holdings):
        if ticker in theses:
            continue
        prior_row = prior.get(ticker)
        prior_date = str(prior_row.get('created_at') or '')[:10] if prior_row else None
        if prior_date == today and str(prior_row.get('status') or '') == 'missing':
            continue
        row = {
            'ticker': ticker,
            'status': 'missing',
            'severity': 'qa_only',
            'reason': 'active holding has no current thesis row',
            'updated_at': now_iso(),
        }
        rows.append(with_common_fields(row, 'holding_thesis_missing', source_snapshot_id=source_snapshot_id))
    if rows:
        append_jsonl(qa_path, rows)
    return {'missing_logged': len(rows), 'active_holdings': len(active_holdings), 'active_theses': len(theses)}


def summarize(qa_path: Path = QA_PATH) -> dict[str, Any]:
    latest = latest_missing_by_ticker(qa_path)
    missing = sorted([ticker for ticker, row in latest.items() if row.get('status') == 'missing'])
    return {
        'schema_version': 1,
        'event_type': 'holdings_thesis_qa_summary',
        'created_at': now_iso(),
        'source_snapshot_id': None,
        'missing_count': len(missing),
        'missing_tickers': missing,
    }


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description='QA-only holdings thesis coverage audit.')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p_audit = sub.add_parser('audit-missing')
    p_audit.add_argument('--thesis-path')
    p_audit.add_argument('--qa-path')
    p_audit.add_argument('--source-snapshot-id')
    p_sum = sub.add_parser('summarize')
    p_sum.add_argument('--qa-path')
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    thesis_path = Path(args.thesis_path) if getattr(args, 'thesis_path', None) else THESIS_PATH
    qa_path = Path(args.qa_path) if getattr(args, 'qa_path', None) else QA_PATH
    if args.cmd == 'audit-missing':
        print(json.dumps(audit_missing(thesis_path, qa_path, args.source_snapshot_id), indent=2))
    elif args.cmd == 'summarize':
        print(json.dumps(summarize(qa_path), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
