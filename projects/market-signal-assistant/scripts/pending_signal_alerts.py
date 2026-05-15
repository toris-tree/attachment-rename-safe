#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = Path('/home/tori/.openclaw/workspace/runtime/local/market-signal-alerts')
STATE_PATH = RUNTIME / 'state.json'
ETRADE_STATUS_PATH = ROOT.parents[1] / 'runtime' / 'local' / 'market-signal-assistant' / 'etrade' / 'status.json'

import sys
sys.path.insert(0, str(ROOT))
from common import ENGINE_DB, connect  # noqa: E402

BUY_ALERT_STATES = {'ACTIONABLE', 'CONFIRMED'}
HOLDING_ALERT_STATES = {'MATERIAL_EVENT'}
HOLDING_ALERT_STATUSES = {'MATERIAL_EVENT', 'EXIT_BIAS'}
SENTINEL_REPORTS = ROOT / 'reports'
MARKET_TZ = ZoneInfo('America/New_York')
REGULAR_MARKET_OPEN = time(9, 30)
REGULAR_MARKET_CLOSE = time(16, 0)
HARD_SEC_FLAGS = {'dilution', 'offering', 'merger', 'bankruptcy', 'auditor_change'}
HARD_EVENT_BLOCKERS = {'earnings_within_block_window', 'recent_split_or_split_event', 'corporate_action_uncertain'}
POSITIVE_EVENT_WORDS = {
    'raise', 'raises', 'raised', 'upgrade', 'upgraded', 'beat', 'beats', 'surge', 'surges', 'rally', 'rallies',
    'gain', 'gains', 'strong', 'bullish', 'record', 'profit', 'profits', 'growth', 'deal', 'partnership',
    'approval', 'approved', 'buy', 'outperform', 'positive', 'higher', 'wins', 'win', 'powers',
}
NEGATIVE_EVENT_WORDS = {
    'cut', 'cuts', 'lower', 'lowers', 'lowered', 'downgrade', 'downgraded', 'miss', 'misses', 'fall', 'falls',
    'fallen', 'drop', 'drops', 'plunge', 'plunges', 'lawsuit', 'investigation', 'bankruptcy', 'offering',
    'dilution', 'recall', 'sell', 'bearish', 'negative', 'risk', 'risks', 'probe', 'fraud', 'weak', 'behind',
}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def is_regular_market_hours(now: datetime | None = None) -> bool:
    local = (now or datetime.now(MARKET_TZ)).astimezone(MARKET_TZ)
    if local.weekday() >= 5:
        return False
    return REGULAR_MARKET_OPEN <= local.time() < REGULAR_MARKET_CLOSE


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


def etrade_auth_review(state: dict[str, Any], mark: bool = False) -> str:
    status = load_json(ETRADE_STATUS_PATH, {})
    if not isinstance(status, dict):
        return ''
    auth_state = str(status.get('status') or '').strip().lower()
    if auth_state not in {'expired', 'missing', 'error', 'reauth_required'}:
        return ''
    reason = str(status.get('reason') or auth_state).strip() or auth_state
    observed_at = str(status.get('detected_at') or status.get('updated_at') or '')
    key = f"etrade-auth:{auth_state}:{reason}"
    if not should_notify(state, key, observed_at, 240):
        return ''
    if mark:
        mark_notified(state, key, observed_at)
    if auth_state == 'expired':
        detail = 'E*TRADE quote auth expired; reauth is needed to restore live bid/ask coverage.'
    elif auth_state == 'missing':
        detail = 'E*TRADE quote auth is missing; live bid/ask coverage is unavailable until OAuth is completed.'
    elif auth_state == 'reauth_required':
        detail = 'E*TRADE reauth is pending; complete OAuth to restore live bid/ask coverage.'
    else:
        detail = f'E*TRADE quote auth problem ({reason}); live bid/ask coverage may be degraded.'
    return '\n'.join([
        'Market Signal Assistant — Provider attention',
        '',
        detail,
        'Effect: holdings/watchlist may fall back to data-incomplete execution checks.',
        'Action: re-run E*TRADE OAuth when convenient.',
        '',
        '→ Observe-only; no trades suggested.',
    ])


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


def _decode_snapshot(row: Any) -> dict[str, Any]:
    d = dict(row)
    try:
        d['state_vector'] = json.loads(d.get('state_vector_json') or '{}')
    except Exception:
        d['state_vector'] = {}
    return d


