from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from common import ENGINE_DB, connect, now_iso, pretty_json
from live.eval_entry_policy import build_eval_entry_fields
from live.candidate_quality import evaluate_live_candidate, get_candles
from live.market_data_store import persist_evaluation_candles
from live.corporate_actions_context import compute_corporate_actions_context
from live.holdings_analysis import build_position_monitor_report, format_position_monitor_brief as format_holdings_position_monitor_brief
from live.holdings_state import active_holdings_map, active_holding_symbols
from live.portfolio_constraints import (
    load_constraints as _pc_load_constraints,
    load_sector_map as _pc_load_sector_map,
    compute_portfolio_exposure as _pc_compute_exposure,
    check_candidate_constraints as _pc_check_candidate,
    check_holdings_constraints as _pc_check_holdings,
    apply_constraint_downgrade as _pc_apply_downgrade,
)
from scripts.candidate_radar import universe as candidate_radar_universe
from scripts.pending_signal_alerts import load_active_holdings, load_watchlist

ROOT = Path(__file__).resolve().parents[1]
SMART_UNIVERSE = ROOT / 'config' / 'smart_universe.json'
WATCHLIST_PATH = ROOT / 'config' / 'watchlist.json'
HOLDINGS_PATH = ROOT / 'holdings' / 'holdings.json'
RUNTIME_DIR = ROOT / 'runtime' / 'local' / 'msa-alerts'
ALERT_LOG = RUNTIME_DIR / 'candidate_alert_candidates.jsonl'
POSITION_LOG = RUNTIME_DIR / 'position_lifecycle.jsonl'

ACTIONABLE_CATEGORIES = {'GOOD_ENTRY_CANDIDATE'}
WATCH_CATEGORIES = {
    'GOOD_STOCK_WATCH_PULLBACK',
    'BREAKOUT_CONFIRMATION_PENDING',
    'QUALITY_UNKNOWN_MOMENTUM_OK',
    'SPECULATIVE_MOMENTUM_HIGH_RISK',
}
WARNING_CATEGORIES = {
    'ROLLOVER_RISK',
    'FAILED_BREAKOUT_AVOID',
    'MOMENTUM_EXTENDED_DO_NOT_CHASE',
}
SPECULATIVE_CATEGORIES = {'SPECULATIVE_MOMENTUM_HIGH_RISK', 'SPECULATIVE_STARTER'}
EXTREME_ACTIONABLE_SCORE = 90.0
MAX_CANDIDATE_ALERTS_PER_DAY = 3
MAX_IMMEDIATE_CANDIDATE_ALERTS_PER_RUN = 1
SEVERE_STOP_DISTANCE_PCT = 10.0
REDUCED_STOP_DISTANCE_PCT = 7.0
REWARD_RISK_MIN_ACTIONABLE = 2.0

TIER_PRIORITY = {
    'HOLDING_RISK_WARNING': 0,
    'ACTIONABLE_CANDIDATE': 1,
    'CONFIRMED_CLEAN_CANDIDATE': 2,
    'HIGH_PRIORITY_WATCH': 3,
    'SUPPRESSED': 9,
}

# ---------------------------------------------------------------------------
# Evaluation readiness: plain suppression reasons (for --brief output and audit)
# ---------------------------------------------------------------------------
SUPPRESSION_PLAIN_REASONS: dict[str, str] = {
    'max_3_per_day_cap': 'Suppressed because the daily alert cap was already used.',
    'max_1_immediate_per_run': 'Suppressed because this scan already used its immediate alert slot.',
    'active_position_candidate_promoted_to_monitor': 'Suppressed because this ticker is already tracked as an active position.',
    'active_holding_candidate_promoted_to_monitor': 'Suppressed because this ticker is already tracked as an active holding.',
    'dedupe_daily': 'Suppressed because this ticker was already selected today.',
    'portfolio_risk_watch_only': 'Suppressed because portfolio exposure rules would block adding risk.',
    'severe_regime_block': 'Suppressed because the market regime is not supportive.',
    'extended': 'Suppressed because the move is extended and reward/risk is not clean.',
    'severe_extension': 'Suppressed because the move is extended and reward/risk is not clean.',
    'stop_too_wide': 'Suppressed because the stop distance is too wide for this setup.',
    'below_actionable_threshold': 'Suppressed because the candidate score is below the actionable threshold.',
    'liquidity_weak': 'Suppressed because liquidity is too low for a quality entry.',
    'missing_entry_zone': 'Suppressed because no clean entry zone could be determined.',
    'missing_invalidation': 'Suppressed because no invalidation level could be determined.',
    'reward_risk_below_2': 'Suppressed because the reward-to-risk ratio is below 2:1.',
    'rollover_risk': 'Suppressed because the setup shows rollover risk.',
    'failed_setup': 'Suppressed because the setup has failed or is at high risk of failure.',
    'not_alert_group': 'Suppressed because this ticker did not reach any alert group.',
    'speculative_score_too_low': 'Suppressed because the speculative candidate score is too low.',
    'ranked_below_cutoff': 'Suppressed because other candidates ranked higher in this cycle.',
    'event_risk': 'Suppressed because event or earnings risk is too close.',
}

# Suppression reasons that represent policy/cap blocks (not intrinsic quality failures).
# Used to determine suppression_control_eligible for the sent-vs-suppressed comparison.
_CONTROL_ELIGIBLE_SUPPRESSION_REASONS: frozenset[str] = frozenset({
    'max_3_per_day_cap',
    'max_1_immediate_per_run',
    'portfolio_risk_watch_only',
    'dedupe_daily',
    'severe_regime_block',
    'stop_too_wide',
})

