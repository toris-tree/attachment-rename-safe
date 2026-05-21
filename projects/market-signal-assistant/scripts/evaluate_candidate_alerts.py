#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from live.alert_candidates import ALERT_LOG
from live.candidate_quality import get_candles

HORIZONS = (1, 5, 10, 20)


def load_rows(path: Path, days: int) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    cutoff_prefix = None
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        if obj.get('alert_tier') == 'SUPPRESSED' and not obj.get('suppression_reason'):
            continue
        rows.append(obj)
    return rows


def candle_index(candles: list[dict[str, Any]], ts: str) -> int | None:
    signal_date = str(ts)[:10]
    for idx, row in enumerate(candles):
        row_date = str(row.get('candle_timestamp') or row.get('observed_at') or '')[:10]
        if row_date >= signal_date:
            return idx
    return None


def evaluate_row(row: dict[str, Any], candles: list[dict[str, Any]]) -> dict[str, Any] | None:
    entry = row.get('invalidation_price') and row.get('entry_zone')
    price = None
    try:
        zone = str(row.get('entry_zone') or '')
        if 'near ' in zone:
            price = float(zone.split('near ', 1)[1].split(' ', 1)[0])
    except Exception:
        price = None
    if price is None:
        return None
    idx = candle_index(candles, str(row.get('timestamp') or ''))
    if idx is None:
        return None
    invalidation = row.get('invalidation_price')
    target = row.get('target_price')
    out = {
        'timestamp': row.get('timestamp'),
        'ticker': row.get('ticker'),
        'source': row.get('source'),
        'alert_tier': row.get('alert_tier'),
        'sent_or_selected': row.get('suppression_reason') is None,
        'suppression_reason': row.get('suppression_reason'),
        'horizons': {},
    }
    for horizon in HORIZONS:
        if idx + horizon >= len(candles):
            continue
        window = candles[idx + 1: idx + horizon + 1]
        if not window:
            continue
        end_close = float(window[-1]['close'])
        highs = [float(r['high']) for r in window]
        lows = [float(r['low']) for r in window]
        out['horizons'][str(horizon)] = {
            'forward_return_pct': round((end_close / price - 1.0) * 100.0, 3),
            'max_gain_pct': round((max(highs) / price - 1.0) * 100.0, 3),
            'max_drawdown_pct': round((min(lows) / price - 1.0) * 100.0, 3),
            'invalidation_hit': bool(invalidation and min(lows) <= float(invalidation)),
            'target_hit': bool(target and max(highs) >= float(target)),
        }
    return out if out['horizons'] else None


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_key: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_key[f"{row['alert_tier']}|{row['source']}"] .append(row)
    summary: dict[str, Any] = {}
    for key, bucket in by_key.items():
        tier, source = key.split('|', 1)
        horizon_summary: dict[str, Any] = {}
        for horizon in map(str, HORIZONS):
            vals = [r['horizons'][horizon] for r in bucket if horizon in r['horizons']]
            if not vals:
                continue
            horizon_summary[horizon] = {
                'samples': len(vals),
                'avg_forward_return_pct': round(sum(v['forward_return_pct'] for v in vals) / len(vals), 3),
                'avg_max_gain_pct': round(sum(v['max_gain_pct'] for v in vals) / len(vals), 3),
                'avg_max_drawdown_pct': round(sum(v['max_drawdown_pct'] for v in vals) / len(vals), 3),
                'target_hit_rate_pct': round(sum(1 for v in vals if v['target_hit']) / len(vals) * 100.0, 2),
                'invalidation_hit_rate_pct': round(sum(1 for v in vals if v['invalidation_hit']) / len(vals) * 100.0, 2),
            }
        summary[key] = {'alert_tier': tier, 'source': source, 'count': len(bucket), 'horizons': horizon_summary}
    return summary


def format_brief(report: dict[str, Any]) -> str:
    lines = [f"MSA candidate alert outcomes — last {report['days']}d", '']
    if not report['summary']:
        lines.append('- no completed alert-candidate outcomes yet')
        return '\n'.join(lines)
    for key, row in sorted(report['summary'].items()):
        lines.append(f"- {row['alert_tier']} / {row['source']} — {row['count']} rows")
        for horizon, metrics in row['horizons'].items():
            lines.append(
                f"  {horizon}d: avg return {metrics['avg_forward_return_pct']}%, avg max gain {metrics['avg_max_gain_pct']}%, avg max drawdown {metrics['avg_max_drawdown_pct']}%, target hit {metrics['target_hit_rate_pct']}%, invalidation hit {metrics['invalidation_hit_rate_pct']}%"
            )
    return '\n'.join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description='Evaluate dry-run MSA candidate alert outcomes.')
    ap.add_argument('--days', type=int, default=20)
    ap.add_argument('--brief', action='store_true')
    ap.add_argument('--path', default=str(ALERT_LOG))
    args = ap.parse_args()

    rows = load_rows(Path(args.path), args.days)
    cache: dict[str, list[dict[str, Any]]] = {}
    evaluated: list[dict[str, Any]] = []
    for row in rows:
        ticker = str(row.get('ticker') or '').upper()
        if not ticker:
            continue
        candles = cache.setdefault(ticker, list(get_candles(ticker, 320)))
        ev = evaluate_row(row, candles)
        if ev:
            evaluated.append(ev)
    report = {'days': args.days, 'rows': len(rows), 'evaluated': len(evaluated), 'summary': aggregate(evaluated), 'details': evaluated}
    print(format_brief(report) if args.brief else json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