def _is_data_unavailable_snapshot(row: dict[str, Any]) -> bool:
    sv = row.get('state_vector', {}) or {}
    final_state = row.get('final_state') or sv.get('final_state')
    signal_state = sv.get('signal_state') or row.get('signal_state')
    data_health = sv.get('data_health') or row.get('data_health')
    return signal_state == 'DATA_BLOCKED' or final_state in {'DATA_BLOCKED', 'TIME_SYNC_BLOCKED'} or data_health in {'STALE', 'MISSING', 'UNKNOWN'}


def latest_snapshots(symbols: list[str], fallback_max_age_minutes: int | None = None) -> dict[str, dict[str, Any]]:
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
            latest = _decode_snapshot(row)
            selected = latest
            if fallback_max_age_minutes and _is_data_unavailable_snapshot(latest):
                candidates = con.execute(
                    'SELECT observed_at,symbol,final_state,regime_state,execution_state,state_vector_json,narrative_summary FROM state_snapshots WHERE symbol=? ORDER BY observed_at DESC, id DESC LIMIT 200',
                    (sym,),
                ).fetchall()
                for candidate_row in candidates:
                    candidate = _decode_snapshot(candidate_row)
                    if _is_data_unavailable_snapshot(candidate):
                        continue
                    if not is_fresh(str(candidate.get('observed_at') or ''), fallback_max_age_minutes):
                        break
                    candidate['fallback_from_data_unavailable'] = True
                    candidate['latest_observed_at'] = latest.get('observed_at')
                    selected = candidate
                    break
            out[sym] = selected
    return out


def refresh_scan() -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            [sys.executable, 'live/cli.py', 'scan'],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        return False, 'scan refresh timed out after 60s'

    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout or 'scan refresh failed').strip()
    try:
        json.loads(proc.stdout or '[]')
    except json.JSONDecodeError as exc:
        return False, f'scan refresh returned invalid JSON: {exc}'
    return True, ''


def is_fresh(observed_at: str, max_age_minutes: int) -> bool:
    dt = parse_iso(observed_at)
    if not dt:
        return False
    age = (datetime.now(timezone.utc) - dt).total_seconds() / 60
    return age <= max_age_minutes


def _num(value: Any, default: float = 0) -> float:
    return float(value) if isinstance(value, (int, float)) else default


def canonical_signal_state(row: dict[str, Any]) -> str:
    sv = row.get('state_vector', {}) or {}
    state = sv.get('signal_state') or row.get('signal_state')
    if state:
        return str(state)
    final = str(row.get('final_state') or sv.get('final_state') or 'WATCH')
    if final in {'DATA_BLOCKED', 'TIME_SYNC_BLOCKED'}:
        return 'DATA_BLOCKED'
    if final in {'TRADABILITY_BLOCKED', 'GOLDEN_ENTRY_BLOCKED'}:
        return 'BLOCKED'
    if final in {'GOLDEN_SUPPRESSED', 'GOLDEN_EXHAUSTED'}:
        return 'SUPPRESSED'
    if final == 'ACTIONABLE_GOLDEN':
        return 'ACTIONABLE'
    if final == 'CONFIRMED':
        return 'CONFIRMED'
    return 'WATCHLIST'


def notice_status(
    state: dict[str, Any],
    key: str,
    observed_at: str,
    cooldown_minutes: int,
    episode_gap_minutes: int | None = None,
) -> str:
    notices = state.setdefault('notices', {})
    prior = notices.get(key, {})
    if prior.get('observed_at') == observed_at:
        return 'duplicate_snapshot'

    observed_dt = parse_iso(observed_at)
    last_observed_dt = parse_iso(prior.get('last_observed_at') or prior.get('observed_at'))
    if episode_gap_minutes and observed_dt and last_observed_dt:
        gap_minutes = (observed_dt - last_observed_dt).total_seconds() / 60
        if 0 <= gap_minutes <= episode_gap_minutes:
            return 'same_episode'
        if gap_minutes > episode_gap_minutes:
            return 'notify'

    last_notified = parse_iso(prior.get('notified_at'))
    if last_notified:
        age = (datetime.now(timezone.utc) - last_notified).total_seconds() / 60
        if age < cooldown_minutes:
            return 'cooldown'
    return 'notify'


