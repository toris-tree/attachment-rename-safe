#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = Path('/home/tori/.openclaw/workspace/runtime/local/market-signal-alerts')
STATE_PATH = RUNTIME / 'state.json'

import sys
sys.path.insert(0, str(ROOT))
from common import ENGINE_DB, connect  # noqa: E402

BUY_ALERT_STATES = {'ACTIONABLE_GOLDEN'}
SELL_ALERT_STATUSES = {'REVIEW', 'EXIT_BIAS'}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00'))
    except Exception:
        return None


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


def load_watchlist() -> list[str]:
    data = load_json(ROOT / 'config' / 'watchlist.json', {})
    return [str(x).upper() for x in data.get('tickers', []) if str(x).strip()]


def load_active_holdings() -> list[str]:
    data = load_json(ROOT / 'holdings' / 'holdings.json', {'holdings': []})
    out = []
    for h in data.get('holdings', []):
        if isinstance(h, dict) and h.get('active', True) and h.get('symbol'):
            out.append(str(h['symbol']).upper())
    return out


def latest_snapshots(symbols: list[str]) -> dict[str, dict[str, Any]]:
    if not symbols:
        return {}
    out: dict[str, dict[str, Any]] = {}
    with connect(ENGINE_DB) as con:
        for sym in symbols:
            row = con.execute(
                'SELECT observed_at,symbol,final_state,regime_state,execution_state,state_vector_json,narrative_summary FROM state_snapshots WHERE symbol=? ORDER BY observed_at DESC, id DESC LIMIT 1',
                (sym,),
            ).fetchone()
            if not row:
                continue
            d = dict(row)
            try:
                d['state_vector'] = json.loads(d.get('state_vector_json') or '{}')
            except Exception:
                d['state_vector'] = {}
            out[sym] = d
    return out


def _num(value: Any, default: float = 0) -> float:
    return float(value) if isinstance(value, (int, float)) else default


def sell_review(row: dict[str, Any]) -> dict[str, Any]:
    sv = row.get('state_vector', {}) or {}
    reasons: list[str] = []
    severity = 'HOLD'

    final_state = row.get('final_state') or sv.get('final_state')
    price = sv.get('contexts', {}).get('price', {}) if isinstance(sv.get('contexts'), dict) else {}
    regime = sv.get('regime_state') or row.get('regime_state')
    execution = sv.get('execution_state') or row.get('execution_state')
    data_health = sv.get('data_health') or row.get('data_health')

    if final_state == 'DATA_BLOCKED' or data_health in {'STALE', 'MISSING', 'UNKNOWN'}:
        reasons.append('market data is stale or unavailable')
        severity = 'DATA_UNAVAILABLE'

    if final_state in {'WATCH', 'GOLDEN_EXHAUSTED', 'GOLDEN_ENTRY_BLOCKED'}:
        reasons.append('signal has weakened')
        severity = 'REVIEW'

    if price.get('trend_state') == 'BELOW_20MA':
        reasons.append('price broke below short-term trend')
        severity = 'REVIEW'

    latest_close = _num(price.get('latest_close'))
    ma20 = _num(price.get('ma20'))
    volume_zscore = _num(price.get('volume_zscore'))
    if latest_close and ma20 and latest_close < ma20 and volume_zscore >= 1.5:
        reasons.append('weakness is happening on elevated volume')
        severity = 'EXIT_BIAS'

    if regime in {'RISK_OFF', 'PANIC'}:
        reasons.append('market regime has turned risky')
        severity = 'EXIT_BIAS'

    if execution in {'LIQUIDITY_MIRAGE', 'BLOCKED'}:
        reasons.append('exit/entry quality has degraded')
        if severity == 'HOLD':
            severity = 'CAUTION'

    if not reasons:
        reasons.append('no major sell-review warning')

    return {
        'symbol': row['symbol'],
        'status': severity,
        'final_state': final_state,
        'regime': regime,
        'execution': execution,
        'reasons': reasons,
    }


