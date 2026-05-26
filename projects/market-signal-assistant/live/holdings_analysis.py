from __future__ import annotations

from datetime import date, datetime
import json
from math import floor
from pathlib import Path
from typing import Any

from common import now_iso
from live.candidate_quality import evaluate_live_candidate
from live.corporate_actions_context import compute_corporate_actions_context
from live.data_readiness import assess_data_readiness
from live.exit_discipline import (
    classify_position_state,
    build_exit_event,
    log_exit_event,
    SEVERITY_ORDER,
)
from live.holdings_state import active_holdings_map, load_holdings_snapshot
from live.readiness_context import build_readiness_context
from live.stock_decision import evaluate_stock_decision

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TAX_LOT_CONTEXT_PATH = PROJECT_ROOT / 'config' / 'tax_lot_context.json'

SMALL_WEIGHT_PCT = 3.0
NORMAL_WEIGHT_PCT = 10.0
ELEVATED_WEIGHT_PCT = 20.0
HARD_POSITION_WEIGHT_PCT = 20.0
PORTFOLIO_RISK_BUDGET_PCT = 2.0
EXTENSION_ABOVE_MA20_PCT = 12.0
EXTENSION_ABOVE_MA50_PCT = 20.0
GAP_EXTENSION_DAILY_PCT = 8.0
GAP_EXTENSION_VOLUME_Z = 2.0
DEFAULT_TRIM_FRACTION = 0.25
SMALL_DOLLAR_RISK = 500.0
NORMAL_DOLLAR_RISK = 2000.0
ELEVATED_DOLLAR_RISK = 5000.0
# Matches portfolio_constraints.json — positions above this trigger CAUTION escalation
CONCENTRATION_WARNING_WEIGHT_PCT = 25.0
TAX_BRACKET_BUDGET = {
    'filing_status': 'married_filing_jointly',
    'prior_year_wages': 128777.0,
    'prior_year_taxable_income': 64198.0,
    'estimated_pay_raise_pct': 0.10,
    'current_tax_year': 2026,
    'current_bracket_top': 96950.0,
    'safety_buffer': 5000.0,
    'realized_short_term_gains_ytd': 0.0,
    'realized_short_term_losses_ytd': 0.0,
}

SECTOR_MAP = {
    'NVDA': ('Technology', 'Semiconductors', ['ai', 'semiconductor', 'tech']),
    'AMD': ('Technology', 'Semiconductors', ['ai', 'semiconductor', 'tech']),
    'AVGO': ('Technology', 'Semiconductors', ['ai', 'semiconductor', 'tech']),
    'TSM': ('Technology', 'Semiconductors', ['semiconductor', 'tech']),
    'MU': ('Technology', 'Semiconductors', ['ai', 'semiconductor', 'tech']),
    'ARM': ('Technology', 'Semiconductors', ['ai', 'semiconductor', 'tech']),
    'SMCI': ('Technology', 'Computer Hardware', ['ai', 'tech']),
    'ANET': ('Technology', 'Networking', ['ai', 'tech']),
    'MRVL': ('Technology', 'Semiconductors', ['semiconductor', 'tech']),
    'PLTR': ('Technology', 'Software', ['ai', 'tech']),
    'NET': ('Technology', 'Software', ['tech']),
    'CRWD': ('Technology', 'Software', ['tech']),
    'DDOG': ('Technology', 'Software', ['tech']),
    'APP': ('Technology', 'Software', ['tech']),
    'AAPL': ('Technology', 'Consumer Tech', ['tech']),
    'MSFT': ('Technology', 'Software', ['ai', 'tech']),
    'META': ('Technology', 'Internet', ['ai', 'tech']),
    'GOOGL': ('Technology', 'Internet', ['ai', 'tech']),
    'AMZN': ('Consumer', 'Internet Retail', ['tech']),
    'NFLX': ('Communication Services', 'Streaming', ['tech']),
    'TSLA': ('Consumer', 'Automobiles', ['high_beta']),
    'RKLB': ('Industrials', 'Aerospace', ['speculative']),
    'PL': ('Technology', 'Space Data', ['speculative', 'tech']),
    'BILL': ('Financials', 'Fintech', ['tech']),
    'C': ('Financials', 'Banks', []),
    'KO': ('Consumer Staples', 'Beverages', []),
    'PG': ('Consumer Staples', 'Household Products', []),
}


def _n(value: Any, default: float | None = None) -> float | None:
    try:
        return float(value)
    except Exception:
        return default


def _fmt_money(value: Any) -> str | None:
    try:
        return f"${float(value):,.2f}"
    except Exception:
        return None


def _fmt_pct(value: Any) -> str | None:
    try:
        return f"{float(value):+.2f}%"
    except Exception:
        return None


def _fmt_signed_money(value: Any) -> str | None:
    try:
        value = float(value)
    except Exception:
        return None
    return f"{'+' if value >= 0 else '-'}${abs(value):,.2f}"


def _event_risk_for_ticker(ticker: str) -> dict[str, Any]:
    """Return event risk summary for a ticker (mirrors alert_candidates logic)."""
    try:
        corp = compute_corporate_actions_context(ticker)
    except Exception:
        return {"flag": "unknown", "summary": "event risk unavailable", "imminent": True}
    blockers = [str(x) for x in (corp.get("blockers") or []) if str(x).strip()]
    available = bool(corp.get("available"))
    if blockers:
        return {"flag": "imminent", "summary": "; ".join(blockers[:3]), "imminent": True}
    if not available or corp.get("status") == "DATA_BLOCKED":
        return {"flag": "unknown", "summary": "event data unavailable", "imminent": True}
    return {"flag": "clear", "summary": "no immediate event blocker detected", "imminent": False}