def record_notice_observation(
    state: dict[str, Any],
    key: str,
    observed_at: str,
    decision: str,
    notified: bool = False,
) -> None:
    notices = state.setdefault('notices', {})
    prior = notices.get(key, {})
    if decision == 'notify' or not prior.get('episode_started_at'):
        episode_started_at = observed_at
    else:
        episode_started_at = prior.get('episode_started_at')
    updated = dict(prior)
    updated.update({
        'state_key': key,
        'episode_started_at': episode_started_at,
        'last_observed_at': observed_at,
        'last_decision': decision,
        'last_decision_at': now_iso(),
    })
    if notified:
        updated['observed_at'] = observed_at
        updated['notified_at'] = now_iso()
    notices[key] = updated


def sell_review(row: dict[str, Any]) -> dict[str, Any]:
    sv = row.get('state_vector', {}) or {}
    reasons: list[str] = []
    severity = 'HOLD'

    final_state = row.get('final_state') or sv.get('final_state')
    signal_state = canonical_signal_state(row)
    price = sv.get('contexts', {}).get('price', {}) if isinstance(sv.get('contexts'), dict) else {}
    regime = sv.get('regime_state') or row.get('regime_state')
    execution = sv.get('execution_state') or row.get('execution_state')
    data_health = sv.get('data_health') or row.get('data_health')

    data_unavailable = signal_state == 'DATA_BLOCKED' or final_state == 'DATA_BLOCKED' or data_health in {'STALE', 'MISSING', 'UNKNOWN'}
    data_gaps = sv.get('data_gaps') or []
    if data_unavailable:
        reasons.append('market data is stale or unavailable')
        severity = 'DATA_UNAVAILABLE'
    elif data_gaps:
        reasons.append('required signal input missing: ' + ', '.join(map(str, data_gaps[:4])))
        severity = 'DATA_INCOMPLETE'
        signal_state = 'DATA_INCOMPLETE'
    elif signal_state == 'BLOCKED':
        reasons.append('signal is blocked by hard risk checks')
        severity = 'REVIEW'
    elif signal_state == 'SUPPRESSED':
        reasons.append('valid setup is suppressed by macro/regime/event context')
        severity = 'REVIEW'
    elif signal_state == 'WATCHLIST':
        reasons.append('signal weakening')
        severity = 'REVIEW'

    if not data_unavailable and final_state in {'WATCH', 'GOLDEN_EXHAUSTED', 'GOLDEN_ENTRY_BLOCKED'} and 'signal weakening' not in reasons:
        reasons.append('signal weakening')
        severity = 'REVIEW'

    if not data_unavailable and price.get('trend_state') == 'BELOW_20MA':
        reasons.append('price lost short-term trend')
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

    if not reasons:
        reasons.append('no major holding risk signal')

    return {
        'symbol': row['symbol'],
        'status': severity,
        'signal_state': signal_state,
        'final_state': final_state,
        'regime': regime,
        'execution': execution,
        'reasons': sorted(set(reasons), key=reasons.index),
        'observed_at': row.get('observed_at'),
        'fallback_from_data_unavailable': bool(row.get('fallback_from_data_unavailable')),
        'latest_observed_at': row.get('latest_observed_at'),
    }


def _event_direction(news: dict[str, Any], reasons: list[str]) -> tuple[str, str]:
    text_parts: list[str] = []
    for headline in news.get('headlines', []) or []:
        if isinstance(headline, dict):
            text_parts.append(str(headline.get('title') or ''))
    text_parts.extend(reasons)
    text = ' '.join(text_parts).lower()
    pos = sum(1 for word in POSITIVE_EVENT_WORDS if word in text)
    neg = sum(1 for word in NEGATIVE_EVENT_WORDS if word in text)
    if neg > pos:
        return '🔴', 'likely negative'
    if pos > neg:
        return '🟢', 'likely positive'
    return '🟡', 'direction unclear'