# Categories that were "close to actionable" — eligible for control-group comparison.
_CONTROL_ELIGIBLE_CATEGORIES: frozenset[str] = frozenset({
    'GOOD_ENTRY_CANDIDATE',
    'BREAKOUT_CONFIRMATION_PENDING',
    'GOOD_STOCK_WATCH_PULLBACK',
    'QUALITY_UNKNOWN_MOMENTUM_OK',
    'CATALYST_HOLD',
    'SPECULATIVE_STARTER',
})


@dataclass
class PositionRecord:
    ticker: str
    entry_price: float
    entry_date: str
    planned_horizon: str
    opened_at: str
    current_event: dict[str, Any]


def _suppression_plain_reason(code: str | None) -> str | None:
    """Map a raw suppression reason code to a human-readable sentence."""
    if not code:
        return None
    known = SUPPRESSION_PLAIN_REASONS.get(code)
    if known:
        return known
    return f"Suppressed: {code.replace('_', ' ')}."


def _suppression_control_eligible(
    suppression_reason: str | None,
    internal_category: str | None,
) -> tuple[bool, str]:
    """Return (eligible, reason_code) for sent-vs-suppressed control comparison.

    Eligible only when:
      - The internal_category was otherwise close to actionable, AND
      - The suppression came from a policy/cap/external reason (not intrinsic quality).
    """
    if not suppression_reason:
        return False, 'not_suppressed'
    cat = str(internal_category or '')
    if cat not in _CONTROL_ELIGIBLE_CATEGORIES:
        return False, f'category_not_close_to_actionable:{cat}'
    if suppression_reason in _CONTROL_ELIGIBLE_SUPPRESSION_REASONS:
        return True, f'policy_suppressed:{suppression_reason}'
    return False, f'quality_suppressed:{suppression_reason}'


def _universe_snapshot(symbols: list[str]) -> dict[str, Any]:
    """Compute a stable snapshot hash of the candidate universe for this run."""
    sorted_syms = sorted({s.upper() for s in symbols if s})
    members_hash = hashlib.sha256('|'.join(sorted_syms).encode()).hexdigest()[:16]
    snap_id = f'univ-{members_hash}'
    return {
        'watchlist_snapshot_id': snap_id,
        'universe_snapshot_id': snap_id,
        'source_universe_name': 'watchlist_holdings_radar',
        'source_universe_members_hash': members_hash,
        'source_universe_size': len(sorted_syms),
    }


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return default


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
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


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps(row, sort_keys=True) + '\n')


