#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_DIR = Path('/home/tori/.openclaw/workspace/runtime/local/msa-market-alerts')
SCAN_DIR = RUNTIME_DIR / 'scan'
DEFAULT_OUTBOX = RUNTIME_DIR / 'standard_alerts_outbox.jsonl'
DEFAULT_STATE = SCAN_DIR / 'scanner_state.json'
DEFAULT_LOG = SCAN_DIR / 'scan.log'

import sys
sys.path.insert(0, str(ROOT / 'scripts'))
from pending_signal_alerts import (  # noqa: E402
    BUY_ALERT_STATES,
    canonical_signal_state,
    format_buy,
    is_fresh,
    load_active_holdings,
    load_json,
    load_watchlist,
    material_event_review,
    now_iso,
    parse_iso,
    sell_review,
    write_json,
)
from state_layer_utils import read_jsonl as read_jsonl_rows, with_common_fields  # noqa: E402


def read_snapshot(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding='utf-8'))
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    rows = data.get('rows') or data.get('signals') or []
    return [row for row in rows if isinstance(row, dict)]


def append_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + '\n')


def latest_candidate_rows(path: Path) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in read_jsonl_rows(path):
        ticker = str(row.get('ticker') or '').upper()
        if not ticker:
            continue
        prev = latest.get(ticker)
        ts = str(row.get('updated_at') or row.get('created_at') or '')
        prev_ts = str(prev.get('updated_at') or prev.get('created_at') or '') if prev else ''
        if prev is None or ts >= prev_ts:
            latest[ticker] = row
    return latest