def material_event_review(row: dict[str, Any]) -> dict[str, Any] | None:
    sv = row.get('state_vector', {}) or {}
    contexts = sv.get('contexts', {}) if isinstance(sv.get('contexts'), dict) else {}
    event = contexts.get('event', {}) if isinstance(contexts.get('event'), dict) else {}
    news = contexts.get('news', {}) if isinstance(contexts.get('news'), dict) else {}
    sec = event.get('sec', {}) if isinstance(event.get('sec'), dict) else {}

    reasons: list[str] = []
    event_blockers = {str(x) for x in event.get('blockers', []) or []}
    sec_flags = {str(x) for x in sec.get('event_flags', []) or []}
    hard_event_hits = sorted(event_blockers & HARD_EVENT_BLOCKERS)
    hard_sec_hits = sorted(sec_flags & HARD_SEC_FLAGS)
    if hard_event_hits:
        reasons.append('hard event risk: ' + ', '.join(hard_event_hits))
    if hard_sec_hits:
        reasons.append('SEC/material filing risk: ' + ', '.join(hard_sec_hits))
    # Off-hours interruptions must come from official/hard event sources only.
    # GDELT/news terms remain context in ticker briefs, not a reason to wake Sam.
    if news.get('binary_event_risk') is True:
        pass

    if not reasons:
        return None

    direction_icon, direction_label = _event_direction(news, reasons)
    signature = '|'.join(reasons)
    return {
        'symbol': row['symbol'],
        'status': 'MATERIAL_EVENT',
        'signal_state': 'MATERIAL_EVENT',
        'final_state': row.get('final_state') or sv.get('final_state'),
        'regime': sv.get('regime_state') or row.get('regime_state'),
        'execution': sv.get('execution_state') or row.get('execution_state'),
        'reasons': reasons,
        'direction_icon': direction_icon,
        'direction_label': direction_label,
        'observed_at': row.get('observed_at'),
        'material_event_signature': signature,
    }


def should_notify(state: dict[str, Any], key: str, observed_at: str, cooldown_minutes: int) -> bool:
    notices = state.setdefault('notices', {})
    prior = notices.get(key, {})
    if prior.get('observed_at') == observed_at:
        return False
    last = parse_iso(prior.get('notified_at'))
    if last:
        age = (datetime.now(timezone.utc) - last).total_seconds() / 60
        if age < cooldown_minutes:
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
    confidence = sv.get('signal_confidence') or sv.get('confidence')
    display_state = str(row.get('final_state') or sv.get('final_state') or canonical_signal_state(row))
    bits = [f"{row['symbol']} — {display_state} ({source})"]
    bits.append(f"Market: {row.get('regime_state')} | Confidence: {confidence}")
    if why:
        bits.append('Why now: ' + '; '.join(map(str, why[:3])))
    bits.append('Observe-only — no action suggested.')
    return '\n'.join(bits)


def _display_time(iso: Any) -> str:
    dt = parse_iso(str(iso) if iso else None)
    if not dt:
        return 'previous snapshot'
    return dt.strftime('%H:%MZ')


def summarize_reason(reasons: list[str]) -> str:
    if any(str(r).startswith(('material news/event risk detected', 'SEC/material filing risk', 'hard event risk')) for r in reasons):
        return '; '.join(reasons[:2]).capitalize() + '.'
    if 'market data is stale or unavailable' in reasons:
        return 'Market data is stale or unavailable.'
    if any(str(r).startswith('required signal input missing') for r in reasons):
        return '; '.join(reasons[:1]).capitalize() + '.'
    if 'price lost short-term trend' in reasons and 'signal weakening' in reasons:
        return 'Signal weakened and price lost short-term trend.'
    if 'signal is blocked by hard risk checks' in reasons:
        return 'Signal is blocked by hard risk checks.'
    if 'valid setup is suppressed by macro/regime/event context' in reasons:
        return 'Signal is valid but suppressed by current conditions.'
    if 'signal weakening' in reasons:
        return 'Signal weakening.'
    return '; '.join(reasons[:2]).capitalize() + '.'


