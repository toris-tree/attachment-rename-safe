from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from live.decision_types import (
    AUDIT_LOG_PATH,
    AUDIT_SCHEMA_VERSION,
    CONSENSUS_ESTIMATES_MAX_AGE_DAYS,
    EXCLUDED_SECURITY_TYPES,
    FRAMEWORK_VERSION,
    MIN_ANALYST_COVERAGE_COUNT,
    MIN_MARKET_CAP_USD,
    MIN_QUARTERS_OF_FINANCIALS,
    PRICE_MAX_AGE_TRADING_DAYS,
    QUARTERLY_FILING_MAX_AGE_DAYS_AFTER_QE,
    Confidence,
    DataReadinessResult,
    DataStatus,
    EvidenceField,
    FieldStatus,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
AUDIT_LOG_FILE = PROJECT_ROOT / 'logs' / 'msa_audit.jsonl'

BLOCKING_FIELDS: dict[str, str] = {
    'ticker_resolved': 'Ticker must resolve to exactly one exchange-listed security',
    'price_as_of': 'Price data must be within staleness threshold',
    'latest_filing_date': 'Most recent quarterly filing must be within 90 days of quarter end',
    'quarters_of_financials': f'Minimum {MIN_QUARTERS_OF_FINANCIALS} quarters of reported financials required',
    'market_cap_usd': f'Market cap must be above ${MIN_MARKET_CAP_USD:,}',
    'analyst_coverage_count': f'Minimum {MIN_ANALYST_COVERAGE_COUNT} sell-side analyst estimates required',
    'security_type': 'Security type must not be in EXCLUDED_SECURITY_TYPES',
    'security_identity_confirmed': 'Security identity must be confirmed for scoring',
}

NONBLOCKING_FIELDS: dict[str, str] = {
    'nrr_disclosed': 'Net revenue retention — not disclosed by all companies',
    'asp_trend': 'Average selling price trend — not available for all business models',
    'short_interest': 'Short interest — optional for CYCLE mode',
    'peer_set_complete': 'Peer set completeness is optional in v1',
    'consensus_estimates': 'Consensus estimates are optional but affect confidence',
    'sector_specific_metric': 'Sector-specific optional metric',
}

HARD_DISQUALIFIER_FLAGS: dict[str, str] = {
    'going_concern_flag': 'Going-concern language in auditor report within trailing 12 months',
    'sec_investigation_flag': 'Active confirmed SEC or DOJ investigation',
    'restatement_flag': 'Revenue restatement within trailing 24 months',
    'auditor_change_flag': 'Auditor change within trailing 12 months without documented benign reason',
    'vendor_conflict_critical': 'Data vendor conflict on a blocking field',
}


def assess_data_readiness(context: dict[str, Any]) -> DataReadinessResult:
    reason_codes: list[str] = []
    blocking_fields_failed: list[str] = []
    nonblocking_missing: list[str] = []
    now = datetime.now(tz=timezone.utc)

    ticker_raw = str(context.get('ticker') or '').strip().upper()
    ticker_matches_raw = context.get('ticker_matches')
    ticker_matches = ticker_matches_raw if isinstance(ticker_matches_raw, list) else ([ticker_raw] if ticker_raw else [])

    if not ticker_raw:
        result = DataReadinessResult(
            status=DataStatus.INSUFFICIENT_DATA,
            allow_scoring=False,
            confidence_cap=None,
            reason_codes=['UNRECOGNIZED_TICKER'],
            blocking_fields=['ticker_resolved'],
            data_as_of=None,
            valid_until=None,
        )
        _append_audit_log(context, result, now)
        return result

    if len(ticker_matches) > 1:
        result = DataReadinessResult(
            status=DataStatus.NEEDS_CLARIFICATION,
            allow_scoring=False,
            confidence_cap=None,
            reason_codes=['AMBIGUOUS_TICKER'],
            blocking_fields=['ticker_resolved'],
            data_as_of=None,
            valid_until=None,
        )
        _append_audit_log(context, result, now)
        return result

    if len(ticker_matches) == 0:
        result = DataReadinessResult(
            status=DataStatus.INSUFFICIENT_DATA,
            allow_scoring=False,
            confidence_cap=None,
            reason_codes=['UNRECOGNIZED_TICKER'],
            blocking_fields=['ticker_resolved'],
            data_as_of=None,
            valid_until=None,
        )
        _append_audit_log(context, result, now)
        return result

    security_type = str(_field_value(context.get('security_type')) or '').strip().upper()
    if security_type in EXCLUDED_SECURITY_TYPES:
        result = DataReadinessResult(
            status=DataStatus.INSUFFICIENT_DATA,
            allow_scoring=False,
            confidence_cap=None,
            reason_codes=['OUT_OF_SCOPE_SECURITY'],
            blocking_fields=['security_type'],
            data_as_of=None,
            valid_until=None,
        )
        _append_audit_log(context, result, now)
        return result

    for flag_key in HARD_DISQUALIFIER_FLAGS:
        if _field_value(context.get(flag_key)) is True:
            result = DataReadinessResult(
                status=DataStatus.HUMAN_REVIEW,
                allow_scoring=False,
                confidence_cap=None,
                reason_codes=['CONFLICTED_BLOCKING_FIELD' if flag_key == 'vendor_conflict_critical' else 'MISSING_BLOCKING_FIELD'],
                blocking_fields=[flag_key],
                data_as_of=None,
                valid_until=None,
            )
            _append_audit_log(context, result, now)
            return result

    price_as_of_raw = context.get('price_as_of')
    price_as_of = _parse_dt(_field_value(price_as_of_raw))
    if _field_missing(price_as_of_raw) or price_as_of is None or _trading_days_between(price_as_of, now) > PRICE_MAX_AGE_TRADING_DAYS:
        reason_codes.append('STALE_PRICE')
        blocking_fields_failed.append('price_as_of')

    latest_filing_raw = context.get('latest_filing_date')
    fiscal_quarter_end_raw = context.get('fiscal_quarter_end')
    latest_filing_date = _parse_dt(_field_value(latest_filing_raw))
    fiscal_quarter_end = _parse_dt(_field_value(fiscal_quarter_end_raw))
    if _field_missing(latest_filing_raw) or _field_missing(fiscal_quarter_end_raw) or latest_filing_date is None or fiscal_quarter_end is None:
        reason_codes.append('STALE_FILING')
        blocking_fields_failed.append('latest_filing_date')
    else:
        if (latest_filing_date - fiscal_quarter_end).days > QUARTERLY_FILING_MAX_AGE_DAYS_AFTER_QE:
            reason_codes.append('STALE_FILING')
            blocking_fields_failed.append('latest_filing_date')

    fundamentals_raw = context.get('fundamentals_as_of')
    fundamentals_as_of = _parse_dt(_field_value(fundamentals_raw))
    if _field_missing(fundamentals_raw) or fundamentals_as_of is None:
        reason_codes.append('STALE_FUNDAMENTALS')
        blocking_fields_failed.append('fundamentals_as_of')
    elif latest_filing_date is not None and fundamentals_as_of < latest_filing_date:
        reason_codes.append('STALE_FUNDAMENTALS')
        blocking_fields_failed.append('fundamentals_as_of')

    quarters_raw = context.get('quarters_of_financials')
    quarters = _as_int(_field_value(quarters_raw))
    if _field_missing(quarters_raw) or quarters is None or quarters < MIN_QUARTERS_OF_FINANCIALS:
        reason_codes.append('MISSING_BLOCKING_FIELD')
        blocking_fields_failed.append('quarters_of_financials')

    market_cap_raw = context.get('market_cap_usd')
    market_cap = _as_float(_field_value(market_cap_raw))
    if _field_missing(market_cap_raw) or market_cap is None or market_cap < MIN_MARKET_CAP_USD:
        reason_codes.append('MISSING_BLOCKING_FIELD')
        blocking_fields_failed.append('market_cap_usd')

    analyst_count_raw = context.get('analyst_coverage_count')
    analyst_count = _as_int(_field_value(analyst_count_raw))
    if _field_missing(analyst_count_raw) or analyst_count is None or analyst_count < MIN_ANALYST_COVERAGE_COUNT:
        reason_codes.append('INSUFFICIENT_ANALYST_COVERAGE')
        blocking_fields_failed.append('analyst_coverage_count')

    identity_raw = context.get('security_identity_confirmed')
    identity_confirmed = _field_value(identity_raw)
    if identity_confirmed is None:
        identity_confirmed = bool(_field_value(context.get('isin')) or _field_value(context.get('cusip')) or ticker_raw)
    if _field_missing(identity_raw) or not identity_confirmed:
        reason_codes.append('MISSING_BLOCKING_FIELD')
        blocking_fields_failed.append('security_identity_confirmed')

    if blocking_fields_failed:
        result = DataReadinessResult(
            status=DataStatus.INSUFFICIENT_DATA,
            allow_scoring=False,
            confidence_cap=None,
            reason_codes=_dedupe(reason_codes),
            blocking_fields=_dedupe(blocking_fields_failed),
            data_as_of=None,
            valid_until=None,
        )
        _append_audit_log(context, result, now)
        return result

    confidence_cap: Confidence | None = None
    estimates_raw = context.get('consensus_estimates_as_of')
    estimates_as_of = _parse_dt(_field_value(estimates_raw))
    if _field_missing(estimates_raw) or estimates_as_of is None:
        reason_codes.append('MISSING_NONBLOCKING_FIELD')
        nonblocking_missing.append('consensus_estimates')
    elif (now - estimates_as_of).days > CONSENSUS_ESTIMATES_MAX_AGE_DAYS:
        reason_codes.append('STALE_ESTIMATES')
        nonblocking_missing.append('consensus_estimates')

    for field_key in ('nrr_disclosed', 'asp_trend', 'short_interest', 'peer_set_complete'):
        value = context.get(field_key)
        if _field_missing(value) or _field_value(value) is None:
            reason_codes.append('MISSING_NONBLOCKING_FIELD')
            nonblocking_missing.append(field_key)

    if len(nonblocking_missing) >= 3:
        confidence_cap = Confidence.LOW
    elif nonblocking_missing:
        confidence_cap = Confidence.MEDIUM

    data_as_of = _oldest_of(price_as_of, latest_filing_date, fundamentals_as_of, estimates_as_of)
    next_filing_expected = _parse_dt(_field_value(context.get('next_expected_filing_date')))
    valid_until_candidates = [now + timedelta(days=14)]
    if next_filing_expected is not None:
        valid_until_candidates.append(next_filing_expected - timedelta(days=2))
    valid_until = min(valid_until_candidates)

    result = DataReadinessResult(
        status=DataStatus.VALID,
        allow_scoring=True,
        confidence_cap=confidence_cap,
        reason_codes=_dedupe(reason_codes),
        blocking_fields=[],
        data_as_of=data_as_of,
        valid_until=valid_until,
    )
    _append_audit_log(context, result, now)
    return result


def _append_audit_log(context: dict[str, Any], result: DataReadinessResult, now: datetime) -> None:
    row = {
        'schema_version': AUDIT_SCHEMA_VERSION,
        'event_type': 'data_readiness_assessed',
        'framework_version': FRAMEWORK_VERSION,
        'timestamp': now.isoformat(),
        'ticker': context.get('ticker', 'UNKNOWN'),
        'input_snapshot': _safe_snapshot(context),
        'status': result.status.value,
        'allow_scoring': result.allow_scoring,
        'confidence_cap': result.confidence_cap.value if result.confidence_cap else None,
        'reason_codes': result.reason_codes,
        'blocking_fields': result.blocking_fields,
        'data_as_of': result.data_as_of.isoformat() if result.data_as_of else None,
        'valid_until': result.valid_until.isoformat() if result.valid_until else None,
    }
    try:
        AUDIT_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with AUDIT_LOG_FILE.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(row) + '\n')
    except Exception:
        pass


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        text = str(value).replace('Z', '+00:00')
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