def log_line(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as f:
        f.write(f"{datetime.now(timezone.utc).isoformat()} {text}\n")


def hash_id(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode('utf-8')).hexdigest()[:16]


def latest_close(row: dict[str, Any]) -> float | None:
    sv = row.get('state_vector', {}) or {}
    contexts = sv.get('contexts', {}) if isinstance(sv.get('contexts'), dict) else {}
    price = contexts.get('price', {}) if isinstance(contexts.get('price'), dict) else {}
    value = price.get('latest_close')
    return float(value) if isinstance(value, (int, float)) else None


def price_freshness(row: dict[str, Any], max_age_minutes: int) -> tuple[str, str]:
    observed_at = str(row.get('observed_at') or '')
    if not observed_at:
        return 'missing', 'stale-blocked'
    return ('fresh', 'fresh') if is_fresh(observed_at, max_age_minutes) else ('stale', 'stale-blocked')


def news_freshness(row: dict[str, Any], news_max_age_hours: int) -> str:
    sv = row.get('state_vector', {}) or {}
    contexts = sv.get('contexts', {}) if isinstance(sv.get('contexts'), dict) else {}
    news = contexts.get('news', {}) if isinstance(contexts.get('news'), dict) else {}
    headlines = news.get('headlines') or []
    if not headlines:
        return 'unused'
    first = headlines[0] if isinstance(headlines[0], dict) else {}
    ts = parse_iso(str(first.get('published_at') or first.get('ts') or ''))
    if not ts:
        return 'unknown'
    age_hours = (datetime.now(timezone.utc) - ts).total_seconds() / 3600
    return 'fresh' if age_hours <= news_max_age_hours else 'stale'


def sec_freshness(row: dict[str, Any], sec_max_age_days: int) -> str:
    sv = row.get('state_vector', {}) or {}
    contexts = sv.get('contexts', {}) if isinstance(sv.get('contexts'), dict) else {}
    event = contexts.get('event', {}) if isinstance(contexts.get('event'), dict) else {}
    sec = event.get('sec', {}) if isinstance(event.get('sec'), dict) else {}
    filing_date = sec.get('filing_date') or sec.get('latest_filing_date')
    if not filing_date:
        return 'unused'
    try:
        dt = datetime.fromisoformat(str(filing_date).replace('Z', '+00:00'))
    except Exception:
        try:
            dt = datetime.fromisoformat(f'{filing_date}T00:00:00+00:00')
        except Exception:
            return 'unknown'
    age_days = (datetime.now(timezone.utc) - dt).total_seconds() / 86400
    return 'fresh' if age_days <= sec_max_age_days else 'stale'


def verdict(price_status: str, news_status: str, sec_status: str) -> str:
    if price_status != 'fresh':
        return 'stale-blocked'
    if news_status == 'stale' or sec_status == 'stale':
        return 'delayed-but-usable'
    return 'fresh'


def freshness_block(row: dict[str, Any], max_age_minutes: int, news_max_age_hours: int, sec_max_age_days: int) -> dict[str, str]:
    price_status, _ = price_freshness(row, max_age_minutes)
    news_status = news_freshness(row, news_max_age_hours)
    sec_status = sec_freshness(row, sec_max_age_days)
    return {
        'observed_at': str(row.get('observed_at') or ''),
        'price_freshness_status': price_status,
        'news_freshness_status': news_status,
        'sec_freshness_status': sec_status,
        'freshness_verdict': verdict(price_status, news_status, sec_status),
    }


def format_holding_message(symbol: str, review: dict[str, Any], freshness: dict[str, str], title: str) -> str:
    reasons = '; '.join(map(str, review.get('reasons') or []))
    lines = [
        f'Market Signal Assistant — {title}',
        '',
        f'{symbol} — {review.get("status")} | Signal: {review.get("signal_state")} | Regime: {review.get("regime")}',
        f'Reason: {reasons}',
        f"Observed: {freshness['observed_at']}",
        f"Price freshness: {freshness['price_freshness_status']}",
        f"News freshness: {freshness['news_freshness_status']}",
        f"SEC freshness: {freshness['sec_freshness_status']}",
        f"Verdict: {freshness['freshness_verdict']}",
        'Observe-only; no trade was placed.',
    ]
    return '\n'.join(lines)


def build_entries(rows: list[dict[str, Any]], outbox: Path, state_path: Path, log_path: Path, max_age_minutes: int, news_max_age_hours: int, sec_max_age_days: int, delivery_target: str, dry_run: bool = False, candidate_state_path: Path | None = None, source_snapshot_id: str | None = None) -> dict[str, Any]:
    state = load_json(state_path, {'open_alerts': {}, 'last_scan_at': None, 'stale_data_skips': []})
    previous = state.get('open_alerts', {}) if isinstance(state.get('open_alerts'), dict) else {}
    current: dict[str, str] = {}
    queue: list[dict[str, Any]] = []
    stale_skips: list[dict[str, Any]] = []
    holdings = set(load_active_holdings())
    watchlist = set(load_watchlist())
    lifecycle = latest_candidate_rows(candidate_state_path) if candidate_state_path and candidate_state_path.exists() else {}
    rows_by_symbol = {str(r.get('symbol') or '').upper(): r for r in rows if str(r.get('symbol') or '').strip()}

    def enqueue(family: str, symbol: str, signature_obj: dict[str, Any], priority: int, message: str, freshness: dict[str, str], cooldown_minutes: int = 240, extra: dict[str, Any] | None = None) -> None:
        key = f'{family}:{symbol}'
        signature = json.dumps(signature_obj, sort_keys=True)
        current[key] = signature
        if previous.get(key) == signature:
            return
        event = {
            'id': hash_id({'key': key, 'observed_at': freshness['observed_at'], 'signature': signature}),
            'event_key': key,
            'priority': priority,
            'symbol': symbol,
            'family': family,
            'message': message,
            'delivery_channel': 'telegram',
            'delivery_target': delivery_target,
            'cooldown_minutes': cooldown_minutes,
            'created_at': now_iso(),
            **freshness,
            **(extra or {}),
        }
        queue.append(with_common_fields(event, 'market_alert_outbox_entry', source_snapshot_id=source_snapshot_id, created_at=event['created_at']))

    for symbol in sorted(set(rows_by_symbol) & holdings):
        row = rows_by_symbol[symbol]
        freshness = freshness_block(row, max_age_minutes, news_max_age_hours, sec_max_age_days)
        event = material_event_review(row)
        if event:
            signature_obj = {'signal_state': event.get('signal_state'), 'reasons': event.get('reasons'), 'direction': event.get('direction_label')}
            enqueue('material-invalidation', symbol, signature_obj, 2, format_holding_message(symbol, event, freshness, 'Material event / invalidation alert'), freshness, extra={'reference_price': latest_close(row)})
        review = sell_review(row)
        if review.get('status') == 'EXIT_BIAS':
            signature_obj = {'status': review.get('status'), 'reasons': review.get('reasons'), 'signal_state': review.get('signal_state')}
            enqueue('exit-reduce-avoid', symbol, signature_obj, 1, format_holding_message(symbol, review, freshness, 'Exit / reduce / avoid alert'), freshness, extra={'reference_price': latest_close(row)})
        signal_state = canonical_signal_state(row)
        if freshness['freshness_verdict'] == 'stale-blocked' and signal_state in BUY_ALERT_STATES:
            stale_skips.append({'symbol': symbol, 'reason': 'stale blocked otherwise actionable holding snapshot', **freshness})
            signature_obj = {'kind': 'stale-blocked', 'signal_state': signal_state, 'final_state': row.get('final_state')}
            enqueue('stale-blocked', symbol, signature_obj, 2, format_holding_message(symbol, {'status': 'STALE_BLOCKED', 'signal_state': signal_state, 'regime': row.get('regime_state'), 'reasons': ['Fresh data unavailable for an otherwise actionable signal']}, freshness, 'Freshness blocked actionable alert'), freshness, cooldown_minutes=60, extra={'reference_price': latest_close(row)})

    for symbol in sorted(set(rows_by_symbol) - holdings):
        row = rows_by_symbol[symbol]
        signal_state = canonical_signal_state(row)
        if signal_state not in BUY_ALERT_STATES:
            continue
        lifecycle_row = lifecycle.get(symbol)
        if lifecycle_row:
            lifecycle_state = str(lifecycle_row.get('state') or '')
            if lifecycle_state not in {'golden_entry', 'extreme_golden'} or not bool(lifecycle_row.get('alert_eligible')):
                continue
        freshness = freshness_block(row, max_age_minutes, news_max_age_hours, sec_max_age_days)
        if freshness['freshness_verdict'] == 'stale-blocked':
            stale_skips.append({'symbol': symbol, 'reason': 'stale blocked otherwise actionable entry signal', **freshness})
            continue
        source = 'watchlist' if symbol in watchlist else 'scan'
        message = format_buy(row, source) + '\n\n' + '\n'.join([
            f"Observed: {freshness['observed_at']}",
            f"Price freshness: {freshness['price_freshness_status']}",
            f"News freshness: {freshness['news_freshness_status']}",
            f"SEC freshness: {freshness['sec_freshness_status']}",
            f"Verdict: {freshness['freshness_verdict']}",
        ])
        signature_obj = {'signal_state': signal_state, 'final_state': row.get('final_state')}
        enqueue('golden-entry', symbol, signature_obj, 4, message, freshness, extra={
            'reference_price': latest_close(row),
            'candidate_id': lifecycle_row.get('candidate_id') if lifecycle_row else None,
            'lifecycle_state': lifecycle_row.get('state') if lifecycle_row else None,
            'current_grade': lifecycle_row.get('current_grade') if lifecycle_row else None,
        })

    state['open_alerts'] = current
    state['last_scan_at'] = now_iso()
    state['stale_data_skips'] = stale_skips[-200:]
    if not dry_run:
        write_json(state_path, state)
        if queue:
            append_jsonl(outbox, queue)
    log_line(log_path, f"scan rows={len(rows)} queued={len(queue)} stale_skips={len(stale_skips)} dry_run={str(dry_run).lower()}")
    for skip in stale_skips:
        log_line(log_path, f"stale-skip symbol={skip['symbol']} verdict={skip['freshness_verdict']} observed_at={skip['observed_at']} reason={skip['reason']}")
    return {'queued': len(queue), 'stale_skips': len(stale_skips), 'rows': len(rows), 'queue': queue}


def main() -> int:
    ap = argparse.ArgumentParser(description='Build standard MSA alert outbox deterministically from one scan snapshot.')
    ap.add_argument('--snapshot', required=True)
    ap.add_argument('--outbox', default=str(DEFAULT_OUTBOX))
    ap.add_argument('--state', default=str(DEFAULT_STATE))
    ap.add_argument('--log', default=str(DEFAULT_LOG))
    ap.add_argument('--max-age-minutes', type=int, default=20)
    ap.add_argument('--news-max-age-hours', type=int, default=24)
    ap.add_argument('--sec-max-age-days', type=int, default=4)
    ap.add_argument('--delivery-target', default='-5180476946')
    ap.add_argument('--candidate-state')
    ap.add_argument('--source-snapshot-id')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    result = build_entries(
        rows=read_snapshot(Path(args.snapshot)),
        outbox=Path(args.outbox),
        state_path=Path(args.state),
        log_path=Path(args.log),
        max_age_minutes=args.max_age_minutes,
        news_max_age_hours=args.news_max_age_hours,
        sec_max_age_days=args.sec_max_age_days,
        delivery_target=args.delivery_target,
        dry_run=args.dry_run,
        candidate_state_path=Path(args.candidate_state) if args.candidate_state else None,
        source_snapshot_id=args.source_snapshot_id,
    )
    print(json.dumps({'ok': True, **{k: v for k, v in result.items() if k != 'queue'}}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
