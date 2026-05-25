#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DET_RUNTIME_DIR = Path('/home/tori/.openclaw/workspace/runtime/local/msa-market-alerts')
REPORTS_DIR = ROOT / 'reports'
PHASE2_STATE_DIR = ROOT / 'state'
NOTIFIABLE_STATES = ('ACTIONABLE_GOLDEN',)
REVIEW_ONLY_STATES = ('CONFIRMED',)

import sys
sys.path.insert(0, str(ROOT))
from common import ENGINE_DB, connect  # noqa: E402
from scripts.pending_signal_alerts import load_json, parse_iso  # noqa: E402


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


def runtime_metrics() -> dict[str, Any]:
    scan_state = load_json(DET_RUNTIME_DIR / 'scanner_state.json', {})
    delivery_state = load_json(DET_RUNTIME_DIR / 'delivery' / 'delivery_state.json', {})
    standard_outbox = read_jsonl(DET_RUNTIME_DIR / 'standard_alerts_outbox.jsonl')
    extreme_outbox = read_jsonl(ROOT / 'data' / 'extreme-golden' / 'alerts_outbox.jsonl')
    lifecycle_rows = read_jsonl(PHASE2_STATE_DIR / 'candidate_lifecycle.jsonl')
    outcome_rows = read_jsonl(PHASE2_STATE_DIR / 'alert_outcomes.jsonl')
    thesis_qa_rows = read_jsonl(PHASE2_STATE_DIR / 'holdings_thesis_qa.jsonl')
    delivered = delivery_state.get('delivered_by_key', {}) if isinstance(delivery_state.get('delivered_by_key'), dict) else {}

    delays = []
    for row in standard_outbox:
        observed = parse_iso(row.get('observed_at'))
        sent = parse_iso((delivered.get(row.get('event_key', ''), {}) or {}).get('sent_at'))
        if observed and sent:
            delays.append((sent - observed).total_seconds())

    return {
        'token_usage_mode': 'deterministic-no-model-empty-runs',
        'standard_outbox_events': len(standard_outbox),
        'extreme_outbox_events': len([r for r in extreme_outbox if r.get('type') == 'instant_notification']),
        'delivered_events': len(delivered),
        'candidate_lifecycle_events': len(lifecycle_rows),
        'alert_outcome_rows': len(outcome_rows),
        'holdings_missing_thesis_qc_rows': len(thesis_qa_rows),
        'stale_data_skips': len(scan_state.get('stale_data_skips', []) if isinstance(scan_state.get('stale_data_skips'), list) else []),
        'duplicate_or_cooldown_suppressions': max(0, len(standard_outbox) - len(delivered)),
        'avg_alert_delay_seconds': round(sum(delays) / len(delays), 2) if delays else None,
        'max_alert_delay_seconds': round(max(delays), 2) if delays else None,
        'false_positives': 'proposal-review-required',
        'missed_opportunities': 'proposal-review-required',
    }


def _signal_notice_key(symbol: str, final_state: str) -> str | None:
    if final_state == 'ACTIONABLE_GOLDEN':
        return f'golden-entry:{symbol}'
    if final_state == 'CONFIRMED':
        return f'buy:{symbol}:CONFIRMED'
    return None


def _new_episode(previous_ts: datetime | None, current_ts: datetime, gap_minutes: int) -> bool:
    if previous_ts is None:
        return True
    gap = (current_ts - previous_ts).total_seconds() / 60
    return gap > gap_minutes