def format_grouped_holding_alert(reviews: list[dict[str, Any]]) -> str:
    by_state: dict[str, list[dict[str, Any]]] = {}
    for r in reviews:
        by_state.setdefault(str(r['signal_state']), []).append(r)

    regimes = sorted({str(r.get('regime')) for r in reviews if r.get('regime')})
    lines = ['Market Signal Assistant — Alert', '']
    state_labels = {'DATA_BLOCKED': 'DATA_UNAVAILABLE'}
    for state in ['MATERIAL_EVENT', 'BLOCKED', 'SUPPRESSED', 'WATCHLIST', 'DATA_BLOCKED', 'DATA_INCOMPLETE']:
        rows = by_state.get(state) or []
        if not rows:
            continue
        lines.append(f"{state_labels.get(state, state)}:")
        if state == 'DATA_BLOCKED' and len(rows) > 3:
            symbols = ', '.join(str(r['symbol']) for r in rows)
            lines.append(f"- {len(rows)} holdings affected ({symbols}): Market data is stale or unavailable.")
        else:
            for r in rows:
                suffix = ''
                if r.get('fallback_from_data_unavailable'):
                    suffix = f" (using last usable snapshot from {_display_time(r.get('observed_at'))})"
                prefix = ''
                if r.get('signal_state') == 'MATERIAL_EVENT':
                    prefix = f"{r.get('direction_icon', '🟡')} {r.get('direction_label', 'direction unclear')} — "
                lines.append(f"- {r['symbol']}: {prefix}{summarize_reason(r['reasons'])}{suffix}")
        lines.append('')
    if regimes:
        ctx = ', '.join(regimes)
        all_data_unavailable = all(r.get('signal_state') == 'DATA_BLOCKED' for r in reviews)
        if all_data_unavailable:
            context = f'Market data is stale or unavailable in {ctx}; no action suggested.'
        elif any(r.get('signal_state') == 'DATA_INCOMPLETE' for r in reviews):
            context = f'Required data is incomplete in {ctx}; MSA should not be treated as reliable until the source gap is fixed.'
        elif any(r.get('signal_state') == 'MATERIAL_EVENT' for r in reviews):
            context = f'Material event/news risk detected in {ctx}; review manually. No trade was placed.'
        else:
            context = f'Signals weakening or blocked in {ctx}; no action suggested.'
        lines.extend(['Context:', context, ''])
    lines.append('→ Monitor holdings; no action suggested.')
    return '\n'.join(lines).strip()


def latest_sentinel_review(state: dict[str, Any], mark: bool = False) -> str:
    policy = load_json(ROOT / 'config' / 'alert_policy.json', {})
    if not bool(policy.get('sentinel_escalation_enabled', True)):
        return ''
    reports = sorted(SENTINEL_REPORTS.glob('cycle-*.json'))
    if not reports:
        return ''
    latest = reports[-1]
    try:
        report = json.loads(latest.read_text(encoding='utf-8'))
    except Exception:
        return ''
    findings = [str(x) for x in report.get('findings', []) or []]
    if not findings:
        return ''
    key = f"sentinel:{latest.name}:{'|'.join(findings[:3])}"
    cooldown = int(policy.get('sentinel_escalation_cooldown_minutes', 360))
    observed_at = str(report.get('ts') or latest.stat().st_mtime)
    if not should_notify(state, key, observed_at, cooldown):
        return ''
    if mark:
        mark_notified(state, key, observed_at)
    metrics = report.get('metrics', {}) if isinstance(report.get('metrics'), dict) else {}
    states = metrics.get('final_states', {}) if isinstance(metrics.get('final_states'), dict) else {}
    return '\n'.join([
        'Market Signal Assistant — Sentinel needs review',
        '',
        'Sentinel is not allowed to self-apply changes. It found a gated issue and escalated instead.',
        f"Findings: {', '.join(findings[:5])}",
        f"States: {json.dumps(states, sort_keys=True)}",
        f"Report: {latest.name}",
        '',
        '→ No trading action. Review/fix before trusting further noisy alerts.',
    ])


