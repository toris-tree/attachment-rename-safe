#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / 'state' / 'candidate_lifecycle.jsonl'
ALERT_EVENTS_PATH = ROOT / 'state' / 'candidate_alert_episodes.jsonl'

import sys
sys.path.insert(0, str(ROOT / 'scripts'))
from pending_signal_alerts import canonical_signal_state, load_active_holdings, load_watchlist, parse_iso  # noqa: E402
from state_layer_utils import append_jsonl, latest_rows, now_iso, read_jsonl, stable_id, with_common_fields


ALERT_TRANSITIONS = {
    ('watch', 'golden_watch'),
    ('watch', 'golden_entry'),
    ('golden_watch', 'golden_entry'),
    ('golden_entry', 'extreme_golden'),
    ('confirmed', 'golden_entry'),
    ('watch', 'blocked'),
    ('confirmed', 'blocked'),
    ('golden_watch', 'blocked'),
    ('golden_entry', 'blocked'),
    ('entered', 'invalidated'),
    ('entered', 'exited'),
}

ACTIVE_STATES = {'watch', 'confirmed', 'golden_watch', 'golden_entry', 'extreme_golden', 'blocked', 'entered'}


def read_snapshot(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding='utf-8'))
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    rows = data.get('rows') or data.get('signals') or []
    return [r for r in rows if isinstance(r, dict)]


def all_rows(path: Path = STATE_PATH) -> list[dict[str, Any]]:
    return read_jsonl(path)


def latest_by_id(path: Path = STATE_PATH) -> dict[str, dict[str, Any]]:
    return latest_rows(all_rows(path), 'candidate_id')


def active_rows(path: Path = STATE_PATH) -> list[dict[str, Any]]:
    return [row for row in latest_by_id(path).values() if row.get('state') in ACTIVE_STATES]


def snapshot_id(snapshot_path: Path) -> str:
    return f'snapshot:{snapshot_path.stem}'


def is_fresh_at(observed_at: str, max_age_minutes: int, as_of: datetime | None = None) -> bool:
    ts = parse_iso(observed_at)
    if not ts:
        return False
    age = ((as_of or datetime.now(timezone.utc)) - ts).total_seconds() / 60
    return age <= max_age_minutes


def derive_state(row: dict[str, Any], held: bool, is_extreme: bool, max_age_minutes: int = 20, as_of: datetime | None = None) -> tuple[str, list[str]]:
    reasons: list[str] = []
    signal_state = canonical_signal_state(row)
    final_state = str(row.get('final_state') or '')
    observed_at = str(row.get('observed_at') or '')
    fresh = is_fresh_at(observed_at, max_age_minutes, as_of) if observed_at else False
    if held:
        if final_state in {'WATCH'} and signal_state in {'WATCHLIST', 'SUPPRESSED'}:
            reasons.append('held position signal weakening')
        if signal_state == 'BLOCKED' or final_state in {'GOLDEN_ENTRY_BLOCKED', 'DATA_BLOCKED', 'TIME_SYNC_BLOCKED'} or not fresh:
            reasons.append('held position blocked/incomplete')
            return 'invalidated' if not fresh else 'blocked', reasons
        return 'entered', reasons
    if not fresh or signal_state in {'BLOCKED', 'DATA_BLOCKED', 'SUPPRESSED'} or final_state in {'GOLDEN_ENTRY_BLOCKED', 'GOLDEN_SUPPRESSED', 'GOLDEN_EXHAUSTED'}:
        reasons.append('setup blocked or stale')
        return 'blocked', reasons
    if is_extreme:
        reasons.append('extreme golden candidate')
        return 'extreme_golden', reasons
    if final_state == 'ACTIONABLE_GOLDEN' or signal_state == 'ACTIONABLE':
        reasons.append('actionable golden setup')
        return 'golden_entry', reasons
    if final_state == 'CONFIRMED' or signal_state == 'CONFIRMED':
        reasons.append('confirmed setup improving')
        return 'confirmed', reasons
    if final_state == 'TRIGGERED':
        reasons.append('triggered setup worth watching')
        return 'golden_watch', reasons
    reasons.append('interesting but not actionable')
    return 'watch', reasons


