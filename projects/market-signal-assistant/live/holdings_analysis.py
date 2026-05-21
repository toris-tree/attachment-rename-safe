from __future__ import annotations

from math import floor
from typing import Any

from common import now_iso
from live.candidate_quality import evaluate_live_candidate
from live.holdings_state import active_holdings_map, load_holdings_snapshot

SMALL_WEIGHT_PCT = 3.0
NORMAL_WEIGHT_PCT = 10.0
ELEVATED_WEIGHT_PCT = 20.0
SMALL_DOLLAR_RISK = 500.0
NORMAL_DOLLAR_RISK = 2000.0
ELEVATED_DOLLAR_RISK = 5000.0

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


def _suggested_action(row: dict[str, Any], holding: dict[str, Any], label: str, current_price: float | None, invalidation: float | None, target: float | None, exposure_context_limited: bool = False) -> tuple[str, str]:
    category = str(row.get('final_candidate_category') or '')
    extension_penalty = _n(row.get('extension_penalty'), 0.0) or 0.0
    rollover_penalty = _n(row.get('rollover_penalty'), 0.0) or 0.0
    if current_price is not None and invalidation is not None and current_price <= invalidation:
        return 'sell advised', 'sell advised if invalidation broke'
    if category in {'FAILED_BREAKOUT_AVOID', 'LOW_QUALITY_AVOID_CONFIRMED'}:
        return 'sell advised', 'sell advised if invalidation broke'
    if (target is not None and current_price is not None and current_price >= target) or extension_penalty >= 15 or category == 'MOMENTUM_EXTENDED_DO_NOT_CHASE':
        if exposure_context_limited:
            return 'trim', 'consider trimming if the setup is extended. Sizing context limited.'
        if label == 'OVERSIZED_POSITION':
            return 'trim', 'consider trimming; risk is elevated and adding more is not favored'
        return 'trim', 'consider trimming; partial profit may be reasonable'
    if rollover_penalty >= 15 or category == 'ROLLOVER_RISK':
        if exposure_context_limited:
            return 'caution', 'tighten risk. Sizing context limited.'
        if label == 'OVERSIZED_POSITION':
            return 'caution', 'tighten risk and do not add while the position is oversized'
        return 'caution', 'tighten risk'
    if exposure_context_limited:
        return 'hold', 'continue holding. Sizing context limited.'
    if label == 'OVERSIZED_POSITION':
        return 'hold', 'continue holding if the thesis still holds, but do not add'
    return 'hold', 'continue holding'


def _weight_context_text(weight_pct: float | None, exposure_context_limited: bool) -> str:
    formatted = _fmt_pct(weight_pct) or 'n/a'
    if exposure_context_limited:
        return f"{formatted} of tracked holdings entered so far"
    return formatted


def analyze_tracked_holding(ticker: str, holding: dict[str, Any] | None = None, position_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    row = evaluate_live_candidate(ticker)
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
    timeframe = str((position_meta or {}).get('planned_horizon') or 'open holding')
    status_label, suggested_action = _suggested_action(row, holding or {}, 'NORMAL_POSITION', current_price, invalidation, target)
    return {
        'ticker': ticker.upper(),
        'shares': shares,
        'avg_cost': avg_cost,
        'purchase_date': (holding or {}).get('purchase_date'),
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
        'bucket_tags': bucket_tags,
        'sector': sector,
        'industry': industry,
        'theme_tags': theme_tags,
        'trim_examples': trim_examples,
        'timeframe': timeframe,
        'raw_candidate': row,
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
        'status_label': status_label,
        'suggested_action': suggested_action,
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
        row['position_weight_pct'] = weight_pct
        row['exposure_context_limited'] = exposure_context_limited
        row['risk_label'] = _exposure_label(weight_pct, row.get('dollar_risk_to_invalidation'), exposure_context_limited)
        row['status_label'], row['suggested_action'] = _suggested_action(
            row['raw_candidate'],
            {'shares': row.get('shares'), 'avg_cost': row.get('avg_cost')},
            row['risk_label'],
            row.get('current_price'),
            row.get('invalidation_price'),
            row.get('target_price'),
            exposure_context_limited,
        )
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
        0 if r['status_label'] == 'sell advised' else 1 if r['status_label'] == 'caution' else 2 if r['status_label'] == 'trim' else 3,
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
        lines.append(f"- {row['ticker']} — {row['status_label']}")
        lines.append(f"  shares / avg cost: {row.get('shares') or 'n/a'} / {row.get('avg_cost') or 'n/a'}")
        lines.append(f"  current price: {row.get('current_price') or 'n/a'}")
        lines.append(f"  market value: {_fmt_money(row.get('market_value')) or 'n/a'}")
        lines.append(f"  unrealized P/L: {_fmt_signed_money(row.get('unrealized_pnl_dollars')) or 'n/a'} / {_fmt_pct(row.get('unrealized_pnl_pct')) or 'n/a'}")
        lines.append(f"  position weight: {_weight_context_text(row.get('position_weight_pct'), bool(row.get('exposure_context_limited')))}")
        lines.append(f"  risk label: {row.get('risk_label') or 'n/a'}")
        lines.append(f"  suggested action: {row.get('suggested_action')}")
    return '\n'.join(lines)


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
            })
        else:
            row['position_weight_pct'] = None
            row['risk_label'] = _exposure_label(None, row.get('dollar_risk_to_invalidation'), True)
            row['exposure_context_limited'] = True
        row['verdict'] = row.get('status_label') or 'hold'
    positions.sort(key=lambda r: (
        0 if r['verdict'] == 'sell advised' else 1 if r['verdict'] == 'caution' else 2 if r['verdict'] == 'trim' else 3,
        -(r.get('dollar_risk_to_invalidation') or 0.0),
        -(r.get('market_value') or 0.0),
        r['ticker'],
    ))
    return {
        'generated_at': now_iso(),
        'real_notifications_enabled': False,
        'positions': positions,
        'portfolio': summary.get('portfolio'),
    }


def format_position_monitor_brief(report: dict[str, Any]) -> str:
    lines = ['MSA active position monitor', '']
    positions = report.get('positions') or []
    if not positions:
        lines.append('- no tracked active positions')
        return '\n'.join(lines)
    for row in positions:
        lines.append(f"- {row['ticker']} — {row['verdict']}")
        lines.append('  Position:')
        lines.append(f"  You own {row.get('shares') or 'n/a'} shares at {row.get('avg_cost') or 'n/a'}.")
        lines.append(f"  Current value: about {_fmt_money(row.get('market_value')) or 'n/a'}.")
        lines.append(f"  Unrealized P/L: {_fmt_signed_money(row.get('unrealized_pnl_dollars')) or 'n/a'} / {_fmt_pct(row.get('unrealized_pnl_pct')) or 'n/a'}.")
        lines.append('  Risk:')
        lines.append(f"  Risk to current invalidation line: about {_fmt_money(row.get('dollar_risk_to_invalidation')) or 'n/a'} if available.")
        lines.append(f"  Position weight: {_weight_context_text(row.get('position_weight_pct'), bool(row.get('exposure_context_limited')))}.")
        lines.append('  Current read:')
        lines.append(f"  {row.get('verdict')}.")
        lines.append('  Suggested action:')
        lines.append(f"  {row.get('suggested_action')}")
        if row.get('trim_examples') and row.get('verdict') == 'trim':
            trim = row['trim_examples']
            lines.append(f"  Trim examples: trim 25% = {trim['trim_25_pct']} shares; trim 50% = {trim['trim_50_pct']} shares; sell all = {trim['sell_all']} shares.")
    return '\n'.join(lines)
