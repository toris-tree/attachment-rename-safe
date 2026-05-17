#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / 'state' / 'alert_outcomes.jsonl'
DELIVERY_STATE = Path('/home/tori/.openclaw/workspace/runtime/local/msa-market-alerts/delivery/delivery_state.json')
PRICE_FIXTURE_DEFAULT = ROOT / 'tests' / 'fixtures' / 'phase2' / 'price_updates.json'
WEEKLY_DIR = ROOT / 'reports' / 'weekly_outcome_review'
WINDOWS = {'1d': 1, '3d': 3, '7d': 7, '30d': 30}

import sys
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
from common import ENGINE_DB, connect  # noqa: E402
from pending_signal_alerts import load_json, parse_iso  # noqa: E402
from state_layer_utils import append_jsonl, latest_rows, now_iso, read_jsonl, stable_id, with_common_fields


def latest_by_alert(path: Path = STATE_PATH) -> dict[str, dict[str, Any]]:
    return latest_rows(read_jsonl(path), 'alert_id')


def empty_windows() -> dict[str, Any]:
    return {k: {'checked_at': None, 'price': None, 'return_pct': None, 'max_gain_pct': None, 'max_drawdown_pct': None, 'verdict': None} for k in WINDOWS}


def infer_alert_type(event_key: str, priority: int) -> tuple[str, str]:
    if event_key.startswith('exit-reduce-avoid:'):
        return 'exit', 'EXIT_REDUCE_AVOID'
    if event_key.startswith('material-invalidation:') or event_key.startswith('stale-blocked:'):
        return 'blocked', 'BLOCKED'
    if priority == 3 or event_key.startswith('extreme:'):
        return 'entry', 'EXTREME_GOLDEN'
    if priority == 4 or event_key.startswith('golden-entry:'):
        return 'entry', 'GOLDEN_ENTRY'
    return 'avoid', 'REVIEW'


def seed_from_delivered_alerts(delivery_state_path: Path = DELIVERY_STATE, out_path: Path = STATE_PATH) -> dict[str, Any]:
    state = load_json(delivery_state_path, {})
    delivered = state.get('delivered_by_key', {}) if isinstance(state.get('delivered_by_key'), dict) else {}
    existing = latest_by_alert(out_path)
    rows: list[dict[str, Any]] = []
    for event_key, meta in delivered.items():
        alert_id = f"alert-{meta.get('id') or stable_id(event_key, meta.get('sent_at'))}"
        if alert_id in existing:
            continue
        alert_type, grade = infer_alert_type(event_key, int(meta.get('priority') or 5))
        ticker = event_key.split(':')[1] if ':' in event_key else 'UNKNOWN'
        sent_at = str(meta.get('sent_at') or now_iso())
        row = {
            'alert_id': alert_id,
            'ticker': ticker,
            'alert_type': alert_type,
            'grade': grade,
            'alerted_at': sent_at,
            'reference_price': meta.get('reference_price'),
            'candidate_id': meta.get('candidate_id'),
            'holding_id': meta.get('holding_id'),
            'tracking_windows': empty_windows(),
            'entry_quality': 'unknown',
            'risk_quality': 'unknown',
            'final_verdict': 'pending',
            'notes': [],
            'delivered_message_id': meta.get('id'),
            'reference_snapshot_observed_at': None,
            'suppressed_duplicates_count': 0,
            'stale_blocked_context': alert_type == 'blocked',
            'window_status': 'pending',
            'updated_at': sent_at,
        }
        rows.append(with_common_fields(row, 'alert_outcome_seeded', source_snapshot_id=meta.get('source_snapshot_id'), created_at=sent_at))
    if rows:
        append_jsonl(out_path, rows)
    return {'seeded': len(rows)}


def fixture_prices(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding='utf-8'))
    if isinstance(data, dict):
        return data
    return {}