def score_snapshot(row: dict[str, Any]) -> dict[str, Any]:
    sv = row.get('state_vector', {}) if isinstance(row.get('state_vector'), dict) else {}
    contexts = sv.get('contexts', {}) if isinstance(sv.get('contexts'), dict) else {}
    price = contexts.get('price', {}) if isinstance(contexts.get('price'), dict) else {}
    return {
        'overall': sv.get('signal_confidence') or sv.get('confidence'),
        'trend': price.get('trend_state'),
        'volume': price.get('volume_zscore'),
        'relative_strength': price.get('relative_strength_20d_vs_qqq') or price.get('relative_strength'),
        'regime': sv.get('regime_state') or row.get('regime_state'),
        'risk_penalty': len(sv.get('blockers') or []),
    }


def update_from_snapshot(snapshot_path: Path, path: Path = STATE_PATH, max_age_minutes: int = 20, as_of: datetime | None = None) -> dict[str, Any]:
    rows = read_snapshot(snapshot_path)
    prior = {str(r.get('ticker') or '').upper(): r for r in latest_by_id(path).values()}
    held = set(load_active_holdings())
    watchlist = set(load_watchlist())
    extreme_candidates = set()
    extreme_path = ROOT / 'data' / 'extreme-golden' / 'candidates.jsonl'
    for r in read_jsonl(extreme_path):
        if r.get('status') == 'candidate' and r.get('ticker'):
            extreme_candidates.add(str(r['ticker']).upper())

    new_rows: list[dict[str, Any]] = []
    now = now_iso()
    sid = snapshot_id(snapshot_path)
    for row in rows:
        ticker = str(row.get('symbol') or '').upper()
        if not ticker:
            continue
        prev = prior.get(ticker)
        state, why_now = derive_state(row, held=ticker in held, is_extreme=ticker in extreme_candidates, max_age_minutes=max_age_minutes, as_of=as_of)
        previous_state = str(prev.get('state') or '') if prev else ''
        first_seen = str(prev.get('first_seen_at') or row.get('observed_at') or now) if prev else str(row.get('observed_at') or now)
        current_grade = 'WATCH'
        if state == 'confirmed':
            current_grade = 'CONFIRMED'
        elif state in {'golden_watch', 'golden_entry'}:
            current_grade = 'GOLDEN'
        elif state == 'extreme_golden':
            current_grade = 'EXTREME_GOLDEN'
        elif state == 'blocked':
            current_grade = 'BLOCKED'
        row_out = {
            'candidate_id': str(prev.get('candidate_id') if prev else f'{ticker}-{str(first_seen)[:10]}'),
            'ticker': ticker,
            'state': state,
            'previous_state': previous_state or None,
            'first_seen_at': first_seen,
            'last_seen_at': str(row.get('observed_at') or now),
            'last_state_change_at': str(row.get('observed_at') or now) if state != previous_state else str(prev.get('last_state_change_at') or row.get('observed_at') or now),
            'current_grade': current_grade,
            'score_snapshot': score_snapshot(row),
            'why_now': why_now,
            'entry_trigger': row.get('narrative_summary') or 'review current setup',
            'entry_zone': 'review current setup',
            'expected_hold_window_days': {'min': 20, 'max': 60},
            'invalidation_triggers': ['falls below trigger', 'volume confirmation fails', 'market regime risk-off'],
            'blocked_reasons': (row.get('state_vector', {}) or {}).get('blockers') or ([] if state != 'blocked' else ['blocked_or_stale']),
            'cooldown_until': (datetime.now(timezone.utc) + timedelta(minutes=240)).replace(microsecond=0).isoformat().replace('+00:00', 'Z') if state != previous_state else prev.get('cooldown_until'),
            'alert_eligible': (previous_state, state) in ALERT_TRANSITIONS,
            'alert_last_emitted_at': prev.get('alert_last_emitted_at') if prev else None,
            'snapshot_observed_at': str(row.get('observed_at') or now),
            'lifecycle_version': 1,
            'updated_at': now,
        }
        if prev is None or state != previous_state or json.dumps(row_out.get('score_snapshot'), sort_keys=True) != json.dumps(prev.get('score_snapshot'), sort_keys=True):
            event_type = 'candidate_lifecycle_transition' if prev else 'candidate_lifecycle_created'
            new_rows.append(with_common_fields(row_out, event_type, source_snapshot_id=sid, created_at=now))

    if new_rows:
        append_jsonl(path, new_rows)
    return {'snapshot_id': sid, 'written': len(new_rows), 'rows_seen': len(rows)}