def should_notify(state: dict[str, Any], key: str, observed_at: str, cooldown_minutes: int) -> bool:
    notices = state.setdefault('notices', {})
    prior = notices.get(key, {})
    if prior.get('observed_at') == observed_at:
        return False
    last = parse_iso(prior.get('notified_at'))
    if last:
        age = (datetime.now(timezone.utc) - last).total_seconds() / 60
        if age < cooldown_minutes and prior.get('state_key') == key:
            return False
    return True


def mark_notified(state: dict[str, Any], key: str, observed_at: str) -> None:
    state.setdefault('notices', {})[key] = {
        'observed_at': observed_at,
        'notified_at': now_iso(),
        'state_key': key,
    }


def format_buy(row: dict[str, Any], source: str) -> str:
    sv = row.get('state_vector', {}) or {}
    why = sv.get('why_now') or []
    confidence = sv.get('confidence')
    quality = sv.get('signal_quality')
    bits = [f"{row['symbol']}: ACTIONABLE_GOLDEN ({source})"]
    bits.append(f"Market: {row.get('regime_state')} | Execution: {row.get('execution_state')} | Confidence: {confidence} | Quality: {quality}")
    if why:
        bits.append('Why now: ' + '; '.join(map(str, why[:3])))
    bits.append('Observe-only — no trade was placed.')
    return '\n'.join(bits)


def format_sell(r: dict[str, Any]) -> str:
    label = {'REVIEW': 'Review sell/trim', 'EXIT_BIAS': 'Exit bias'}[r['status']]
    return (
        f"{r['symbol']}: {label} (holding)\n"
        f"Signal: {r['final_state']} | Market: {r['regime']} | Execution: {r['execution']}\n"
        f"Reason: " + '; '.join(r['reasons'][:3]) + "\n"
        "Observe-only — no trade was placed."
    )


def build_alerts(mark: bool = False) -> str:
    policy = load_json(ROOT / 'config' / 'alert_policy.json', {})
    cooldown = int(policy.get('cooldown_minutes', 240))
    watchlist = load_watchlist()
    holdings = load_active_holdings()
    universe = sorted(set(watchlist) | set(holdings))
    snapshots = latest_snapshots(universe)
    state = load_json(STATE_PATH, {'notices': {}})
    messages: list[str] = []

    for sym in universe:
        row = snapshots.get(sym)
        if not row:
            continue
        observed_at = str(row.get('observed_at') or '')
        final_state = str(row.get('final_state') or '')
        source = 'holding+watchlist' if sym in holdings and sym in watchlist else ('holding' if sym in holdings else 'watchlist')
        if final_state in BUY_ALERT_STATES:
            key = f'buy:{sym}:{final_state}'
            if should_notify(state, key, observed_at, cooldown):
                messages.append(format_buy(row, source))
                if mark:
                    mark_notified(state, key, observed_at)

    for sym in holdings:
        row = snapshots.get(sym)
        if not row:
            continue
        observed_at = str(row.get('observed_at') or '')
        review = sell_review(row)
        if review['status'] in SELL_ALERT_STATUSES:
            key = f"sell:{sym}:{review['status']}:{review['final_state']}"
            if should_notify(state, key, observed_at, cooldown):
                messages.append(format_sell(review))
                if mark:
                    mark_notified(state, key, observed_at)

    state['last_checked_at'] = now_iso()
    state['last_universe'] = universe
    state['last_holdings'] = holdings
    state['last_watchlist'] = watchlist
    if mark:
        write_json(STATE_PATH, state)

    if not messages:
        return ''
    return 'Market Signal Assistant live alert\n\n' + '\n\n'.join(messages)


def main() -> int:
    ap = argparse.ArgumentParser(description='Emit pending Market Signal Assistant alerts for Signal delivery.')
    ap.add_argument('--mark-sent', action='store_true', help='record emitted alerts in cooldown state')
    args = ap.parse_args()
    msg = build_alerts(mark=args.mark_sent)
    if msg:
        print(msg)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