def build_alerts(mark: bool = False) -> str:
    policy = load_json(ROOT / 'config' / 'alert_policy.json', {})
    cooldown = int(policy.get('cooldown_minutes', 240))
    episode_gap = int(policy.get('episode_gap_minutes', 90))
    max_data_age = int(policy.get('max_data_age_minutes', 30))
    fallback_max_age = int(policy.get('fallback_snapshot_max_age_minutes', 240))
    if bool(policy.get('refresh_before_alerts', True)):
        ok, error = refresh_scan()
        if not ok:
            state = load_json(STATE_PATH, {'notices': {}})
            state['last_checked_at'] = now_iso()
            state['last_refresh_error'] = error
            if mark:
                write_json(STATE_PATH, state)
            return ''
    # Holding alert dedupe should be coarser than legacy final-state dedupe to avoid
    # repeated C/PG/T-style spam when internal final_state changes but canonical state does not.
    holding_cooldown = int(policy.get('holding_cooldown_minutes', max(60, cooldown)))
    material_event_cooldown = int(policy.get('material_event_cooldown_minutes', max(60, cooldown)))
    watchlist = load_watchlist()
    holdings = load_active_holdings()
    universe = sorted(set(watchlist) | set(holdings))
    latest_by_symbol = latest_snapshots(universe)
    state = load_json(STATE_PATH, {'notices': {}})
    state.pop('last_refresh_error', None)
    market_open = is_regular_market_hours()
    holding_snapshots = latest_snapshots(holdings, fallback_max_age) if market_open else latest_by_symbol
    messages: list[str] = []
    etrade_msg = etrade_auth_review(state, mark=mark)
    if etrade_msg:
        messages.append(etrade_msg)
    sentinel_msg = latest_sentinel_review(state, mark=mark)
    if sentinel_msg:
        messages.append(sentinel_msg)

    if market_open:
        for sym in universe:
            row = latest_by_symbol.get(sym)
            if not row:
                continue
            observed_at = str(row.get('observed_at') or '')
            if not is_fresh(observed_at, max_data_age):
                continue
            signal_state = canonical_signal_state(row)
            source = 'holding+watchlist' if sym in holdings and sym in watchlist else ('holding' if sym in holdings else 'watchlist')
            if signal_state in BUY_ALERT_STATES:
                key = f'buy:{sym}:{signal_state}'
                decision = notice_status(state, key, observed_at, cooldown, episode_gap_minutes=episode_gap)
                if mark:
                    record_notice_observation(state, key, observed_at, decision, notified=decision == 'notify')
                if decision == 'notify':
                    messages.append(format_buy(row, source))

    holding_reviews: list[dict[str, Any]] = []
    for sym in holdings:
        row = holding_snapshots.get(sym)
        if not row:
            continue
        observed_at = str(row.get('observed_at') or '')
        if market_open:
            if not (is_fresh(observed_at, max_data_age) or row.get('fallback_from_data_unavailable')):
                continue
            review = sell_review(row)
            key = f"holding-risk:{sym}:{review['signal_state']}"
            cooldown_for_review = holding_cooldown
        else:
            if not is_fresh(observed_at, max_data_age):
                continue
            sv = row.get('state_vector', {}) or {}
            if sv.get('data_gaps'):
                review = sell_review(row)
                key = f"holding-data-gap:{sym}:{','.join(map(str, sv.get('data_gaps') or []))}"
                cooldown_for_review = holding_cooldown
            else:
                review = material_event_review(row)
                key = f"material-event:{sym}:{review.get('material_event_signature', '')}" if review else ''
                cooldown_for_review = material_event_cooldown
            if not review:
                continue
        if review['status'] in HOLDING_ALERT_STATUSES and review['signal_state'] in HOLDING_ALERT_STATES:
            decision = notice_status(state, key, observed_at, cooldown_for_review, episode_gap_minutes=episode_gap)
            if mark:
                record_notice_observation(state, key, observed_at, decision, notified=decision == 'notify')
            if decision == 'notify':
                holding_reviews.append(review)

    if holding_reviews:
        messages.append(format_grouped_holding_alert(holding_reviews))

    state['last_checked_at'] = now_iso()
    state['last_universe'] = universe
    state['last_holdings'] = holdings
    state['last_watchlist'] = watchlist
    if mark:
        write_json(STATE_PATH, state)

    if not messages:
        return ''
    return '\n\n---\n\n'.join(messages)


def main() -> int:
    ap = argparse.ArgumentParser(description='Emit pending Market Signal Assistant alerts for delivery.')
    ap.add_argument('--mark-sent', action='store_true', help='record emitted alerts in cooldown state')
    ap.add_argument('--no-sentinel', action='store_true', help='suppress Sentinel health escalations; use when Sentinel has a separate review-first path')
    args = ap.parse_args()
    msg = build_alerts(mark=args.mark_sent)
    if args.no_sentinel and msg:
        blocks = [block.strip() for block in msg.split('\n\n---\n\n') if block.strip()]
        blocks = [block for block in blocks if not block.startswith('Market Signal Assistant — Sentinel needs review')]
        msg = '\n\n---\n\n'.join(blocks)
    if msg:
        print(msg)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