def emit_alert_episodes(path: Path = STATE_PATH, out_path: Path = ALERT_EVENTS_PATH) -> dict[str, Any]:
    latest = latest_by_id(path)
    existing_ids = {str(r.get('event_id') or '') for r in read_jsonl(out_path)}
    to_write: list[dict[str, Any]] = []
    for row in latest.values():
        prev = str(row.get('previous_state') or '')
        cur = str(row.get('state') or '')
        if (prev, cur) not in ALERT_TRANSITIONS:
            continue
        if not row.get('alert_eligible'):
            continue
        event = {
            'candidate_id': row['candidate_id'],
            'ticker': row['ticker'],
            'from_state': prev,
            'to_state': cur,
            'current_grade': row.get('current_grade'),
            'why_now': row.get('why_now') or [],
            'event_id': stable_id(row['candidate_id'], prev, cur, row.get('last_state_change_at')),
            'updated_at': now_iso(),
        }
        if event['event_id'] in existing_ids:
            continue
        to_write.append(with_common_fields(event, 'candidate_alert_episode', source_snapshot_id=row.get('source_snapshot_id')))
    if to_write:
        append_jsonl(out_path, to_write)
    return {'written': len(to_write), 'path': str(out_path)}


def mark_entered(ticker: str, source_snapshot_id: str | None = None, path: Path = STATE_PATH) -> dict[str, Any]:
    latest = {str(r.get('ticker') or '').upper(): r for r in latest_by_id(path).values()}
    current = latest.get(ticker.upper())
    if not current:
        raise SystemExit(f'no candidate lifecycle found for {ticker.upper()}')
    row = dict(current)
    row.update({
        'previous_state': row.get('state'),
        'state': 'entered',
        'last_state_change_at': now_iso(),
        'updated_at': now_iso(),
        'alert_eligible': False,
    })
    row = with_common_fields(row, 'candidate_mark_entered', source_snapshot_id=source_snapshot_id)
    append_jsonl(path, [row])
    return row


def expire_old(max_age_days: int = 5, path: Path = STATE_PATH) -> dict[str, Any]:
    latest = latest_by_id(path)
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    writes: list[dict[str, Any]] = []
    for row in latest.values():
        if row.get('state') not in {'watch', 'confirmed', 'golden_watch', 'golden_entry', 'blocked'}:
            continue
        last_seen = datetime.fromisoformat(str(row.get('last_seen_at')).replace('Z', '+00:00')) if row.get('last_seen_at') else None
        if last_seen and last_seen < cutoff:
            new = dict(row)
            new.update({
                'previous_state': row.get('state'),
                'state': 'expired',
                'last_state_change_at': now_iso(),
                'updated_at': now_iso(),
                'alert_eligible': False,
            })
            writes.append(with_common_fields(new, 'candidate_expired'))
    if writes:
        append_jsonl(path, writes)
    return {'expired': len(writes)}


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description='Append-only candidate lifecycle state manager.')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p_up = sub.add_parser('update-from-snapshot')
    p_up.add_argument('snapshot_json')
    p_up.add_argument('--max-age-minutes', type=int, default=20)
    p_up.add_argument('--state-path')
    p_up.add_argument('--as-of')
    p_list = sub.add_parser('list-active')
    p_list.add_argument('--state-path')
    p_mark = sub.add_parser('mark-entered')
    p_mark.add_argument('--ticker', required=True)
    p_mark.add_argument('--state-path')
    p_exp = sub.add_parser('expire-old')
    p_exp.add_argument('--max-age-days', type=int, default=5)
    p_exp.add_argument('--state-path')
    p_emit = sub.add_parser('emit-alert-episodes')
    p_emit.add_argument('--state-path')
    p_emit.add_argument('--out-path')
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    path = Path(args.state_path) if getattr(args, 'state_path', None) else STATE_PATH
    if args.cmd == 'update-from-snapshot':
        as_of = datetime.fromisoformat(args.as_of.replace('Z', '+00:00')) if getattr(args, 'as_of', None) else None
        print(json.dumps(update_from_snapshot(Path(args.snapshot_json), path=path, max_age_minutes=args.max_age_minutes, as_of=as_of), indent=2))
    elif args.cmd == 'list-active':
        print(json.dumps(active_rows(path), indent=2))
    elif args.cmd == 'mark-entered':
        print(json.dumps(mark_entered(args.ticker, source_snapshot_id=None, path=path), indent=2))
    elif args.cmd == 'expire-old':
        print(json.dumps(expire_old(args.max_age_days, path), indent=2))
    elif args.cmd == 'emit-alert-episodes':
        out_path = Path(args.out_path) if getattr(args, 'out_path', None) else ALERT_EVENTS_PATH
        print(json.dumps(emit_alert_episodes(path, out_path), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