def _bucket_tags(ticker: str, row: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    price = row.get('price') or {}
    latest = _n(price.get('latest_close'), 0.0) or 0.0
    adv = _n(price.get('avg_dollar_volume_20'), 0.0) or 0.0
    atr14 = _n(price.get('atr14'), 0.0) or 0.0
    atr_pct = (atr14 / latest * 100.0) if latest > 0 and atr14 > 0 else 0.0
    mega_cap_names = {'AAPL', 'MSFT', 'META', 'AMZN', 'GOOGL', 'NVDA', 'AVGO', 'TSLA', 'NFLX'}
    if ticker in mega_cap_names or adv >= 500_000_000:
        tags.append('mega_cap')
    if atr_pct >= 5.0:
        tags.append('high_beta')
    if row.get('speculative_momentum_flag') or row.get('final_candidate_category') in {'SPECULATIVE_MOMENTUM_HIGH_RISK', 'SPECULATIVE_STARTER'} or latest < 10:
        tags.append('speculative')
    if not tags:
        tags.append('general_equity')
    return tags


def _sector_industry(ticker: str, row: dict[str, Any], bucket_tags: list[str]) -> tuple[str | None, str | None, list[str]]:
    if ticker in SECTOR_MAP:
        sector, industry, themes = SECTOR_MAP[ticker]
        merged = list(dict.fromkeys(themes + bucket_tags))
        return sector, industry, merged
    if 'speculative' in bucket_tags:
        return 'Unknown', 'Speculative', bucket_tags
    if 'mega_cap' in bucket_tags:
        return 'Unknown', 'Mega Cap', bucket_tags
    return None, None, bucket_tags


def _trim_examples(shares: Any) -> dict[str, int] | None:
    try:
        shares_i = max(1, int(round(float(shares))))
    except Exception:
        return None
    return {
        'trim_25_pct': max(1, int(round(shares_i * 0.25))),
        'trim_50_pct': max(1, int(round(shares_i * 0.50))),
        'sell_all': shares_i,
    }


def _exposure_label(weight_pct: float | None, dollar_risk: float | None, exposure_context_limited: bool) -> str:
    if exposure_context_limited:
        return 'CONTEXT_LIMITED'
    if weight_pct is None:
        return 'CONTEXT_LIMITED'
    if weight_pct < SMALL_WEIGHT_PCT:
        return 'SMALL_POSITION'
    if weight_pct < NORMAL_WEIGHT_PCT:
        return 'NORMAL_POSITION'
    if weight_pct < ELEVATED_WEIGHT_PCT:
        return 'ELEVATED_POSITION'
    return 'OVERSIZED_POSITION'


def _account_bucket(account: Any) -> str:
    raw = str(account or '').strip().lower()
    if not raw:
        return 'unknown'
    if any(token in raw for token in ('roth', 'ira', '401k', '403b', 'hsa', 'tax-advantaged', 'tax advantaged')):
        return 'tax_advantaged'
    if any(token in raw for token in ('taxable', 'brokerage', 'individual', 'joint')):
        return 'taxable'
    return 'unknown'


def _purchase_date(value: Any) -> date | None:
    text = str(value or '').strip()
    if not text:
        return None
    for parser in (date.fromisoformat, lambda s: datetime.fromisoformat(s.replace('Z', '+00:00')).date()):
        try:
            return parser(text)
        except Exception:
            continue
    return None


def _holding_period_bucket(holding: dict[str, Any], current_price: float | None) -> str:
    account_bucket = _account_bucket((holding or {}).get('account'))
    if account_bucket != 'taxable':
        return account_bucket
    avg_cost = _n((holding or {}).get('avg_cost'))
    if current_price is None or avg_cost is None:
        return 'taxable_unknown_term'
    if current_price < avg_cost:
        return 'taxable_loss'
    purchase_dt = _purchase_date((holding or {}).get('purchase_date'))
    if purchase_dt is None:
        return 'taxable_unknown_term'
    held_days = (datetime.now().date() - purchase_dt).days
    return 'taxable_long_term_gain' if held_days >= 365 else 'taxable_short_term_gain'


def _read_json(path: Path, fallback: dict[str, Any]) -> dict[str, Any]:
    try:
        return json.loads(path.read_text()) if path.exists() else fallback
    except Exception:
        return fallback


def _tax_lot_context() -> dict[str, Any]:
    raw = _read_json(TAX_LOT_CONTEXT_PATH, {})
    holdings = raw.get('holdings') if isinstance(raw, dict) else None
    return {
        'tax_lot_context': raw.get('tax_lot_context') if isinstance(raw, dict) else None,
        'holdings': holdings if isinstance(holdings, dict) else {},
    }


def _tax_budget_summary() -> dict[str, float | str]:
    context = _tax_lot_context().get('tax_lot_context') or {}
    budget = {
        **TAX_BRACKET_BUDGET,
        **{k: v for k, v in context.items() if k in TAX_BRACKET_BUDGET},
    }
    projected_taxable_income_before_trades = _n(context.get('estimated_2026_taxable_income_before_trades'))
    if projected_taxable_income_before_trades is None:
        projected_taxable_income_before_trades = budget['prior_year_taxable_income'] + (budget['prior_year_wages'] * budget['estimated_pay_raise_pct'])
    short_term_gain_budget_raw = _n(context.get('short_term_gain_budget_raw'))
    if short_term_gain_budget_raw is None:
        short_term_gain_budget_raw = budget['current_bracket_top'] - projected_taxable_income_before_trades
    short_term_gain_budget_safe = _n(context.get('short_term_gain_budget_safe'))
    if short_term_gain_budget_safe is None:
        safety_buffer = _n(context.get('short_term_gain_safety_buffer'), budget['safety_buffer']) or 0.0
        short_term_gain_budget_safe = max(0.0, short_term_gain_budget_raw - safety_buffer - budget['realized_short_term_gains_ytd'] + budget['realized_short_term_losses_ytd'])
    return {
        **budget,
        'projected_taxable_income_before_trades': projected_taxable_income_before_trades,
        'short_term_gain_budget_raw': short_term_gain_budget_raw,
        'short_term_gain_budget_safe': short_term_gain_budget_safe,
    }


def _estimated_trim_gain(row: dict[str, Any]) -> float | None:
    shares = _n(row.get('shares'))
    avg_cost = _n(row.get('avg_cost'))
    current_price = _n(row.get('current_price'))
    if shares is None or avg_cost is None or current_price is None or current_price <= avg_cost:
        return None
    trim_shares = max(1.0, round(shares * DEFAULT_TRIM_FRACTION))
    return trim_shares * (current_price - avg_cost)


def _lot_action_summary(ticker: str) -> dict[str, Any] | None:
    holdings = _tax_lot_context().get('holdings') or {}
    row = holdings.get(ticker.upper()) if isinstance(holdings, dict) else None
    if not isinstance(row, dict):
        return None
    lots = [lot for lot in (row.get('lots') or []) if isinstance(lot, dict)]
    action_qty: dict[str, float] = {}
    non_ignored_qty = 0.0
    for lot in lots:
        action = str(lot.get('tax_action') or '').strip()
        qty = _n(lot.get('qty'), 0.0) or 0.0
        if not action or action == 'ignore_tiny_lot' or qty <= 0:
            continue
        non_ignored_qty += qty
        action_qty[action] = action_qty.get(action, 0.0) + qty
    dominant_action = max(action_qty.items(), key=lambda kv: kv[1])[0] if action_qty else None
    return {
        'ticker': ticker.upper(),
        'total_qty': _n(row.get('total_qty')),
        'avg_cost': _n(row.get('avg_cost')),
        'current_price': _n(row.get('current_price')),
        'market_value': _n(row.get('market_value')),
        'lots': lots,
        'dominant_tax_action': dominant_action,
        'action_qty': action_qty,
        'non_ignored_qty': non_ignored_qty,
    }


def _earliest_tax_lot_open_date(ticker: str) -> str | None:
    summary = _lot_action_summary(ticker)
    if not summary:
        return None
    dates: list[date] = []
    for lot in summary.get('lots') or []:
        if not isinstance(lot, dict):
            continue
        parsed = _purchase_date(lot.get('open_date'))
        if parsed is not None:
            dates.append(parsed)
    if not dates:
        return None
    return min(dates).isoformat()


def _lot_label_and_action(ticker: str, excessive_risk: bool) -> tuple[str, str] | None:
    summary = _lot_action_summary(ticker)
    if not summary:
        return None
    dominant = summary.get('dominant_tax_action')
    if excessive_risk and dominant in {'tax_wait_unless_risk_worsens', 'tax_safe_trim_if_needed'}:
        return 'ST risk trim', 'sell despite tax cost'
    if dominant == 'loss_review_if_thesis_weakens':
        return 'Loss review', 'possible tax-loss harvest if thesis weakens'
    if dominant == 'tax_safe_trim_if_needed':
        return 'ST trim OK', 'inside tax budget'
    if dominant == 'tax_wait_unless_risk_worsens':
        return 'ST defer', 'wait for long-term'
    if dominant == 'tax_clear_trim_if_needed':
        return 'LT trim OK', 'already long-term'
    return None


def _pct_above(current: float | None, baseline: float | None) -> float | None:
    if current in (None, 0) or baseline in (None, 0):
        return None
    return ((current - baseline) / baseline) * 100.0


def _days_to_ltcg_note(row: dict[str, Any]) -> str | None:
    """Return a timing note if the earliest lot's LTCG date is within 180 days."""
    lot_summary = row.get('tax_lot_summary')
    if not isinstance(lot_summary, dict):
        return None
    today = datetime.now().date()
    soonest: date | None = None
    for lot in (lot_summary.get('lots') or []):
        if not isinstance(lot, dict):
            continue
        if str(lot.get('tax_action') or '') == 'ignore_tiny_lot':
            continue
        ltd_str = lot.get('long_term_date')
        if not ltd_str:
            continue
        try:
            ltd = date.fromisoformat(str(ltd_str))
        except Exception:
            continue
        if soonest is None or ltd < soonest:
            soonest = ltd
    if soonest is None:
        return None
    days_remaining = (soonest - today).days
    if days_remaining <= 0 or days_remaining > 180:
        return None
    return f"{days_remaining} day{'s' if days_remaining != 1 else ''} to long-term status ({soonest.isoformat()})"


def _excessive_risk_flags(row: dict[str, Any], current_price: float | None, invalidation: float | None) -> list[str]:
    candidate = row.get('raw_candidate') or row
    price = row.get('price') or candidate.get('price') or {}
    category = str(candidate.get('final_candidate_category') or '')
    extension_penalty = _n(candidate.get('extension_penalty'), 0.0) or 0.0
    rollover_penalty = _n(candidate.get('rollover_penalty'), 0.0) or 0.0
    weight_pct = _n(row.get('position_weight_pct'))
    risk_budget_pct = _n(row.get('portfolio_risk_pct'))
    ma20 = _n(price.get('ma20'))
    ma50 = _n(price.get('ma50'))
    daily_change_pct = _n(price.get('daily_change_pct'))
    volume_zscore = _n(price.get('volume_zscore'))
    flags: list[str] = []
    if current_price is not None and invalidation is not None and current_price <= invalidation:
        flags.append('invalidation_breached')
    if category in {'FAILED_BREAKOUT_AVOID', 'LOW_QUALITY_AVOID_CONFIRMED'}:
        flags.append('thesis_broken')
    if weight_pct is not None and weight_pct >= HARD_POSITION_WEIGHT_PCT:
        flags.append('hard_position_cap_exceeded')
    if risk_budget_pct is not None and risk_budget_pct >= PORTFOLIO_RISK_BUDGET_PCT:
        flags.append('portfolio_risk_budget_exceeded')
    pct_above_ma20 = _pct_above(current_price, ma20)
    if pct_above_ma20 is not None and pct_above_ma20 >= EXTENSION_ABOVE_MA20_PCT:
        flags.append('extended_above_20dma')
    pct_above_ma50 = _pct_above(current_price, ma50)
    if pct_above_ma50 is not None and pct_above_ma50 >= EXTENSION_ABOVE_MA50_PCT:
        flags.append('extended_above_50dma')
    if daily_change_pct is not None and daily_change_pct >= GAP_EXTENSION_DAILY_PCT and volume_zscore is not None and volume_zscore >= GAP_EXTENSION_VOLUME_Z and extension_penalty >= 15:
        flags.append('gap_up_extension')
    if rollover_penalty >= 20 or category == 'ROLLOVER_RISK':
        flags.append('rollover_risk')
    return flags


def _status_priority(label: str | None) -> int:
    order = {
        'NEEDS_CLARIFICATION': -2,
        'HUMAN_REVIEW': -1,
        'INSUFFICIENT_DATA': -1,
        'sell advised': 0,
        'Risk trim': 1,
        'caution': 2,
        'trim': 3,
        'No add': 4,
        'Loss review': 6,
        'hold': 7,
    }
    return order.get(str(label or ''), 8)


def _display_final_action(label: str | None) -> str:
    mapping = {
        'No add': 'Hold; add blocked by portfolio limits',
        'hold / underweight watch': 'Hold; underweight watch',
        'Risk trim': 'Trim for risk control',
        'sell advised': 'Sell advised',
        'hold / oversized watch': 'Hold; oversized watch',
    }
    return mapping.get(str(label or ''), str(label or ''))


def _plain_label(value: Any) -> str:
    text = str(value or '').strip()
    if not text:
        return 'n/a'
    return text.replace('_', ' ').lower()


def _display_status_label(value: Any) -> str:
    text = str(value or '').strip()
    mapping = {
        'INSUFFICIENT_DATA': 'Insufficient data',
        'NEEDS_CLARIFICATION': 'Needs clarification',
        'HUMAN_REVIEW': 'Human review',
        'STALE_PRICE': 'Stale price',
        'HOLD': 'Hold',
        'ADD': 'Add OK',
        'SELL': 'Sell advised',
        'TRIM': 'Trim',
        'OVERSIZED_POSITION': 'Oversized position',
        'ELEVATED_POSITION': 'Elevated position',
        'NORMAL_POSITION': 'Normal position',
        'SMALL_POSITION': 'Small position',
    }
    if text in mapping:
        return mapping[text]
    if not text:
        return 'n/a'
    shown = _display_final_action(text)
    return shown if shown != text else text.replace('_', ' ').title()


def _readiness_blocked_row(ticker: str, row: dict[str, Any], holding: dict[str, Any] | None, readiness: Any) -> dict[str, Any]:
    price = row.get('price') or {}
    shares = _n((holding or {}).get('shares'))
    avg_cost = _n((holding or {}).get('avg_cost'))
    current_price = _n(price.get('latest_close'))
    market_value = shares * current_price if shares is not None and current_price is not None else None
    return {
        'ticker': ticker.upper(),
        'shares': shares,
        'avg_cost': avg_cost,
        'purchase_date': (holding or {}).get('purchase_date'),
        'account': (holding or {}).get('account'),
        'notes': (holding or {}).get('notes'),
        'current_price': current_price,
        'market_value': market_value,
        'price': price,
        'raw_candidate': row,
        'data_readiness': {
            'status': readiness.status.value,
            'allow_scoring': readiness.allow_scoring,
            'confidence_cap': readiness.confidence_cap.value if readiness.confidence_cap else None,
            'reason_codes': readiness.reason_codes,
            'blocking_fields': readiness.blocking_fields,
            'data_as_of': readiness.data_as_of.isoformat() if readiness.data_as_of else None,
            'valid_until': readiness.valid_until.isoformat() if readiness.valid_until else None,
        },
        'missing_data_fields': list(readiness.blocking_fields),
        'stock_action': None,
        'stock_confidence': readiness.confidence_cap.value if readiness.confidence_cap else None,
        'stock_timeframe': None,
        'stock_thesis_state': None,
        'stock_risk_reward': None,
        'stock_invalidation_state': None,
        'stock_reason': None,
        'stock_reason_codes': [],
        'stock_rule_band': None,
        'portfolio_action': None,
        'portfolio_reason': 'blocked by data readiness gate',
        'portfolio_reason_codes': ['READINESS_BLOCKED'],
        'tax_action': None,
        'tax_reason': 'blocked by data readiness gate',
        'tax_reason_codes': ['READINESS_BLOCKED'],
        'final_action': readiness.status.value,
        'final_reason': '; '.join(readiness.reason_codes) if readiness.reason_codes else 'data readiness gate blocked scoring',
        'final_reason_codes': list(readiness.reason_codes),
        'status_label': readiness.status.value,
        'suggested_action': '; '.join(readiness.reason_codes) if readiness.reason_codes else 'data readiness gate blocked scoring',
        'portfolio_risk_pct': None,
        'excessive_risk_flags': [],
        'position_weight_pct': None,
        'risk_label': 'DATA_READYNESS_BLOCKED',
        'exposure_context_limited': True,
        'estimated_short_term_gain_from_trim': _estimated_trim_gain({
            'shares': shares,
            'avg_cost': avg_cost,
            'current_price': current_price,
        }),
    }


def _action_layers(row: dict[str, Any], holding: dict[str, Any], label: str, current_price: float | None, invalidation: float | None, target: float | None, exposure_context_limited: bool = False) -> dict[str, str]:
    candidate = row.get('raw_candidate') or row
    action_row = {**row, 'shares': row.get('shares', (holding or {}).get('shares')), 'avg_cost': row.get('avg_cost', (holding or {}).get('avg_cost')), 'current_price': row.get('current_price', current_price)}
    ticker = str(action_row.get('ticker') or candidate.get('ticker') or '').upper()
    category = str(candidate.get('final_candidate_category') or '')
    extension_penalty = _n(candidate.get('extension_penalty'), 0.0) or 0.0
    rollover_penalty = _n(candidate.get('rollover_penalty'), 0.0) or 0.0
    holding_period_bucket = _holding_period_bucket(holding or {}, current_price)
    tax_defer_trim = holding_period_bucket == 'taxable_short_term_gain'
    excessive_risk_flags = _excessive_risk_flags(row, current_price, invalidation)
    excessive_risk = bool(excessive_risk_flags)
    tax_budget = _tax_budget_summary()
    safe_budget = _n(tax_budget.get('short_term_gain_budget_safe'), 0.0) or 0.0
    estimated_trim_gain = _estimated_trim_gain(action_row)
    st_trim_within_budget = estimated_trim_gain is not None and estimated_trim_gain <= safe_budget
    lot_override = _lot_label_and_action(ticker, excessive_risk) if ticker else None
    stock_verdict = evaluate_stock_decision(candidate, held_symbol=bool(holding), underweight=label in {'SMALL_POSITION', 'NORMAL_POSITION'})
    hard_max = 'hard_position_cap_exceeded' in excessive_risk_flags
    risk_budget_breached = 'portfolio_risk_budget_exceeded' in excessive_risk_flags

    portfolio_action, portfolio_reason, portfolio_reason_codes = _portfolio_layer(
        stock_action=stock_verdict['action'],
        label=label,
        excessive_risk=excessive_risk,
        hard_max=hard_max,
        risk_budget_breached=risk_budget_breached,
        extension_penalty=extension_penalty,
        rollover_penalty=rollover_penalty,
        category=category,
        exposure_context_limited=exposure_context_limited,
    )

    tax_action, tax_reason, tax_reason_codes = _tax_layer(
        lot_override=lot_override,
        holding_period_bucket=holding_period_bucket,
        tax_defer_trim=tax_defer_trim,
        st_trim_within_budget=st_trim_within_budget,
    )

    final_action, final_reason, final_reason_codes = _final_execution_layer(
        stock_action=stock_verdict['action'],
        portfolio_action=portfolio_action,
        tax_action=tax_action,
        current_price=current_price,
        invalidation=invalidation,
        hard_max=hard_max,
        risk_budget_breached=risk_budget_breached,
        excessive_risk=excessive_risk,
        exposure_context_limited=exposure_context_limited,
    )

    return {
        'stock_action': stock_verdict['action'],
        'stock_confidence': stock_verdict['confidence'],
        'stock_timeframe': stock_verdict['timeframe'],
        'stock_thesis_state': stock_verdict['thesis_state'],
        'stock_risk_reward': stock_verdict['risk_reward'],
        'stock_invalidation_state': stock_verdict['invalidation_state'],
        'stock_reason': stock_verdict['reason'],
        'stock_reason_codes': stock_verdict.get('reason_codes') or [],
        'stock_rule_band': stock_verdict.get('rule_band'),
        'portfolio_action': portfolio_action,
        'portfolio_reason': portfolio_reason,
        'portfolio_reason_codes': portfolio_reason_codes,
        'tax_action': tax_action,
        'tax_reason': tax_reason,
        'tax_reason_codes': tax_reason_codes,
        'final_action': final_action,
        'final_reason': final_reason,
        'final_reason_codes': final_reason_codes,
    }


def _portfolio_layer(*, stock_action: str, label: str, excessive_risk: bool, hard_max: bool, risk_budget_breached: bool, extension_penalty: float, rollover_penalty: float, category: str, exposure_context_limited: bool) -> tuple[str, str, list[str]]:
    if stock_action in {'SELL', 'AVOID'}:
        return 'Exit', 'stock verdict dominates; portfolio only manages sizing around exit', ['PORTFOLIO_EXIT_SUPPORTS_STOCK']
    if stock_action == 'TRIM' or hard_max or risk_budget_breached or excessive_risk or label == 'OVERSIZED_POSITION' or extension_penalty >= 15 or category == 'MOMENTUM_EXTENDED_DO_NOT_CHASE' or rollover_penalty >= 15 or category == 'ROLLOVER_RISK':
        codes = ['PORTFOLIO_REDUCE']
        if hard_max:
            codes.append('HARD_POSITION_CAP_EXCEEDED')
        if risk_budget_breached:
            codes.append('PORTFOLIO_RISK_BUDGET_EXCEEDED')
        if label == 'OVERSIZED_POSITION':
            codes.append('POSITION_OVERSIZED')
        return 'Reduce', 'risk or concentration reduction needed', codes
    if stock_action in {'BUY', 'ADD'} and label not in {'OVERSIZED_POSITION', 'ELEVATED_POSITION'}:
        return 'Add OK', 'stock setup supports adding and exposure is acceptable', ['PORTFOLIO_ADD_OK']
    if stock_action == 'HOLD' and label == 'SMALL_POSITION':
        return 'Underweight watch', 'holding is small relative to tracked exposure', ['POSITION_UNDERWEIGHT']
    if stock_action == 'HOLD' and label in {'ELEVATED_POSITION', 'OVERSIZED_POSITION'}:
        return 'Oversized watch', 'holding size is elevated even though stock verdict is hold', ['POSITION_ELEVATED']
    if exposure_context_limited:
        return 'Hold', 'sizing context limited', ['EXPOSURE_CONTEXT_LIMITED']
    return 'Hold', 'no forced portfolio change', ['PORTFOLIO_HOLD']


def _tax_layer(*, lot_override: tuple[str, str] | None, holding_period_bucket: str, tax_defer_trim: bool, st_trim_within_budget: bool) -> tuple[str, str, list[str]]:
    if (lot_override and lot_override[0] == 'Loss review') or holding_period_bucket == 'taxable_loss':
        return 'Loss review', 'possible tax-loss harvest if thesis weakens', ['TAX_LOSS_REVIEW']
    if (lot_override and lot_override[0] == 'LT trim OK') or holding_period_bucket == 'taxable_long_term_gain':
        return 'LT trim OK', 'already long-term', ['TAX_LONG_TERM_OK']
    # Risk overrides tax waiting advice — short-term gain but exit is required
    if lot_override and lot_override[0] == 'ST risk trim':
        return 'ST risk trim', 'risk forces exit despite short-term tax cost', ['TAX_ST_RISK_TRIM']
    if (lot_override and lot_override[0] == 'ST trim OK') or (tax_defer_trim and st_trim_within_budget):
        return 'ST trim OK', 'inside tax budget', ['TAX_SHORT_TERM_OK']
    if (lot_override and lot_override[0] == 'ST defer') or tax_defer_trim:
        return 'ST defer', 'wait for long-term', ['TAX_SHORT_TERM_DEFER']
    return 'Tax-neutral', 'tax timing is not the main constraint', ['TAX_NEUTRAL']


def _final_execution_layer(*, stock_action: str, portfolio_action: str, tax_action: str, current_price: float | None, invalidation: float | None, hard_max: bool, risk_budget_breached: bool, excessive_risk: bool, exposure_context_limited: bool) -> tuple[str, str, list[str]]:
    if stock_action == 'SELL':
        return 'sell advised', 'stock sell verdict stands; tax may guide execution details only', ['FINAL_STOCK_SELL_IMMUTABLE']
    if stock_action == 'AVOID':
        return 'avoid / exit watch', 'stock avoid verdict stands; tax may guide execution details only', ['FINAL_STOCK_AVOID_IMMUTABLE']
    if stock_action == 'TRIM':
        if hard_max or risk_budget_breached or excessive_risk:
            return 'Risk trim', 'risk overrides tax timing', ['FINAL_TRIM_RISK_PRIORITY']
        if tax_action in {'ST trim OK', 'LT trim OK'}:
            return 'trim', 'trim is supported and tax timing is acceptable', ['FINAL_TRIM_EXECUTE']
        return 'defer trim', 'trim verdict stands but tax timing argues for waiting', ['FINAL_TRIM_DEFER_FOR_TAX']
    if stock_action == 'HOLD':
        if portfolio_action == 'Oversized watch':
            return 'hold / oversized watch', 'continue holding but monitor elevated sizing', ['FINAL_HOLD_OVERSIZED_WATCH']
        if portfolio_action == 'Underweight watch':
            return 'hold / underweight watch', 'continue holding; position is smaller than typical tracked exposure', ['FINAL_HOLD_UNDERWEIGHT_WATCH']
        if tax_action == 'Loss review':
            return 'Loss review', 'possible tax-loss harvest if thesis weakens', ['FINAL_HOLD_TAX_LOSS_REVIEW']
        if exposure_context_limited:
            return 'hold', 'continue holding. Sizing context limited.', ['FINAL_HOLD_CONTEXT_LIMITED']
        return 'hold', 'continue holding', ['FINAL_HOLD_DEFAULT']
    if stock_action in {'BUY', 'ADD'}:
        if portfolio_action == 'Add OK':
            return 'Add OK', 'stock and portfolio both support adding', ['FINAL_ADD_ALLOWED']
        return 'No add', 'stock thesis is positive but portfolio limits block adding', ['FINAL_ADD_BLOCKED_BY_PORTFOLIO']
    return 'manual review', 'execution guidance needs manual review', ['FINAL_MANUAL_REVIEW']


def _weight_context_text(weight_pct: float | None, exposure_context_limited: bool) -> str:
    formatted = _fmt_pct(weight_pct) or 'n/a'
    if exposure_context_limited:
        return f"{formatted} of tracked holdings entered so far"
    return formatted


def analyze_tracked_holding(ticker: str, holding: dict[str, Any] | None = None, position_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    row = evaluate_live_candidate(ticker)
    readiness = assess_data_readiness(build_readiness_context(ticker, row, holding))
    if not readiness.allow_scoring:
        return _readiness_blocked_row(ticker, row, holding, readiness)
    price = row.get('price') or {}
    bucket_tags = _bucket_tags(ticker, row)
    sector, industry, theme_tags = _sector_industry(ticker, row, bucket_tags)
    shares = _n((holding or {}).get('shares'))
    avg_cost = _n((holding or {}).get('avg_cost'))
    current_price = _n(price.get('latest_close'))
    prev_close = _n(price.get('prev_close'))
    daily_change = _n(price.get('daily_change'))
    daily_change_pct = _n(price.get('daily_change_pct'))
    invalidation = _n(row.get('invalidation_price'))
    target = _n(row.get('target_price'))
    market_value = shares * current_price if shares is not None and current_price is not None else None
    cost_basis = shares * avg_cost if shares is not None and avg_cost is not None else None
    unrealized_pnl_dollars = shares * (current_price - avg_cost) if shares is not None and current_price is not None and avg_cost is not None else None
    unrealized_pnl_pct = (((current_price / avg_cost) - 1.0) * 100.0) if current_price is not None and avg_cost not in (None, 0) else None
    day_pnl_dollars = shares * daily_change if shares is not None and daily_change is not None else None
    dollar_risk_to_invalidation = shares * max(0.0, current_price - invalidation) if shares is not None and current_price is not None and invalidation is not None else None
    pct_to_invalidation = (((current_price - invalidation) / current_price) * 100.0) if current_price not in (None, 0) and invalidation is not None else None
    target_profit_dollars = shares * max(0.0, target - current_price) if shares is not None and current_price is not None and target is not None else None
    reward_risk_dollars = (target_profit_dollars / dollar_risk_to_invalidation) if target_profit_dollars not in (None,) and dollar_risk_to_invalidation not in (None, 0) else None
    trim_examples = _trim_examples(shares)
    lot_summary = _lot_action_summary(ticker.upper())
    timeframe = str((position_meta or {}).get('planned_horizon') or 'open holding')
    actions = _action_layers(row, holding or {}, 'NORMAL_POSITION', current_price, invalidation, target)

    # --- Exit discipline classification ---
    # Use entry_price from position_meta if available; fall back to avg_cost.
    exit_entry_price = (
        _n((position_meta or {}).get('entry_price')) or avg_cost or current_price
    )
    inferred_purchase_date = (
        (holding or {}).get('purchase_date')
        or _earliest_tax_lot_open_date(ticker.upper())
    )
    exit_entry_date = str((position_meta or {}).get('entry_date') or inferred_purchase_date or '')
    exit_position_dict = {
        'ticker': ticker,
        'entry_price': exit_entry_price,
        'entry_date': exit_entry_date,
        'planned_horizon': timeframe,
        'shares': shares,
        'avg_cost': avg_cost,
    }
    event_risk = _event_risk_for_ticker(ticker)
    exit_classification = classify_position_state(exit_position_dict, row, event_risk)

    return {
        'ticker': ticker.upper(),
        'shares': shares,
        'avg_cost': avg_cost,
        'purchase_date': inferred_purchase_date,
        'account': (holding or {}).get('account'),
        'notes': (holding or {}).get('notes'),
        'current_price': current_price,
        'prev_close': prev_close,
        'market_value': market_value,
        'cost_basis': cost_basis,
        'unrealized_pnl_dollars': unrealized_pnl_dollars,
        'unrealized_pnl_pct': unrealized_pnl_pct,
        'day_pnl_dollars': day_pnl_dollars,
        'day_pnl_pct': daily_change_pct,
        'invalidation_price': invalidation,
        'target_price': target,
        'dollar_risk_to_invalidation': dollar_risk_to_invalidation,
        'pct_to_invalidation': pct_to_invalidation,
        'target_profit_dollars': target_profit_dollars,
        'reward_risk_dollars': reward_risk_dollars,
        'reward_risk_ratio': row.get('reward_risk_ratio'),
        'candidate_quality_score': row.get('final_score'),
        'internal_category': row.get('final_candidate_category'),
        'price': price,
        'tax_lot_summary': lot_summary,
        'bucket_tags': bucket_tags,
        'sector': sector,
        'industry': industry,
        'theme_tags': theme_tags,
        'trim_examples': trim_examples,
        'timeframe': timeframe,
        'raw_candidate': row,
        'data_readiness': {
            'status': readiness.status.value,
            'allow_scoring': readiness.allow_scoring,
            'confidence_cap': readiness.confidence_cap.value if readiness.confidence_cap else None,
            'reason_codes': readiness.reason_codes,
            'blocking_fields': readiness.blocking_fields,
            'data_as_of': readiness.data_as_of.isoformat() if readiness.data_as_of else None,
            'valid_until': readiness.valid_until.isoformat() if readiness.valid_until else None,
        },
        'missing_data_fields': [
            name for name, value in {
                'shares': shares,
                'avg_cost': avg_cost,
                'current_price': current_price,
                'invalidation_price': invalidation,
                'target_price': target,
            }.items() if value is None
        ],
        'invalidation_source': 'candidate_quality' if invalidation is not None else None,
        'target_source': 'candidate_quality' if target is not None else None,
        'stock_action': actions['stock_action'],
        'stock_confidence': actions['stock_confidence'],
        'stock_timeframe': actions['stock_timeframe'],
        'stock_thesis_state': actions['stock_thesis_state'],
        'stock_risk_reward': actions['stock_risk_reward'],
        'stock_invalidation_state': actions['stock_invalidation_state'],
        'stock_reason': actions['stock_reason'],
        'stock_reason_codes': actions['stock_reason_codes'],
        'stock_rule_band': actions['stock_rule_band'],
        'portfolio_action': actions['portfolio_action'],
        'portfolio_reason': actions['portfolio_reason'],
        'portfolio_reason_codes': actions['portfolio_reason_codes'],
        'tax_action': actions['tax_action'],
        'tax_reason': actions['tax_reason'],
        'tax_reason_codes': actions['tax_reason_codes'],
        'final_action': actions['final_action'],
        'final_reason': actions['final_reason'],
        'final_reason_codes': actions['final_reason_codes'],
        'status_label': _display_final_action(actions['final_action']),
        'suggested_action': actions['final_reason'],
        'portfolio_risk_pct': None,
        'excessive_risk_flags': [],
        'estimated_short_term_gain_from_trim': _estimated_trim_gain({
            'shares': shares,
            'avg_cost': avg_cost,
            'current_price': current_price,
        }),
        # Exit discipline fields
        'monitor_state': exit_classification['monitor_state'],
        'monitor_severity': exit_classification['severity'],
        'exit_reason_code': exit_classification['exit_reason_code'],
        'exit_reason_plain': exit_classification['exit_reason_plain'],
        'exit_action_suggestion': exit_classification['action_suggestion'],
        'exit_trim_examples': exit_classification.get('trim_examples'),
        'exit_holding_days': exit_classification.get('holding_days'),
        'exit_entry_price': exit_entry_price,
        'exit_entry_date': exit_entry_date,
        'exit_pnl_pct': exit_classification.get('unrealized_pnl_pct'),
        'exit_pnl_dollars': exit_classification.get('unrealized_pnl_dollars'),
        'exit_event_risk_flag': exit_classification.get('event_risk_flag'),
        'exit_classification': exit_classification,
    }


def build_holdings_summary() -> dict[str, Any]:
    snapshot = load_holdings_snapshot(refresh=True)
    active = [row for row in snapshot.get('holdings', []) if isinstance(row, dict) and str(row.get('status') or 'active').lower() == 'active']
    analyzed = [analyze_tracked_holding(str(row.get('ticker') or '').upper(), row) for row in active if row.get('ticker')]
    known_market_values = [r['market_value'] for r in analyzed if r.get('market_value') is not None]
    total_market_value = sum(known_market_values) if known_market_values else None
    known_costs = [r['cost_basis'] for r in analyzed if r.get('cost_basis') is not None]
    total_cost_basis = sum(known_costs) if known_costs else None
    known_pnls = [r['unrealized_pnl_dollars'] for r in analyzed if r.get('unrealized_pnl_dollars') is not None]
    total_unrealized_pnl_dollars = sum(known_pnls) if known_pnls else None
    total_unrealized_pnl_pct = ((total_unrealized_pnl_dollars / total_cost_basis) * 100.0) if total_unrealized_pnl_dollars is not None and total_cost_basis not in (None, 0) else None
    holdings_with_entered_basis = [r for r in analyzed if r.get('shares') is not None and r.get('avg_cost') is not None]
    holdings_with_market_value = [r for r in analyzed if r.get('market_value') is not None]
    exposure_context_limited = len(analyzed) < 3 or len(holdings_with_market_value) <= 1
    sector_totals: dict[str, float] = {}
    tag_totals: dict[str, float] = {}
    for row in analyzed:
        mv = row.get('market_value')
        if mv is None:
            continue
        if row.get('sector'):
            sector_totals[row['sector']] = sector_totals.get(row['sector'], 0.0) + mv
        for tag in row.get('theme_tags') or []:
            tag_totals[tag] = tag_totals.get(tag, 0.0) + mv
    for row in analyzed:
        mv = row.get('market_value')
        weight_pct = ((mv / total_market_value) * 100.0) if mv is not None and total_market_value not in (None, 0) else None
        portfolio_risk_pct = ((row.get('dollar_risk_to_invalidation') / total_market_value) * 100.0) if row.get('dollar_risk_to_invalidation') is not None and total_market_value not in (None, 0) else None
        row['position_weight_pct'] = weight_pct
        row['portfolio_risk_pct'] = portfolio_risk_pct
        row['exposure_context_limited'] = exposure_context_limited
        readiness = row.get('data_readiness') or {}
        if readiness and not readiness.get('allow_scoring', True):
            row['risk_label'] = 'DATA_READYNESS_BLOCKED'
            row['status_label'] = readiness.get('status') or 'INSUFFICIENT_DATA'
            row['suggested_action'] = '; '.join(readiness.get('reason_codes') or []) or 'data readiness gate blocked scoring'
            row['excessive_risk_flags'] = []
            row['sector_weight_pct'] = ((sector_totals.get(row['sector'], 0.0) / total_market_value) * 100.0) if row.get('sector') and total_market_value not in (None, 0) else None
            continue
        row['risk_label'] = _exposure_label(weight_pct, row.get('dollar_risk_to_invalidation'), exposure_context_limited)
        actions = _action_layers(
            row,
            {'shares': row.get('shares'), 'avg_cost': row.get('avg_cost'), 'purchase_date': row.get('purchase_date'), 'account': row.get('account')},
            row['risk_label'],
            row.get('current_price'),
            row.get('invalidation_price'),
            row.get('target_price'),
            exposure_context_limited,
        )
        row['stock_action'] = actions['stock_action']
        row['stock_confidence'] = actions['stock_confidence']
        row['stock_timeframe'] = actions['stock_timeframe']
        row['stock_thesis_state'] = actions['stock_thesis_state']
        row['stock_risk_reward'] = actions['stock_risk_reward']
        row['stock_invalidation_state'] = actions['stock_invalidation_state']
        row['stock_reason'] = actions['stock_reason']
        row['stock_reason_codes'] = actions['stock_reason_codes']
        row['stock_rule_band'] = actions['stock_rule_band']
        row['portfolio_action'] = actions['portfolio_action']
        row['portfolio_reason'] = actions['portfolio_reason']
        row['portfolio_reason_codes'] = actions['portfolio_reason_codes']
        row['tax_action'] = actions['tax_action']
        row['tax_reason'] = actions['tax_reason']
        row['tax_reason_codes'] = actions['tax_reason_codes']
        row['final_action'] = actions['final_action']
        row['final_reason'] = actions['final_reason']
        row['final_reason_codes'] = actions['final_reason_codes']
        row['status_label'] = _display_final_action(actions['final_action'])
        row['suggested_action'] = actions['final_reason']
        row['excessive_risk_flags'] = _excessive_risk_flags(row, row.get('current_price'), row.get('invalidation_price'))
        row['sector_weight_pct'] = ((sector_totals.get(row['sector'], 0.0) / total_market_value) * 100.0) if row.get('sector') and total_market_value not in (None, 0) else None
    largest = max((r for r in analyzed if r.get('market_value') is not None), key=lambda r: r['market_value'], default=None)
    biggest_risk = max((r for r in analyzed if r.get('dollar_risk_to_invalidation') is not None), key=lambda r: r['dollar_risk_to_invalidation'], default=None)
    estimated_total_dollar_risk_to_invalidations = sum(r['dollar_risk_to_invalidation'] for r in analyzed if r.get('dollar_risk_to_invalidation') is not None) or None
    sector_weight_pct = {k: round((v / total_market_value) * 100.0, 3) for k, v in sector_totals.items()} if total_market_value not in (None, 0) else {}
    concentration_flags: list[str] = []
    if exposure_context_limited:
        concentration_flags.append(f"Concentration context is limited because only {len(holdings_with_entered_basis)} holding(s) have shares/cost entered.")
    elif largest and _n(largest.get('position_weight_pct'), 0.0) >= 20.0:
        concentration_flags.append(f"{largest['ticker']} is over 20% of tracked value")
    if not exposure_context_limited and total_market_value not in (None, 0):
        if ((tag_totals.get('tech', 0.0) / total_market_value) * 100.0) >= 40.0:
            concentration_flags.append('technology concentration is elevated')
        if ((tag_totals.get('semiconductor', 0.0) / total_market_value) * 100.0) >= 30.0:
            concentration_flags.append('semiconductor concentration is elevated')
        if ((tag_totals.get('ai', 0.0) / total_market_value) * 100.0) >= 30.0:
            concentration_flags.append('AI concentration is elevated')
        if (((tag_totals.get('high_beta', 0.0) + tag_totals.get('speculative', 0.0)) / total_market_value) * 100.0) >= 35.0:
            concentration_flags.append('high-beta/speculative exposure is elevated')
    analyzed.sort(key=lambda r: (
        _status_priority(r['status_label']),
        -(r.get('dollar_risk_to_invalidation') or 0.0),
        -(r.get('market_value') or 0.0),
        r['ticker'],
    ))
    return {
        'generated_at': now_iso(),
        'real_notifications_enabled': False,
        'snapshot_updated_at': snapshot.get('updated_at'),
        'holdings': analyzed,
        'portfolio': {
            'tax_budget': _tax_budget_summary(),
            'total_market_value': total_market_value,
            'total_cost_basis': total_cost_basis,
            'total_unrealized_pnl_dollars': total_unrealized_pnl_dollars,
            'total_unrealized_pnl_pct': total_unrealized_pnl_pct,
            'largest_position': None if not largest else {
                'ticker': largest['ticker'],
                'market_value': largest.get('market_value'),
                'position_weight_pct': largest.get('position_weight_pct'),
            },
            'biggest_dollar_risk': None if not biggest_risk else {
                'ticker': biggest_risk['ticker'],
                'dollar_risk_to_invalidation': biggest_risk.get('dollar_risk_to_invalidation'),
            },
            'sector_weight_pct': sector_weight_pct,
            'estimated_total_dollar_risk_to_invalidations': estimated_total_dollar_risk_to_invalidations,
            'concentration_flags': concentration_flags,
            'exposure_context_limited': exposure_context_limited,
            'holdings_count': len(analyzed),
            'holdings_with_entered_basis_count': len(holdings_with_entered_basis),
            'holdings_with_market_value_count': len(holdings_with_market_value),
        },
    }


def format_holdings_summary_brief(report: dict[str, Any]) -> str:
    lines = ['MSA holdings summary', '']
    portfolio = report.get('portfolio') or {}
    lines.append('Portfolio summary:')
    lines.append(f"- tracked value: {_fmt_money(portfolio.get('total_market_value')) or 'n/a'}")
    lines.append(f"- total unrealized P/L: {_fmt_signed_money(portfolio.get('total_unrealized_pnl_dollars')) or 'n/a'} / {_fmt_pct(portfolio.get('total_unrealized_pnl_pct')) or 'n/a'}")
    tax_budget = portfolio.get('tax_budget') or {}
    lines.append(f"- ST safe gain budget: {_fmt_money(tax_budget.get('short_term_gain_budget_safe')) or 'n/a'}")
    largest = portfolio.get('largest_position') or {}
    lines.append(f"- largest holding: {largest.get('ticker') or 'n/a'}")
    biggest_risk = portfolio.get('biggest_dollar_risk') or {}
    risk_line = biggest_risk.get('ticker') or 'n/a'
    if biggest_risk.get('dollar_risk_to_invalidation') is not None:
        risk_line += f" ({_fmt_money(biggest_risk.get('dollar_risk_to_invalidation'))})"
    lines.append(f"- biggest dollar risk: {risk_line}")
    if portfolio.get('concentration_flags'):
        lines.append(f"- concentration warning: {portfolio['concentration_flags'][0]}")
    else:
        lines.append('- concentration warning: none')
    if portfolio.get('exposure_context_limited'):
        lines.append('- Exposure context is limited. Add shares/avg cost for more holdings to make position weights and concentration warnings reliable.')
    lines.extend(['', 'Holdings:'])
    holdings = report.get('holdings') or []
    if not holdings:
        lines.append('- no tracked holdings')
        return '\n'.join(lines)
    for row in holdings:
        lines.append(f"- {row['ticker']} — {_display_status_label(row.get('status_label'))}")
        readiness = row.get('data_readiness') or {}
        if readiness and not readiness.get('allow_scoring', True):
            lines.append(f"  readiness: {_plain_label(readiness.get('status'))}")
            if readiness.get('reason_codes'):
                plain_reasons = [_plain_label(code) for code in (readiness.get('reason_codes') or [])]
                lines.append(f"  reasons: {', '.join(plain_reasons)}")
            continue
        lines.append(f"  shares / avg cost: {row.get('shares') or 'n/a'} / {row.get('avg_cost') or 'n/a'}")
        lines.append(f"  current price: {row.get('current_price') or 'n/a'}")
        lines.append(f"  market value: {_fmt_money(row.get('market_value')) or 'n/a'}")
        lines.append(f"  unrealized P/L: {_fmt_signed_money(row.get('unrealized_pnl_dollars')) or 'n/a'} / {_fmt_pct(row.get('unrealized_pnl_pct')) or 'n/a'}")
        lines.append(f"  position weight: {_weight_context_text(row.get('position_weight_pct'), bool(row.get('exposure_context_limited')))}")
        lines.append(f"  risk label: {_display_status_label(row.get('risk_label'))}")
        lines.append(f"  advice: {_display_status_label(row.get('status_label'))}")
    return '\n'.join(lines)


def build_tax_context_report(ticker: str | None = None) -> dict[str, Any]:
    ctx = _tax_lot_context()
    holdings = ctx.get('holdings') or {}
    if ticker:
        row = holdings.get(str(ticker).upper())
        return {
            'tax_lot_context': ctx.get('tax_lot_context') or _tax_budget_summary(),
            'ticker': str(ticker).upper(),
            'holding': row,
        }
    return {
        'tax_lot_context': ctx.get('tax_lot_context') or _tax_budget_summary(),
        'holdings': holdings,
    }


def format_tax_context_brief(report: dict[str, Any]) -> str:
    ctx = report.get('tax_lot_context') or {}
    ticker = report.get('ticker')
    if ticker:
        holding = report.get('holding') or {}
        if not holding:
            return f"No saved tax-lot context for {ticker}."
        lines = [f"Tax lots — {ticker}"]
        lines.append(f"- qty: {holding.get('total_qty')}")
        lines.append(f"- avg cost: {holding.get('avg_cost')}")
        lines.append(f"- current price: {holding.get('current_price')}")
        lines.append(f"- market value: {holding.get('market_value')}")
        for lot in holding.get('lots') or []:
            lines.append(f"- {lot.get('open_date')}: qty {lot.get('qty')} @ {lot.get('cost')} — {lot.get('tax_action')}")
        return '\n'.join(lines)
    return '\n'.join([
        'Tax lot context',
        f"- filing status: {ctx.get('filing_status') or 'n/a'}",
        f"- estimated taxable income before trades: {_fmt_money(ctx.get('estimated_2026_taxable_income_before_trades') or ctx.get('projected_taxable_income_before_trades')) or 'n/a'}",
        f"- ST safe gain budget: {_fmt_money(ctx.get('short_term_gain_budget_safe')) or 'n/a'}",
        f"- bracket top: {_fmt_money(ctx.get('estimated_2026_12pct_bracket_top') or ctx.get('current_bracket_top')) or 'n/a'}",
        'Use: tax lots TICKER',
    ])


def build_position_monitor_report(active_position_meta: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    active_position_meta = active_position_meta or {}
    holding_map = active_holdings_map(refresh=True)
    tickers = sorted(set(holding_map.keys()) | set(active_position_meta.keys()))
    positions = []
    for ticker in tickers:
        positions.append(analyze_tracked_holding(ticker, holding_map.get(ticker), active_position_meta.get(ticker)))
    summary = build_holdings_summary()
    by_ticker = {row['ticker']: row for row in summary.get('holdings', [])}
    for row in positions:
        if row['ticker'] in by_ticker:
            row.update({
                'position_weight_pct': by_ticker[row['ticker']].get('position_weight_pct'),
                'risk_label': by_ticker[row['ticker']].get('risk_label'),
                'exposure_context_limited': by_ticker[row['ticker']].get('exposure_context_limited'),
                'sector_weight_pct': by_ticker[row['ticker']].get('sector_weight_pct'),
                'status_label': by_ticker[row['ticker']].get('status_label'),
                'suggested_action': by_ticker[row['ticker']].get('suggested_action'),
                # Use portfolio-weighted final_action so "Portfolio read" reflects actual
                # concentration context — the initial call uses NORMAL_POSITION which
                # may miss hard-max / oversized checks done in build_holdings_summary.
                'final_action': by_ticker[row['ticker']].get('final_action'),
            })
        else:
            row['position_weight_pct'] = None
            row['risk_label'] = _exposure_label(None, row.get('dollar_risk_to_invalidation'), True)
            row['exposure_context_limited'] = True
        row['verdict'] = row.get('status_label') or 'hold'
        # Elevate severity to CAUTION for positions over the formal concentration limit
        weight = _n(row.get('position_weight_pct'))
        if weight is not None and weight > CONCENTRATION_WARNING_WEIGHT_PCT:
            current_sev = str(row.get('monitor_severity') or 'info')
            if SEVERITY_ORDER.get(current_sev, 99) > SEVERITY_ORDER.get('caution', 2):
                row['monitor_severity'] = 'caution'
                ec = row.get('exit_classification')
                if isinstance(ec, dict):
                    ec['severity'] = 'caution'
    positions.sort(key=lambda r: (
        SEVERITY_ORDER.get(r.get('monitor_severity') or 'info', 3),
        _status_priority(r['verdict']),
        -(r.get('dollar_risk_to_invalidation') or 0.0),
        -(r.get('market_value') or 0.0),
        r['ticker'],
    ))

    # Log exit events for evaluation trail (append-only, observe-only)
    for pos_row in positions:
        try:
            ec = pos_row.get('exit_classification')
            if ec:
                pos_dict = {
                    'ticker': pos_row['ticker'],
                    'entry_price': pos_row.get('exit_entry_price'),
                    'entry_date': pos_row.get('exit_entry_date'),
                    'shares': pos_row.get('shares'),
                    'avg_cost': pos_row.get('avg_cost'),
                }
                event = build_exit_event(pos_dict, ec, logged_from='position-monitor')
                log_exit_event(event)
        except Exception:
            pass  # logging must never crash position monitor

    return {
        'generated_at': now_iso(),
        'real_notifications_enabled': False,
        'positions': positions,
        'portfolio': summary.get('portfolio'),
    }


def format_position_monitor_brief(report: dict[str, Any], debug: bool = False) -> str:
    """Format active position monitor output.

    Args:
        report: output of build_position_monitor_report().
        debug: if True, show raw reason codes and internal fields.
               if False (default), show only plain-English guidance.
    """
    from live.exit_discipline import format_position_lines, SEVERITY_ORDER
    lines = ['MSA active position monitor', '']
    positions = report.get('positions') or []
    if not positions:
        lines.append('- No tracked active positions.')
        lines.append('')
        lines.append('Notifications: disabled')
        return '\n'.join(lines)

    # Group by severity
    severity_groups: dict[str, list[dict[str, Any]]] = {}
    for row in positions:
        sev = str(row.get('monitor_severity') or 'info')
        severity_groups.setdefault(sev, []).append(row)

    section_labels = {
        'sell_advised': '== SELL ADVISED ==',
        'warning':      '== WARNING ==',
        'caution':      '== CAUTION ==',
        'info':         '== INFO / HOLD ==',
    }

    for sev in sorted(severity_groups, key=lambda s: SEVERITY_ORDER.get(s, 99)):
        label = section_labels.get(sev, f'== {sev.upper()} ==')
        lines.append(label)
        for row in severity_groups[sev]:
            ec = row.get('exit_classification') or {}
            if ec.get('monitor_state'):
                # Merge position-level fields the classifier may not have
                ec_with_shares = {**ec}
                if not ec_with_shares.get('trim_examples') and row.get('exit_trim_examples'):
                    ec_with_shares['trim_examples'] = row['exit_trim_examples']
                pos_lines = format_position_lines(ec_with_shares, debug=debug)
                for pl in pos_lines:
                    lines.append(pl)
            else:
                lines.append(f"{row.get('ticker') or 'UNKNOWN'} — {_display_status_label(row.get('status_label'))}")
                lines.append(f"  Suggested action: {_plain_label(row.get('suggested_action'))}")
            # Show portfolio context (never hidden — it is position data, not reason codes)
            sev = str(row.get('monitor_severity') or 'info')
            if row.get('shares') is not None:
                readiness = row.get('data_readiness') or {}
                price_ok = bool(readiness.get('allow_scoring', True))
                value_str = _fmt_money(row.get('market_value')) or 'n/a'
                if not price_ok:
                    value_str = f"{value_str} (stale)"
                lines.append(
                    f"  Holdings: {row['shares']} shares @ ${row.get('avg_cost') or 'n/a'} avg | "
                    f"value ~{value_str} | "
                    f"weight {_weight_context_text(row.get('position_weight_pct'), bool(row.get('exposure_context_limited')))}"
                )
            # Tax note for actionable positions (SELL or WARNING) — helps evaluate cost of action
            if not debug and sev in {'sell_advised', 'warning'}:
                tax_action = row.get('tax_action')
                _tax_notes: dict[str, str] = {
                    'LT trim OK':   'long-term gain — favorable to exit',
                    'ST trim OK':   'short-term gain — may be within tax budget',
                    'ST defer':     'short-term gain — consider deferring to long-term if possible',
                    'ST risk trim': 'short-term gain — risk demands exit despite higher tax rate',
                    'Loss review':  'at a loss — exit may qualify for tax-loss harvest',
                    'Tax-neutral':  'no strong tax timing argument',
                }
                tax_note = _tax_notes.get(str(tax_action or ''))
                if tax_note:
                    # Append LTCG timing when deferral window is actionable (within 180 days)
                    if str(tax_action or '') in {'ST risk trim', 'ST defer'}:
                        ltcg = _days_to_ltcg_note(row)
                        if ltcg:
                            tax_note = f"{tax_note}; {ltcg}"
                    lines.append(f"  Tax: {tax_note}")
            if not debug:
                # Show the action-layer verdict as a secondary read only when it adds
                # directionally consistent context that the exit lines don't already cover.
                final = row.get('final_action') or row.get('verdict')
                if final and final not in {'hold', 'HOLD_AS_PLANNED'}:
                    if sev in {'sell_advised', 'warning'}:
                        # Exit discipline lines already give full direction; skip portfolio read
                        # to avoid showing contradictory "Add OK" or "Hold; add blocked" labels.
                        pass
                    elif sev == 'caution':
                        # Only surface portfolio read when it confirms the trim/reduce direction.
                        final_disp = _display_status_label(final)
                        _trim_signals = {'trim', 'Trim', 'risk', 'Risk', 'sell', 'Sell',
                                         'exit', 'Exit', 'loss', 'Loss', 'reduce', 'Reduce'}
                        if any(tok in final_disp for tok in _trim_signals):
                            lines.append(f"  Portfolio read: {final_disp}")
                    else:
                        lines.append(f"  Portfolio read: {_display_status_label(final)}")
            # Concentration note — shown whenever the formal limit is breached
            if not debug:
                weight = _n(row.get('position_weight_pct'))
                if weight is not None and weight > CONCENTRATION_WARNING_WEIGHT_PCT:
                    lines.append(
                        f"  Concentration: {weight:.1f}% of tracked holdings — "
                        f"exceeds {CONCENTRATION_WARNING_WEIGHT_PCT:.0f}% limit; "
                        f"consider trimming to reduce exposure"
                    )
            else:
                lines.append(f"  stock_action={row.get('stock_action')} | portfolio_action={row.get('portfolio_action')} | tax_action={row.get('tax_action')} | final={row.get('final_action')}")
                lines.append(f"  stock_reason_codes={row.get('stock_reason_codes')}")
                lines.append(f"  portfolio_reason_codes={row.get('portfolio_reason_codes')}")
            lines.append('')

    lines.append('Notifications: disabled')
    return '\n'.join(lines)