def engine_price_at_or_after(ticker: str, target: datetime) -> tuple[float | None, str | None]:
    with connect(ENGINE_DB) as con:
        rows = con.execute(
            'SELECT observed_at, state_vector_json FROM state_snapshots WHERE symbol=? AND datetime(observed_at) >= datetime(?) ORDER BY datetime(observed_at) ASC LIMIT 1',
            (ticker, target.isoformat().replace('+00:00', 'Z')),
        ).fetchall()
    for row in rows:
        observed_at = row['observed_at']
        try:
            sv = json.loads(row['state_vector_json'] or '{}')
        except Exception:
            sv = {}
        contexts = sv.get('contexts', {}) if isinstance(sv.get('contexts'), dict) else {}
        price = contexts.get('price', {}) if isinstance(contexts.get('price'), dict) else {}
        latest_close = price.get('latest_close')
        if isinstance(latest_close, (int, float)):
            return float(latest_close), str(observed_at)
    return None, None


def apply_window(outcome: dict[str, Any], window_name: str, price: float, checked_at: str) -> dict[str, Any]:
    row = dict(outcome)
    tracking = json.loads(json.dumps(row.get('tracking_windows') or empty_windows()))
    ref = row.get('reference_price')
    return_pct = None
    if isinstance(ref, (int, float)) and ref:
        return_pct = round(((price - ref) / ref) * 100, 4)
    window = tracking.get(window_name, {})
    window.update({
        'checked_at': checked_at,
        'price': price,
        'return_pct': return_pct,
        'max_gain_pct': return_pct,
        'max_drawdown_pct': return_pct,
        'verdict': 'recorded',
    })
    tracking[window_name] = window
    row['tracking_windows'] = tracking
    row['updated_at'] = checked_at
    if all((tracking[w].get('checked_at') for w in WINDOWS)):
        row['window_status'] = 'complete'
    return row


def update_due(out_path: Path = STATE_PATH, price_fixture: Path | None = None, now: datetime | None = None) -> dict[str, Any]:
    now_dt = now or datetime.now(timezone.utc)
    latest = latest_by_alert(out_path)
    fixture = fixture_prices(price_fixture or PRICE_FIXTURE_DEFAULT)
    writes: list[dict[str, Any]] = []
    updated = 0
    for row in latest.values():
        alerted = parse_iso(row.get('alerted_at'))
        if not alerted:
            continue
        current = row
        changed = False
        for window_name, days in WINDOWS.items():
            existing = ((current.get('tracking_windows') or {}).get(window_name) or {})
            if existing.get('checked_at'):
                continue
            due = alerted + timedelta(days=days)
            if due > now_dt:
                continue
            ticker = str(current.get('ticker') or '').upper()
            price = None
            checked_at = now_dt.isoformat().replace('+00:00', 'Z')
            fixture_row = (fixture.get(ticker, {}) if isinstance(fixture.get(ticker, {}), dict) else {})
            if fixture_row:
                info = fixture_row.get(window_name) or {}
                if isinstance(info, dict) and isinstance(info.get('price'), (int, float)):
                    price = float(info['price'])
                    checked_at = str(info.get('checked_at') or checked_at)
            if price is None:
                price, observed = engine_price_at_or_after(ticker, due)
                checked_at = observed or checked_at
            if price is None:
                continue
            if current.get('reference_price') is None:
                current['reference_price'] = price
            current = apply_window(current, window_name, price, checked_at)
            changed = True
        if changed:
            writes.append(with_common_fields(current, 'alert_outcome_window_updated', source_snapshot_id=current.get('source_snapshot_id')))
            updated += 1
    if writes:
        append_jsonl(out_path, writes)
    return {'updated': updated}


def summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    useful = false_positive = good_exit = missed_exit = early = late = 0
    gains: list[float] = []
    drawdowns: list[float] = []
    for row in rows:
        verdict = row.get('final_verdict')
        if verdict == 'useful': useful += 1
        elif verdict == 'false_positive': false_positive += 1
        elif verdict == 'good_exit': good_exit += 1
        elif verdict == 'missed_exit': missed_exit += 1
        eq = row.get('entry_quality')
        if eq == 'early': early += 1
        elif eq == 'late': late += 1
        for window in (row.get('tracking_windows') or {}).values():
            if isinstance(window.get('max_gain_pct'), (int, float)):
                gains.append(float(window['max_gain_pct']))
            if isinstance(window.get('max_drawdown_pct'), (int, float)):
                drawdowns.append(float(window['max_drawdown_pct']))
    avg_gain = round(sum(gains) / len(gains), 4) if gains else None
    avg_dd = round(sum(drawdowns) / len(drawdowns), 4) if drawdowns else None
    return {
        'rows': len(rows),
        'useful_alerts': useful,
        'false_positives': false_positive,
        'good_exits': good_exit,
        'missed_exits': missed_exit,
        'too_early': early,
        'too_late': late,
        'avg_max_gain_pct': avg_gain,
        'avg_max_drawdown_pct': avg_dd,
    }


def weekly_review(out_path: Path = STATE_PATH, report_date: str | None = None) -> dict[str, Any]:
    rows = list(latest_by_alert(out_path).values())
    summary = summarize_rows(rows)
    day = report_date or datetime.now(timezone.utc).date().isoformat()
    WEEKLY_DIR.mkdir(parents=True, exist_ok=True)
    path = WEEKLY_DIR / f'{day}.md'
    lines = [
        f'# MSA weekly outcome review — {day}',
        '',
        f"- total outcome rows: {summary['rows']}",
        f"- useful alerts: {summary['useful_alerts']}",
        f"- false positives: {summary['false_positives']}",
        f"- good exits: {summary['good_exits']}",
        f"- missed exits: {summary['missed_exits']}",
        f"- too early: {summary['too_early']}",
        f"- too late: {summary['too_late']}",
        f"- avg max gain pct: {summary['avg_max_gain_pct']}",
        f"- avg max drawdown pct: {summary['avg_max_drawdown_pct']}",
    ]
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return {'report': str(path), **summary}


def summarize_ticker(ticker: str, out_path: Path = STATE_PATH) -> dict[str, Any]:
    rows = [r for r in latest_by_alert(out_path).values() if str(r.get('ticker') or '').upper() == ticker.upper()]
    return {'ticker': ticker.upper(), **summarize_rows(rows), 'rows_detail': rows}


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description='Append-only alert outcome tracker.')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p_seed = sub.add_parser('seed-from-delivered-alerts')
    p_seed.add_argument('--state-path')
    p_seed.add_argument('--delivery-state')
    p_up = sub.add_parser('update-due')
    p_up.add_argument('--price-fixture')
    p_up.add_argument('--state-path')
    p_up.add_argument('--as-of')
    p_week = sub.add_parser('weekly-review')
    p_week.add_argument('--report-date')
    p_week.add_argument('--state-path')
    p_sum = sub.add_parser('summarize')
    p_sum.add_argument('--ticker', required=True)
    p_sum.add_argument('--state-path')
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    out_path = Path(args.state_path) if getattr(args, 'state_path', None) else STATE_PATH
    if args.cmd == 'seed-from-delivered-alerts':
        delivery_state = Path(args.delivery_state) if getattr(args, 'delivery_state', None) else DELIVERY_STATE
        print(json.dumps(seed_from_delivered_alerts(delivery_state, out_path), indent=2))
    elif args.cmd == 'update-due':
        fixture = Path(args.price_fixture) if args.price_fixture else PRICE_FIXTURE_DEFAULT
        as_of = datetime.fromisoformat(args.as_of.replace('Z', '+00:00')) if getattr(args, 'as_of', None) else None
        print(json.dumps(update_due(out_path, fixture, as_of), indent=2))
    elif args.cmd == 'weekly-review':
        print(json.dumps(weekly_review(out_path, report_date=args.report_date), indent=2))
    elif args.cmd == 'summarize':
        print(json.dumps(summarize_ticker(args.ticker, out_path), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