def _n(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _fmt(value: Any, digits: int = 2) -> str | None:
    try:
        return f"{float(value):.{digits}f}"
    except Exception:
        return None


def _today_utc() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _load_thresholds() -> dict[str, Any]:
    return _load_json(SMART_UNIVERSE, {
        'strong_entry_threshold': 70,
        'escalate_entry_threshold': 75,
    })


def _watchlist_symbols() -> set[str]:
    return {str(t).upper() for t in load_watchlist()}


def _holding_symbols() -> set[str]:
    return set(active_holding_symbols(refresh=True)) | {str(t).upper() for t in load_active_holdings()}


def _candidate_radar_symbols() -> set[str]:
    return {str(t).upper() for t in candidate_radar_universe() if str(t).strip()}


def _bucket_tags(ticker: str, row: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    price = row.get('price') or {}
    latest = _n(price.get('latest_close'))
    adv = _n(price.get('avg_dollar_volume_20'))
    atr14 = _n(price.get('atr14'))
    atr_pct = (atr14 / latest * 100.0) if latest > 0 and atr14 > 0 else 0.0
    mega_cap_names = {'AAPL', 'MSFT', 'META', 'AMZN', 'GOOGL', 'NVDA', 'AVGO', 'TSLA', 'NFLX'}
    if ticker in mega_cap_names or adv >= 500_000_000:
        tags.append('mega_cap')
    if atr_pct >= 5.0:
        tags.append('high_beta')
    if row.get('final_candidate_category') in SPECULATIVE_CATEGORIES or latest < 10:
        tags.append('speculative')
    if not tags:
        tags.append('general_equity')
    return tags


def _parse_horizon_days(text: str) -> tuple[int, int]:
    raw = str(text or '').strip().lower().replace('trading days', 'd').replace('trading day', 'd').replace('days', 'd').replace('day', 'd')
    raw = raw.replace(' ', '')
    if '-' in raw:
        left, right = raw.split('-', 1)
        left = left.rstrip('d')
        right = right.rstrip('d')
        try:
            return max(1, int(left)), max(1, int(right))
        except Exception:
            return 1, 3
    try:
        value = int(raw.rstrip('d'))
        return value, value
    except Exception:
        return 1, 3


def _days_held(entry_date: str) -> int:
    try:
        d = datetime.fromisoformat(entry_date).date()
    except Exception:
        return 0
    return max(0, (_today_date() - d).days)


def _today_date():
    return datetime.now(timezone.utc).date()


def load_active_positions() -> dict[str, PositionRecord]:
    active: dict[str, PositionRecord] = {}
    for row in _read_jsonl(POSITION_LOG):
        event = str(row.get('event') or '')
        ticker = str(row.get('ticker') or '').upper()
        if not ticker:
            continue
        if event == 'position_open':
            active[ticker] = PositionRecord(
                ticker=ticker,
                entry_price=_n(row.get('entry_price')),
                entry_date=str(row.get('entry_date') or ''),
                planned_horizon=str(row.get('planned_horizon') or '1-3d'),
                opened_at=str(row.get('timestamp') or ''),
                current_event=row,
            )
        elif event == 'position_close':
            active.pop(ticker, None)
    return active


def position_open(ticker: str, entry_price: float, entry_date: str, planned_horizon: str) -> dict[str, Any]:
    row = {
        'timestamp': now_iso(),
        'event': 'position_open',
        'ticker': ticker.upper(),
        'entry_price': round(float(entry_price), 4),
        'entry_date': entry_date,
        'planned_horizon': planned_horizon,
    }
    _append_jsonl(POSITION_LOG, row)
    return row


def position_close(ticker: str, exit_price: float, reason: str) -> dict[str, Any]:
    row = {
        'timestamp': now_iso(),
        'event': 'position_close',
        'ticker': ticker.upper(),
        'exit_price': round(float(exit_price), 4),
        'reason': reason,
    }
    _append_jsonl(POSITION_LOG, row)
    return row


def _latest_live_rows(symbols: set[str]) -> dict[str, dict[str, Any]]:
    if not symbols:
        return {}
    out: dict[str, dict[str, Any]] = {}
    with connect(ENGINE_DB) as con:
        q = ','.join('?' for _ in symbols)
        rows = con.execute(
            f"""
            select symbol, final_state, execution_state, confidence, created_at, narrative_summary
            from signals
            where symbol in ({q})
            order by datetime(created_at) desc
            """,
            tuple(sorted(symbols)),
        ).fetchall()
    for row in rows:
        sym = str(row['symbol']).upper()
        if sym not in out:
            out[sym] = dict(row)
    return out


def _risk_flag_count(row: dict[str, Any]) -> int:
    count = 0
    if _n(row.get('extension_penalty')) >= 15:
        count += 1
    if _n(row.get('rollover_penalty')) >= 15:
        count += 1
    if _n(row.get('failed_breakout_penalty')) >= 20:
        count += 1
    if row.get('hostile_regime_flag'):
        count += 1
    if row.get('confirmed_bad_liquidity_flag'):
        count += 1
    return count


def _distance_to_entry(row: dict[str, Any]) -> float:
    latest = _n((row.get('price') or {}).get('latest_close'), -1)
    entry = _n(row.get('suggested_entry_price'), -1)
    if latest <= 0 or entry <= 0:
        return 9999.0
    return abs(latest - entry) / entry


def _event_risk_summary(symbol: str) -> dict[str, Any]:
    try:
        corp = compute_corporate_actions_context(symbol)
    except Exception:
        return {'flag': 'unknown', 'summary': 'event risk unavailable', 'imminent': True}
    blockers = [str(x) for x in (corp.get('blockers') or []) if str(x).strip()]
    available = bool(corp.get('available'))
    imminent = bool(blockers)
    if imminent:
        return {'flag': 'imminent', 'summary': '; '.join(blockers[:3]) or 'event window active', 'imminent': True}
    if not available:
        return {'flag': 'unknown', 'summary': 'event data unavailable', 'imminent': True}
    if corp.get('status') == 'DATA_BLOCKED':
        return {'flag': 'unknown', 'summary': 'event data blocked', 'imminent': True}
    return {'flag': 'clear', 'summary': 'no immediate event blocker detected', 'imminent': False}


def _portfolio_risk_gate(ticker: str, row: dict[str, Any], active_positions: dict[str, PositionRecord], event_risk: dict[str, Any]) -> dict[str, Any]:
    sector = None
    industry = None
    tags = _bucket_tags(ticker, row)
    active_rows = {sym: evaluate_live_candidate(sym) for sym in active_positions.keys() if sym != ticker}
    bucket_counter: Counter[str] = Counter()
    for sym, active_row in active_rows.items():
        for tag in _bucket_tags(sym, active_row):
            bucket_counter[tag] += 1
    overlap = max((bucket_counter.get(tag, 0) for tag in tags), default=0)
    stop_distance = _n(row.get('stop_distance_pct'))
    rr = _n(row.get('reward_risk_ratio'))
    liquidity_score = _n(row.get('liquidity_score'))
    label = 'normal'
    if stop_distance >= SEVERE_STOP_DISTANCE_PCT or rr < REWARD_RISK_MIN_ACTIONABLE or liquidity_score < 45 or (event_risk['flag'] == 'unknown' and event_risk['imminent']):
        label = 'watch_only'
    elif stop_distance >= REDUCED_STOP_DISTANCE_PCT or 'high_beta' in tags or 'speculative' in tags or overlap >= 2 or event_risk['flag'] != 'clear':
        label = 'reduced_size'
    return {
        'sector': sector,
        'industry': industry,
        'bucket_tags': tags,
        'correlation_proxy': sector or industry or tags[0],
        'bucket_overlap_count': overlap,
        'risk_per_trade_estimate_pct': round(stop_distance, 3),
        'portfolio_risk_label': label,
    }


def _baseline_portfolio_gate(ticker: str, row: dict[str, Any]) -> dict[str, Any]:
    tags = _bucket_tags(ticker, row)
    stop_distance = _n(row.get('stop_distance_pct'))
    liquidity_score = _n(row.get('liquidity_score'))
    label = 'normal'
    if stop_distance >= SEVERE_STOP_DISTANCE_PCT or liquidity_score < 45:
        label = 'watch_only'
    elif stop_distance >= REDUCED_STOP_DISTANCE_PCT or 'high_beta' in tags or 'speculative' in tags:
        label = 'reduced_size'
    return {
        'sector': None,
        'industry': None,
        'bucket_tags': tags,
        'correlation_proxy': tags[0],
        'bucket_overlap_count': 0,
        'risk_per_trade_estimate_pct': round(stop_distance, 3),
        'portfolio_risk_label': label,
    }


def _plain_verdict(tier: str) -> str:
    return {
        'ACTIONABLE_CANDIDATE': 'High-quality candidate worth planning, not chasing',
        'CONFIRMED_CLEAN_CANDIDATE': 'Constructive setup worth close watch',
        'HIGH_PRIORITY_WATCH': 'Promising watch candidate, needs another condition',
        'HOLDING_RISK_WARNING': 'Existing name showing real risk pressure',
    }.get(tier, 'Suppressed for now')


def _timeframe(row: dict[str, Any], position: PositionRecord | None = None) -> str:
    if position:
        return position.planned_horizon
    cat = str(row.get('final_candidate_category') or '')
    if cat == 'GOOD_ENTRY_CANDIDATE':
        return '1-5d'
    if cat == 'BREAKOUT_CONFIRMATION_PENDING':
        return '1-3d'
    return '2-10d'


def _expected_move(row: dict[str, Any]) -> str | None:
    entry = _n(row.get('suggested_entry_price'))
    target = _n(row.get('target_price'))
    if entry <= 0 or target <= 0:
        return None
    return f"{((target / entry) - 1.0) * 100.0:.1f}% toward target"


def _entry_zone_text(row: dict[str, Any]) -> str | None:
    entry = _fmt(row.get('suggested_entry_price'))
    if not entry:
        return None
    latest = _fmt((row.get('price') or {}).get('latest_close'))
    if latest:
        return f"near {entry} (last {latest})"
    return f"near {entry}"


def _risk_line(row: dict[str, Any], portfolio_gate: dict[str, Any], event_risk: dict[str, Any]) -> str:
    stop = _fmt(row.get('invalidation_price')) or 'n/a'
    stop_pct = _fmt(row.get('stop_distance_pct')) or 'n/a'
    pieces = [f"risk breaks below {stop}", f"stop distance {stop_pct}%"]
    if event_risk.get('flag') != 'clear':
        pieces.append(event_risk.get('summary') or 'event risk needs review')
    if portfolio_gate.get('portfolio_risk_label') != 'normal':
        pieces.append(f"size {portfolio_gate.get('portfolio_risk_label')}")
    return '; '.join(pieces)


def _confidence_text(row: dict[str, Any]) -> str:
    return f"{_n(row.get('final_score')):.1f}"


def _suggested_action(tier: str, row: dict[str, Any], portfolio_gate: dict[str, Any]) -> str:
    if tier == 'ACTIONABLE_CANDIDATE':
        return 'plan entry only if price stays inside the zone and risk stays defined'
    if tier == 'CONFIRMED_CLEAN_CANDIDATE':
        return 'keep on deck and wait for cleaner follow-through or a better entry'
    if tier == 'HIGH_PRIORITY_WATCH':
        return str(row.get('suggested_watch_action') or 'watch for confirmation before acting')
    if tier == 'HOLDING_RISK_WARNING':
        return 'review the position and decide whether risk should be tightened or reduced'
    return 'hold off'


def _sizing_note(portfolio_gate: dict[str, Any], holding_context: dict[str, Any] | None = None) -> str:
    if (holding_context or {}).get('exposure_context_limited'):
        return 'Sizing context limited.'
    label = portfolio_gate.get('portfolio_risk_label')
    if label == 'watch_only':
        return 'watch-only; do not treat as a normal-size idea'
    if label == 'reduced_size':
        return 'reduced-size only if you act later'
    return 'normal size only if the risk plan still holds'


def _reason_summary(row: dict[str, Any]) -> str:
    reasons = [str(x) for x in (row.get('reasons') or []) if str(x).strip()]
    return '; '.join(reasons[:4]) if reasons else 'setup needs manual review'


def _risk_summary(row: dict[str, Any], event_risk: dict[str, Any], portfolio_gate: dict[str, Any]) -> str:
    cautions = [str(x) for x in (row.get('cautions') or []) if str(x).strip()]
    pieces = cautions[:3]
    if event_risk.get('flag') != 'clear':
        pieces.append(event_risk.get('summary') or 'event risk review needed')
    if portfolio_gate.get('bucket_overlap_count'):
        pieces.append(f"overlaps with {portfolio_gate['bucket_overlap_count']} active position bucket(s)")
    return '; '.join(pieces) if pieces else 'risk looks contained for now'


def _old_live_snapshot_text(live_row: dict[str, Any] | None) -> str | None:
    if not live_row:
        return None
    return f"{live_row.get('final_state')} / {live_row.get('execution_state')}"


def _is_owned_or_watch(ticker: str, watch: set[str], hold: set[str], positions: dict[str, PositionRecord]) -> bool:
    return ticker in watch or ticker in hold or ticker in positions


def _tier_for_row(ticker: str, row: dict[str, Any], source: str, live_row: dict[str, Any] | None, watch: set[str], hold: set[str], positions: dict[str, PositionRecord], active_holdings: dict[str, dict[str, Any]]) -> tuple[str | None, str | None]:
    thresholds = _load_thresholds()
    category = str(row.get('final_candidate_category') or '')
    final_score = _n(row.get('final_score'))
    rr = _n(row.get('reward_risk_ratio'))
    stop_distance = _n(row.get('stop_distance_pct'))
    if ticker in positions and category not in WARNING_CATEGORIES:
        return None, 'active_position_candidate_promoted_to_monitor'
    if ticker in active_holdings and category not in WARNING_CATEGORIES:
        return None, 'active_holding_candidate_promoted_to_monitor'
    if category in ACTIONABLE_CATEGORIES:
        if final_score < _n(thresholds.get('strong_entry_threshold'), 70):
            return None, 'below_actionable_threshold'
        if row.get('confirmed_bad_liquidity_flag') or _n(row.get('liquidity_score')) < 45:
            return None, 'liquidity_weak'
        if not row.get('suggested_entry_price'):
            return None, 'missing_entry_zone'
        if not row.get('invalidation_price'):
            return None, 'missing_invalidation'
        if rr < REWARD_RISK_MIN_ACTIONABLE:
            return None, 'reward_risk_below_2'
        if _n(row.get('extension_penalty')) >= 15:
            return None, 'extended'
        if _n(row.get('rollover_penalty')) >= 15:
            return None, 'rollover_risk'
        if row.get('confirmed_failed_setup_flag') or _n(row.get('failed_breakout_penalty')) >= 20:
            return None, 'failed_setup'
        if row.get('hostile_regime_flag'):
            return None, 'severe_regime_block'
        if stop_distance >= SEVERE_STOP_DISTANCE_PCT:
            return None, 'stop_too_wide'
        return 'ACTIONABLE_CANDIDATE', None
    if category in WARNING_CATEGORIES and _is_owned_or_watch(ticker, watch, hold, positions):
        return 'HOLDING_RISK_WARNING', None
    live_state = str((live_row or {}).get('final_state') or '')
    execution_state = str((live_row or {}).get('execution_state') or '')
    positive_setup = category in {'GOOD_ENTRY_CANDIDATE', 'GOOD_STOCK_WATCH_PULLBACK', 'BREAKOUT_CONFIRMATION_PENDING', 'GREAT_STOCK_BAD_ENTRY'} or final_score >= 60
    positive_live = live_state == 'CONFIRMED' or execution_state == 'CLEAN'
    if positive_live and positive_setup:
        if row.get('confirmed_bad_liquidity_flag') or _n(row.get('liquidity_score')) < 45:
            return None, 'liquidity_weak'
        if not row.get('invalidation_price') and not row.get('cautions'):
            return None, 'missing_risk_note'
        if row.get('confirmed_failed_setup_flag') or _n(row.get('failed_breakout_penalty')) >= 20:
            return None, 'failed_setup'
        if _n(row.get('rollover_penalty')) >= 25:
            return None, 'severe_rollover'
        if _n(row.get('extension_penalty')) >= 25:
            return None, 'severe_extension'
        return 'CONFIRMED_CLEAN_CANDIDATE', None
    if category in WATCH_CATEGORIES:
        if category == 'SPECULATIVE_MOMENTUM_HIGH_RISK' and final_score < _n(thresholds.get('strong_entry_threshold'), 70):
            return None, 'speculative_score_too_low'
        return 'HIGH_PRIORITY_WATCH', None
    return None, 'not_alert_group'


def _rank_key(candidate: dict[str, Any]) -> tuple[int, float, float, float, float, int, int, str]:
    source_boost = 0 if candidate.get('source') == 'both' else 1
    warning_boost = 0 if candidate.get('alert_tier') == 'HOLDING_RISK_WARNING' and candidate.get('source') == 'watchlist_live' else 1
    holding_risk_dollars = _n(candidate.get('dollar_risk_to_invalidation')) if candidate.get('alert_tier') == 'HOLDING_RISK_WARNING' else 0.0
    return (
        TIER_PRIORITY.get(str(candidate.get('alert_tier')), 9),
        -holding_risk_dollars,
        -_n(candidate.get('final_score')),
        -_n(candidate.get('reward_risk_ratio')),
        _distance_to_entry(candidate),
        _risk_flag_count(candidate),
        source_boost + warning_boost,
        str(candidate.get('ticker') or ''),
    )


def _row_counts_toward_dedupe(row: dict[str, Any]) -> bool:
    return bool(row.get('alert_sent')) or bool(row.get('counts_toward_dedupe'))


def _row_matches_today(row: dict[str, Any], today: str) -> bool:
    timestamp = str(row.get('timestamp') or '')
    if timestamp[:10] == today:
        return True
    dedupe_key = str(row.get('dedupe_key') or '')
    return dedupe_key.startswith(f"{today}:")


def _existing_day_keys() -> set[str]:
    today = _today_utc()
    keys: set[str] = set()
    for row in _read_jsonl(ALERT_LOG):
        if not _row_matches_today(row, today):
            continue
        if row.get('suppression_reason') is None and _row_counts_toward_dedupe(row):
            keys.add(str(row.get('dedupe_key') or ''))
    return keys


def _day_selected_count() -> int:
    today = _today_utc()
    total = 0
    for row in _read_jsonl(ALERT_LOG):
        if not _row_matches_today(row, today):
            continue
        if row.get('suppression_reason') is None and _row_counts_toward_dedupe(row) and str(row.get('alert_tier') or '') != 'HOLDING_RISK_WARNING':
            total += 1
    return total


def _build_base_candidate(ticker: str, source: str, row: dict[str, Any], live_row: dict[str, Any] | None, portfolio_gate: dict[str, Any], event_risk: dict[str, Any], tier: str | None, suppression_reason: str | None, holding_context: dict[str, Any] | None = None, universe_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    candidate_quality_score = _n(row.get('final_score'))
    old_live_score = _n((live_row or {}).get('confidence')) if live_row else None
    holding_context = holding_context or {}
    return {
        'timestamp': now_iso(),
        'ticker': ticker,
        'source': source,
        'internal_category': row.get('final_candidate_category'),
        'advice_group': _plain_verdict(tier or 'SUPPRESSED'),
        'alert_tier': tier or 'SUPPRESSED',
        'final_score': candidate_quality_score,
        'old_live_score': old_live_score,
        'candidate_quality_score': candidate_quality_score,
        'old_live_state': _old_live_snapshot_text(live_row),
        'entry_zone': _entry_zone_text(row),
        'invalidation_price': row.get('invalidation_price'),
        'target_price': row.get('target_price'),
        'reward_risk_ratio': row.get('reward_risk_ratio'),
        'stop_distance_pct': row.get('stop_distance_pct'),
        'liquidity_score': row.get('liquidity_score'),
        'sector': portfolio_gate.get('sector'),
        'industry': portfolio_gate.get('industry'),
        'regime_state': (row.get('market_regime') or {}).get('market_regime_state'),
        'portfolio_risk_label': portfolio_gate.get('portfolio_risk_label'),
        'event_risk_flag': event_risk.get('flag'),
        'reason_summary': _reason_summary(row),
        'risk_summary': _risk_summary(row, event_risk, portfolio_gate),
        'alert_sent': False,
        'review_only': False,
        'counts_toward_dedupe': False,
        'suppression_reason': suppression_reason,
        'dedupe_key': f"{_today_utc()}:{ticker}:{tier or 'SUPPRESSED'}",
        'timeframe': _timeframe(row),
        'expected_move': _expected_move(row),
        'confidence': _confidence_text(row),
        'suggested_action': _suggested_action(tier or 'SUPPRESSED', row, portfolio_gate),
        'sizing_note': _sizing_note(portfolio_gate, holding_context),
        'bucket_tags': portfolio_gate.get('bucket_tags') or [],
        'correlation_proxy': portfolio_gate.get('correlation_proxy'),
        'source_detail': source,
        'shares': holding_context.get('shares'),
        'avg_cost': holding_context.get('avg_cost'),
        'market_value': holding_context.get('market_value'),
        'position_weight_pct': holding_context.get('position_weight_pct'),
        'dollar_risk_to_invalidation': holding_context.get('dollar_risk_to_invalidation'),
        'risk_label': holding_context.get('risk_label'),
        'exposure_context_limited': holding_context.get('exposure_context_limited'),
        # --- Evaluation entry policy fields (locked: next_regular_session_open) ---
        **_build_eval_entry(row),
        # --- Universe snapshot (survivorship bias control) ---
        **(universe_snapshot or {
            'watchlist_snapshot_id': None,
            'universe_snapshot_id': None,
            'source_universe_name': None,
            'source_universe_members_hash': None,
            'source_universe_size': None,
        }),
        # --- Suppression control fields ---
        'suppression_plain_reason': _suppression_plain_reason(suppression_reason),
        **dict(zip(
            ('suppression_control_eligible', 'suppression_control_reason'),
            _suppression_control_eligible(suppression_reason, row.get('final_candidate_category')),
        )),
    }


def _build_eval_entry(row: dict[str, Any]) -> dict[str, Any]:
    """Build evaluation entry policy fields using current wall-clock time."""
    try:
        alert_ts_utc = datetime.now(timezone.utc)
        price_val = row.get('suggested_entry_price')
        signal_price = float(price_val) if isinstance(price_val, (int, float)) and price_val > 0 else None
        return build_eval_entry_fields(
            alert_ts_utc,
            signal_price=signal_price,
            signal_price_source='suggested_entry_price' if signal_price is not None else None,
        )
    except Exception:
        return {
            'alert_timestamp_et': None,
            'alert_market_session': 'unknown',
            'evaluation_entry_policy': 'next_regular_session_open',
            'evaluation_entry_timestamp': None,
            'evaluation_entry_date': None,
            'executable_price_available': False,
            'executable_price_source': 'unavailable',
        }


def collect_alert_candidates(write_log: bool = True, fresh_review: bool = False) -> dict[str, Any]:
    watch = _watchlist_symbols()
    hold = _holding_symbols()
    active_holdings = active_holdings_map(refresh=True)
    radar = _candidate_radar_symbols()
    positions = load_active_positions()
    merged = sorted(watch | hold | radar | set(positions.keys()))
    # Compute stable universe snapshot for survivorship bias tracking
    univ_snapshot = _universe_snapshot(merged)
    source_by_symbol: dict[str, str] = {}
    for sym in merged:
        in_live = sym in watch or sym in hold
        in_radar = sym in radar
        if in_live and in_radar:
            source_by_symbol[sym] = 'both'
        elif in_live:
            source_by_symbol[sym] = 'watchlist_live'
        else:
            source_by_symbol[sym] = 'candidate_radar'

    live_rows = _latest_live_rows(set(merged))
    holdings_monitor = build_position_monitor_report({
        ticker: {
            'planned_horizon': rec.planned_horizon,
            'entry_price': rec.entry_price,
            'entry_date': rec.entry_date,
        }
        for ticker, rec in positions.items()
    })
    holding_context_map = {str(row.get('ticker') or '').upper(): row for row in holdings_monitor.get('positions', [])}

    # --- Portfolio constraint setup (runs once; errors are non-fatal) ---
    _pc_constraints = _pc_load_constraints()
    _pc_sector_map = _pc_load_sector_map()
    portfolio_exposure: dict[str, Any] = {}
    portfolio_constraint_violations: list[dict[str, Any]] = []
    try:
        portfolio_exposure = _pc_compute_exposure(
            holdings_monitor.get('positions', []),
            sector_map_override=_pc_sector_map,
        )
        portfolio_constraint_violations = _pc_check_holdings(portfolio_exposure, _pc_constraints)
    except Exception:
        pass

    existing_keys = set() if fresh_review else _existing_day_keys()
    day_selected_count = 0 if fresh_review else _day_selected_count()

    candidates: list[dict[str, Any]] = []
    prelim_selected: list[dict[str, Any]] = []
    for ticker in merged:
        row = evaluate_live_candidate(ticker)
        tier, suppression_reason = _tier_for_row(ticker, row, source_by_symbol[ticker], live_rows.get(ticker), watch, hold, positions, active_holdings)
        event_risk = {'flag': 'not_checked', 'summary': 'event risk not needed for this tier', 'imminent': False}
        portfolio_gate = _baseline_portfolio_gate(ticker, row)
        if tier:
            event_risk = _event_risk_summary(ticker)
            portfolio_gate = _portfolio_risk_gate(ticker, row, positions, event_risk)
        if tier == 'ACTIONABLE_CANDIDATE' and portfolio_gate.get('portfolio_risk_label') == 'watch_only':
            suppression_reason = 'portfolio_risk_watch_only'
            tier = None
        base = _build_base_candidate(ticker, source_by_symbol[ticker], row, live_rows.get(ticker), portfolio_gate, event_risk, tier, suppression_reason, holding_context_map.get(ticker), universe_snapshot=univ_snapshot)
        candidates.append(base)
        if tier:
            prelim_selected.append(base)

    prelim_selected.sort(key=_rank_key)
    selected: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []
    run_immediate_count = 0
    for cand in prelim_selected:
        tier = str(cand.get('alert_tier'))
        score = _n(cand.get('final_score'))
        if cand['dedupe_key'] in existing_keys:
            cand['suppression_reason'] = 'dedupe_daily'
            cand['alert_tier'] = 'SUPPRESSED'
            suppressed.append(cand)
            continue
        if tier != 'HOLDING_RISK_WARNING' and day_selected_count >= MAX_CANDIDATE_ALERTS_PER_DAY:
            cand['suppression_reason'] = 'max_3_per_day_cap'
            cand['alert_tier'] = 'SUPPRESSED'
            suppressed.append(cand)
            continue
        if tier != 'HOLDING_RISK_WARNING':
            if run_immediate_count >= MAX_IMMEDIATE_CANDIDATE_ALERTS_PER_RUN and not (tier == 'ACTIONABLE_CANDIDATE' and score >= EXTREME_ACTIONABLE_SCORE):
                cand['suppression_reason'] = 'max_1_immediate_per_run'
                cand['alert_tier'] = 'SUPPRESSED'
                suppressed.append(cand)
                continue
            run_immediate_count += 1
            day_selected_count += 1
        cand['counts_toward_dedupe'] = not fresh_review
        cand['review_only'] = fresh_review
        selected.append(cand)
        existing_keys.add(cand['dedupe_key'])

    selected_keys = {c['ticker'] for c in selected}
    for cand in candidates:
        if cand['ticker'] in selected_keys and cand['suppression_reason'] is None:
            continue
        if cand in suppressed:
            continue
        if cand['suppression_reason'] is None and cand['alert_tier'] != 'SUPPRESSED':
            cand['suppression_reason'] = 'ranked_below_cutoff'
            cand['alert_tier'] = 'SUPPRESSED'
        suppressed.append(cand)

    # Apply portfolio constraint downgrade to selected candidates.
    # block_add: ACTIONABLE WATCH → WATCH / WAIT + [PORTFOLIO LIMIT] in suggested_action.
    # warn: advice group unchanged; [PORTFOLIO CAUTION] appended to suggested_action.
    # Errors are non-fatal — the unmodified candidate row is kept.
    if portfolio_exposure:
        for i, cand in enumerate(selected):
            try:
                ticker = str(cand.get('ticker') or '').upper()
                # Sector for new candidates: sector_map.json first, then holdings exposure
                cand_sector = (
                    _pc_sector_map.get(ticker)
                    or (portfolio_exposure.get('positions', {}).get(ticker, {}).get('sector'))
                )
                check = _pc_check_candidate(ticker, cand_sector, portfolio_exposure, _pc_constraints)
                if check['verdict'] != 'ok':
                    selected[i] = _pc_apply_downgrade(cand, check)
            except Exception:
                pass

    if write_log:
        for row in selected + suppressed:
            if fresh_review:
                row['review_only'] = True
                row['counts_toward_dedupe'] = False
            _append_jsonl(ALERT_LOG, row)

    # Persist evaluation-grade daily candles for all scanned symbols + benchmarks.
    # Runs regardless of write_log/fresh_review — candle history is objective market
    # data and accumulates continuously.  Errors are captured and returned; they do
    # not abort the scan.
    candle_persistence: dict[str, Any] = {'skipped': False}
    if fresh_review:
        candle_persistence = {'skipped': True, 'reason': 'fresh_review'}
    else:
        try:
            candle_persistence = persist_evaluation_candles(
                list(merged),
                source_run_id=univ_snapshot.get('universe_snapshot_id'),
            )
        except Exception as exc:
            candle_persistence = {'error': str(exc), 'symbols_persisted': 0}

    return {
        'generated_at': now_iso(),
        'fresh_review': fresh_review,
        'real_notifications_enabled': False,
        'selected': selected,
        'suppressed': suppressed,
        'all_candidates': candidates,
        'active_positions': holdings_monitor.get('positions', []),
        'portfolio_exposure': portfolio_exposure,
        'portfolio_constraint_violations': portfolio_constraint_violations,
        'candle_persistence': candle_persistence,
    }


def _brief_line(row: dict[str, Any]) -> list[str]:
    lines = [f"- {row['ticker']} — {row['advice_group']}"]
    lines.append(f"  timeframe: {row.get('timeframe') or 'n/a'}")
    if row.get('expected_move'):
        lines.append(f"  expected move: {row['expected_move']}")
    lines.append(f"  entry zone: {row.get('entry_zone') or 'n/a'}")
    lines.append(f"  risk line: {row.get('risk_summary') or 'n/a'}")
    rr = _fmt(row.get('reward_risk_ratio'))
    if rr:
        lines.append(f"  reward/risk: {rr}:1")
    lines.append(f"  confidence: {row.get('confidence')}")
    lines.append(f"  suggested action: {row.get('suggested_action')}")
    lines.append(f"  sizing note: {row.get('sizing_note')}")
    return lines


def format_alert_candidates_brief(report: dict[str, Any]) -> str:
    lines = ['MSA alert candidates (dry-run)', '']
    cap_reasons = {'max_1_immediate_per_run', 'max_3_per_day_cap'}
    selected = list(report.get('selected') or [])
    suppressed = list(report.get('suppressed') or [])
    cap_suppressed = [row for row in suppressed if str(row.get('suppression_reason') or '') in cap_reasons]
    other_suppressed = [row for row in suppressed if row not in cap_suppressed]

    lines.append('Would alert now:')
    if not selected:
        lines.append('- none')
    else:
        for row in selected:
            lines.extend(_brief_line(row))

    lines.extend(['', 'Suppressed by daily/run cap:'])
    if not cap_suppressed:
        lines.append('- none')
    else:
        for row in cap_suppressed[:12]:
            lines.append(f"- {row['ticker']} — {row.get('suppression_plain_reason') or 'Suppressed by run cap.'}")

    lines.extend(['', 'Other suppressed:'])
    if not other_suppressed:
        lines.append('- none')
    else:
        for row in other_suppressed[:12]:
            lines.append(f"- {row['ticker']} — {row.get('suppression_plain_reason') or 'Suppressed pending review.'}")
    lines.extend(['', 'Notifications: disabled pending review'])
    return '\n'.join(lines)


def format_alert_candidates_debug(report: dict[str, Any]) -> str:
    return pretty_json(report)


def position_monitor_row(position: PositionRecord) -> dict[str, Any]:
    row = evaluate_live_candidate(position.ticker)
    event_risk = _event_risk_summary(position.ticker)
    entry = position.entry_price
    current = _n((row.get('price') or {}).get('latest_close'))
    ret_pct = ((current / entry) - 1.0) * 100.0 if entry > 0 and current > 0 else 0.0
    days_min, days_max = _parse_horizon_days(position.planned_horizon)
    held = _days_held(position.entry_date)
    invalidation = _n(row.get('invalidation_price'))
    verdict = 'continue holding as planned'
    if event_risk.get('flag') != 'clear':
        verdict = 'manual review due to event risk'
    if invalidation and current and current <= invalidation:
        verdict = 'sell advised because risk broke'
    elif str(row.get('final_candidate_category') or '') in {'FAILED_BREAKOUT_AVOID', 'LOW_QUALITY_AVOID_CONFIRMED'}:
        verdict = 'sell advised because risk broke'
    elif held > days_max and ret_pct <= 1.0:
        verdict = 'plan expired, no follow-through'
    elif str(row.get('final_candidate_category') or '') == 'ROLLOVER_RISK':
        verdict = 'early exit warning'
    elif ret_pct >= 6.0 and _n(row.get('extension_penalty')) >= 15:
        verdict = 'consider trimming'
    elif ret_pct >= max(_n(row.get('stop_distance_pct')), 3.0):
        verdict = 'move risk to breakeven'
    elif held >= days_max and ret_pct > 2.0 and row.get('price', {}).get('trend_state') == 'BULLISH':
        verdict = 'hold another 3–5 trading days'
    risk_line = _risk_line(row, {'portfolio_risk_label': 'normal', 'bucket_overlap_count': 0}, event_risk)
    return {
        'ticker': position.ticker,
        'entry_price': position.entry_price,
        'entry_date': position.entry_date,
        'planned_horizon': position.planned_horizon,
        'days_held': held,
        'current_price': round(current, 4) if current else None,
        'return_pct': round(ret_pct, 3),
        'verdict': verdict,
        'timeframe': position.planned_horizon,
        'expected_move': _expected_move(row),
        'entry_zone': _entry_zone_text(row),
        'risk_line': risk_line,
        'reward_risk_ratio': row.get('reward_risk_ratio'),
        'confidence': _confidence_text(row),
        'suggested_action': verdict,
        'sizing_note': 'position already open; manage risk, not size up blindly',
        'internal_category': row.get('final_candidate_category'),
    }


def build_position_monitor() -> dict[str, Any]:
    return build_position_monitor_report({
        ticker: {
            'planned_horizon': rec.planned_horizon,
            'entry_price': rec.entry_price,
            'entry_date': rec.entry_date,
        }
        for ticker, rec in load_active_positions().items()
    })


def format_position_monitor_brief(report: dict[str, Any]) -> str:
    return format_holdings_position_monitor_brief(report)