def build_report(days: int = 7, episode_gap_minutes: int = 90) -> dict[str, Any]:
    delivery_state = load_json(DET_RUNTIME_DIR / 'delivery' / 'delivery_state.json', {})
    delivered = delivery_state.get('delivered_by_key', {}) if isinstance(delivery_state.get('delivered_by_key'), dict) else {}
    legacy_runtime_state = load_json(Path('/home/tori/.openclaw/workspace/runtime/local/market-signal-alerts/state.json'), {'notices': {}})
    legacy_notices = legacy_runtime_state.get('notices', {}) if isinstance(legacy_runtime_state.get('notices'), dict) else {}

    with connect(ENGINE_DB) as con:
        state_counts = [
            dict(r) for r in con.execute(
                """
                select final_state, count(*) as count, min(created_at) as first_seen, max(created_at) as last_seen
                from signals
                where datetime(created_at) >= datetime('now', ?)
                group by final_state
                order by count desc, final_state asc
                """,
                (f'-{days} days',),
            ).fetchall()
        ]
        high_rows = [
            dict(r) for r in con.execute(
                """
                select symbol, final_state, confidence, created_at, narrative_summary
                from signals
                where datetime(created_at) >= datetime('now', ?)
                  and final_state in ('ACTIONABLE_GOLDEN', 'CONFIRMED')
                order by symbol asc, final_state asc, datetime(created_at) asc
                """,
                (f'-{days} days',),
            ).fetchall()
        ]
        alert_reason_counts = [
            dict(r) for r in con.execute(
                """
                select alert_type, suppressed_reason, count(*) as count
                from alerts
                where datetime(created_at) >= datetime('now', ?)
                group by alert_type, suppressed_reason
                order by count desc, alert_type asc
                """,
                (f'-{days} days',),
            ).fetchall()
        ]

    episodes: list[dict[str, Any]] = []
    last_seen: dict[tuple[str, str], datetime] = {}
    current_episode: dict[tuple[str, str], dict[str, Any]] = {}

    for row in high_rows:
        observed = parse_iso(row.get('created_at'))
        if not observed:
            continue
        key = (str(row['symbol']), str(row['final_state']))
        if _new_episode(last_seen.get(key), observed, episode_gap_minutes):
            notice_key = _signal_notice_key(*key)
            delivered_notice = delivered.get(notice_key or '', {}) if notice_key else {}
            legacy_notice = legacy_notices.get(notice_key or '', {}) if notice_key else {}
            notified_at = delivered_notice.get('sent_at') or legacy_notice.get('notified_at')
            current_episode[key] = {
                'symbol': key[0],
                'final_state': key[1],
                'first_seen': row['created_at'],
                'last_seen': row['created_at'],
                'rows': 0,
                'max_confidence': row.get('confidence'),
                'notice_key': notice_key,
                'delivery_mode': 'notifiable' if key[1] in NOTIFIABLE_STATES else 'review_only',
                'notified': bool(notified_at) if key[1] in NOTIFIABLE_STATES else False,
                'notified_at': notified_at,
                'episode_started_at': delivered_notice.get('sent_at') or legacy_notice.get('episode_started_at'),
                'sample_narrative': row.get('narrative_summary'),
            }
            episodes.append(current_episode[key])
        episode = current_episode[key]
        episode['rows'] += 1
        episode['last_seen'] = row['created_at']
        if isinstance(row.get('confidence'), (int, float)):
            prior = episode.get('max_confidence')
            episode['max_confidence'] = row['confidence'] if not isinstance(prior, (int, float)) else max(prior, row['confidence'])
        last_seen[key] = observed

    episode_counter = Counter((e['final_state'] for e in episodes))
    notified_counter = Counter((e['final_state'] for e in episodes if e['notified']))
    missed_notifiable = [e for e in episodes if e['final_state'] in NOTIFIABLE_STATES and not e['notified']]
    review_only = [e for e in episodes if e['final_state'] in REVIEW_ONLY_STATES]
    symbol_rollup: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for episode in episodes:
        symbol_rollup[episode['symbol']].append({
            'final_state': episode['final_state'],
            'rows': episode['rows'],
            'first_seen': episode['first_seen'],
            'last_seen': episode['last_seen'],
            'delivery_mode': episode.get('delivery_mode'),
            'notified': episode['notified'],
        })

    return {
        'generated_at': now_iso(),
        'window_days': days,
        'episode_gap_minutes': episode_gap_minutes,
        'notifiable_states': list(NOTIFIABLE_STATES),
        'review_only_states': list(REVIEW_ONLY_STATES),
        'signal_state_counts': state_counts,
        'high_value_episode_counts': {
            'total': len(episodes),
            'by_state': dict(episode_counter),
            'notified_by_state': dict(notified_counter),
            'missed_notifiable': len(missed_notifiable),
            'review_only': len(review_only),
        },
        'episodes': episodes,
        'alert_suppression_counts': alert_reason_counts,
        'symbols': dict(symbol_rollup),
        'phase1_runtime_metrics': runtime_metrics(),
    }


def format_report(report: dict[str, Any]) -> str:
    lines = [
        f"MSA weekly alert audit — last {report['window_days']}d",
        f"Generated: {report['generated_at']}",
        '',
        'Raw signal counts:',
    ]
    for row in report.get('signal_state_counts', []):
        lines.append(f"- {row['final_state']}: {row['count']}")
    lines.extend(['', 'High-value episodes:'])
    counts = report.get('high_value_episode_counts', {})
    lines.append(f"- Total episodes: {counts.get('total', 0)}")
    for state in NOTIFIABLE_STATES:
        total = counts.get('by_state', {}).get(state, 0)
        noticed = counts.get('notified_by_state', {}).get(state, 0)
        lines.append(f"- {state}: {noticed}/{total} notified")
    for state in REVIEW_ONLY_STATES:
        total = counts.get('by_state', {}).get(state, 0)
        lines.append(f"- {state}: review-only ({total} seen, not expected to page)")
    lines.append(f"- Missed notifiable episodes: {counts.get('missed_notifiable', 0)}")
    lines.extend(['', 'Per-symbol episodes:'])
    for symbol, episodes in sorted(report.get('symbols', {}).items()):
        rendered = ', '.join(
            f"{e['final_state']} x{e['rows']} ({'notified' if e['notified'] else ('review-only' if e.get('delivery_mode') == 'review_only' else 'missed')})"
            for e in episodes
        )
        lines.append(f"- {symbol}: {rendered}")
    lines.extend(['', 'Alert recorder suppression counts:'])
    for row in report.get('alert_suppression_counts', []):
        lines.append(f"- {row['alert_type']} / {row['suppressed_reason']}: {row['count']}")
    metrics = report.get('phase1_runtime_metrics', {})
    if metrics:
        lines.extend(['', 'Phase 1 runtime metrics:'])
        for key, value in metrics.items():
            lines.append(f"- {key}: {value}")
    return '\n'.join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description='Summarize recent MSA alert episodes vs notifications.')
    ap.add_argument('--days', type=int, default=7)
    ap.add_argument('--episode-gap-minutes', type=int, default=90)
    ap.add_argument('--json', action='store_true', help='print JSON instead of markdown')
    ap.add_argument('--write-report', action='store_true', help='write latest JSON report under reports/')
    args = ap.parse_args()

    report = build_report(days=args.days, episode_gap_minutes=args.episode_gap_minutes)
    if args.write_report:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        (REPORTS_DIR / 'weekly_alert_audit.latest.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_report(report))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