_MARKET_CLOSE_UTC_HOUR = 21  # ~4–5 PM ET; covers both EDT (UTC-4) and EST (UTC-5)


def _trading_days_between(dt_from: datetime, dt_to: datetime) -> int:
    """Count Mon–Fri days between dt_from and dt_to, excluding incomplete sessions.

    A session is only counted if market close (~21:00 UTC) has already passed for
    that day.  This prevents false-positive staleness during late-night UTC hours
    (which are still the same trading day in US Eastern time) and over holiday
    weekends where UTC rolls past midnight before the next US trading day opens.
    Note: US market holidays are not excluded — they are counted as trading days
    by the calendar logic, which is an acceptable approximation for the 1-day
    threshold used by PRICE_MAX_AGE_TRADING_DAYS.
    """
    # Treat dt_to as yesterday if today's session has not yet closed.
    effective_to = dt_to if dt_to.hour >= _MARKET_CLOSE_UTC_HOUR else dt_to - timedelta(days=1)
    delta = (effective_to.date() - dt_from.date()).days
    if delta <= 0:
        return 0
    weeks, remainder = divmod(delta, 7)
    trading_days = weeks * 5
    for i in range(1, remainder + 1):
        if (dt_from.weekday() + i) % 7 < 5:
            trading_days += 1
    return trading_days


def _oldest_of(*dts: datetime | None) -> datetime | None:
    valid = [dt for dt in dts if dt is not None]
    return min(valid) if valid else None


def _safe_snapshot(context: dict[str, Any]) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    for key, value in context.items():
        if isinstance(value, EvidenceField):
            safe[key] = {
                'value': value.value.isoformat() if isinstance(value.value, datetime) else value.value,
                'as_of': value.as_of.isoformat() if isinstance(value.as_of, datetime) else value.as_of,
                'source': value.source,
                'status': value.status.value,
            }
        elif isinstance(value, datetime):
            safe[key] = value.isoformat()
        elif isinstance(value, (str, int, float, bool, list, dict)) or value is None:
            safe[key] = value
        else:
            safe[key] = str(value)
    return safe


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except Exception:
        return None


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except Exception:
        return None


def _dedupe(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _field_value(value: Any) -> Any:
    return value.value if isinstance(value, EvidenceField) else value


def _field_missing(value: Any) -> bool:
    return isinstance(value, EvidenceField) and value.status in {FieldStatus.MISSING, FieldStatus.STALE, FieldStatus.CONFLICTED}
