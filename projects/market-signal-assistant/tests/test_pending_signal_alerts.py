from datetime import datetime
from zoneinfo import ZoneInfo

from scripts.pending_signal_alerts import (
    canonical_signal_state,
    format_grouped_holding_alert,
    is_regular_market_hours,
    latest_sentinel_review,
    material_event_review,
    notice_status,
    record_notice_observation,
    sell_review,
    summarize_reason,
)


def test_data_unavailable_takes_priority_over_blocked_copy():
    row = {
        'symbol': 'NVDA',
        'final_state': 'DATA_BLOCKED',
        'regime_state': 'RISK_ON',
        'execution_state': 'ENTRY_BLOCKED',
        'state_vector': {
            'signal_state': 'DATA_BLOCKED',
            'final_state': 'DATA_BLOCKED',
            'data_health': 'STALE',
            'regime_state': 'RISK_ON',
            'execution_state': 'ENTRY_BLOCKED',
            'contexts': {'price': {'trend_state': 'BULLISH'}},
        },
    }

    review = sell_review(row)

    assert review['status'] == 'DATA_UNAVAILABLE'
    assert review['signal_state'] == 'DATA_BLOCKED'
    assert review['reasons'] == ['market data is stale or unavailable']
    assert summarize_reason(review['reasons']) == 'Market data is stale or unavailable.'


def test_data_unavailable_group_context_does_not_say_signals_weakening():
    msg = format_grouped_holding_alert([
        {
            'symbol': 'NVDA',
            'status': 'DATA_UNAVAILABLE',
            'signal_state': 'DATA_BLOCKED',
            'final_state': 'DATA_BLOCKED',
            'regime': 'RISK_ON',
            'execution': 'ENTRY_BLOCKED',
            'reasons': ['market data is stale or unavailable'],
        }
    ])

    assert 'DATA_UNAVAILABLE:' in msg
    assert '- NVDA: Market data is stale or unavailable.' in msg
    assert 'Market data is stale or unavailable in RISK_ON; no action suggested.' in msg
    assert 'Signals weakening in RISK_ON' not in msg
    assert 'Signal is blocked by hard risk checks' not in msg


def test_many_data_unavailable_rows_are_collapsed():
    msg = format_grouped_holding_alert([
        {
            'symbol': sym,
            'status': 'DATA_UNAVAILABLE',
            'signal_state': 'DATA_BLOCKED',
            'final_state': 'DATA_BLOCKED',
            'regime': 'RISK_ON',
            'execution': 'ENTRY_BLOCKED',
            'reasons': ['market data is stale or unavailable'],
        }
        for sym in ['AMZN', 'C', 'GOOGL', 'NVDA']
    ])

    assert '- 4 holdings affected (AMZN, C, GOOGL, NVDA): Market data is stale or unavailable.' in msg
    assert '- AMZN: Market data is stale or unavailable.' not in msg


def test_data_incomplete_alert_names_required_input_gap():
    review = sell_review({
        'symbol': 'TSLA',
        'final_state': 'TRIGGERED',
        'regime_state': 'RISK_ON',
        'execution_state': 'NOT_ASSESSED',
        'state_vector': {
            'signal_state': 'WATCHLIST',
            'final_state': 'TRIGGERED',
            'data_health': 'OK',
            'data_gaps': ['missing_bid_ask'],
            'regime_state': 'RISK_ON',
            'execution_state': 'NOT_ASSESSED',
            'contexts': {'price': {'trend_state': 'BULLISH'}},
        },
    })

    assert review['status'] == 'DATA_INCOMPLETE'
    assert review['signal_state'] == 'DATA_INCOMPLETE'
    assert review['reasons'] == ['required signal input missing: missing_bid_ask']
    assert summarize_reason(review['reasons']) == 'Required signal input missing: missing_bid_ask.'

    msg = format_grouped_holding_alert([review])
    assert 'DATA_INCOMPLETE:' in msg
    assert 'MSA should not be treated as reliable until the source gap is fixed.' in msg


def test_regular_market_hours_gate():
    tz = ZoneInfo('America/New_York')
    assert is_regular_market_hours(datetime(2026, 5, 5, 9, 30, tzinfo=tz)) is True
    assert is_regular_market_hours(datetime(2026, 5, 5, 16, 0, tzinfo=tz)) is False
    assert is_regular_market_hours(datetime(2026, 5, 9, 10, 0, tzinfo=tz)) is False


def test_off_hours_news_alone_does_not_create_material_event():
    review = material_event_review({
        'symbol': 'NVDA',
        'observed_at': '2026-05-05T12:00:00Z',
        'final_state': 'DATA_BLOCKED',
        'regime_state': 'RISK_ON',
        'execution_state': 'ENTRY_BLOCKED',
        'state_vector': {
            'regime_state': 'RISK_ON',
            'execution_state': 'ENTRY_BLOCKED',
            'contexts': {
                'event': {'blockers': []},
                'news': {
                    'binary_event_risk': True,
                    'event_terms': ['earnings'],
                    'headlines': [{'title': 'Analysts raise price target after strong earnings'}],
                },
            },
        },
    })

    assert review is None


def test_sec_official_event_creates_material_event():
    review = material_event_review({
        'symbol': 'NVDA',
        'observed_at': '2026-05-05T12:00:00Z',
        'final_state': 'DATA_BLOCKED',
        'regime_state': 'RISK_ON',
        'execution_state': 'ENTRY_BLOCKED',
        'state_vector': {
            'regime_state': 'RISK_ON',
            'execution_state': 'ENTRY_BLOCKED',
            'contexts': {
                'event': {'blockers': [], 'sec': {'event_flags': ['offering']}},
                'news': {'binary_event_risk': False, 'headlines': [{'title': 'Company announces offering'}]},
            },
        },
    })

    assert review is not None
    assert review['status'] == 'MATERIAL_EVENT'
    assert review['signal_state'] == 'MATERIAL_EVENT'
    assert review['reasons'] == ['SEC/material filing risk: offering']
    assert review['direction_icon'] == '🔴'
    assert review['direction_label'] == 'likely negative'


def test_material_event_group_context():
    msg = format_grouped_holding_alert([
        {
            'symbol': 'NVDA',
            'status': 'MATERIAL_EVENT',
            'signal_state': 'MATERIAL_EVENT',
            'final_state': 'DATA_BLOCKED',
            'regime': 'RISK_ON',
            'execution': 'ENTRY_BLOCKED',
            'reasons': ['material news/event risk detected: earnings'],
            'direction_icon': '🔴',
            'direction_label': 'likely negative',
        }
    ])

    assert 'MATERIAL_EVENT:' in msg
    assert '- NVDA: 🔴 likely negative — Material news/event risk detected: earnings.' in msg
    assert 'Material event/news risk detected in RISK_ON; review manually. No trade was placed.' in msg


def test_latest_sentinel_review_escalates_gated_findings(tmp_path, monkeypatch):
    import json
    import scripts.pending_signal_alerts as alerts

    reports = tmp_path / 'reports'
    reports.mkdir()
    (reports / 'cycle-1.json').write_text(json.dumps({
        'ts': 1,
        'findings': ['tests_failed'],
        'metrics': {'final_states': {'WATCH': 8, 'TRIGGERED': 3}},
    }), encoding='utf-8')
    monkeypatch.setattr(alerts, 'SENTINEL_REPORTS', reports)
    monkeypatch.setattr(alerts, 'ROOT', tmp_path)

    state = {'notices': {}}
    msg = latest_sentinel_review(state, mark=True)

    assert 'Sentinel needs review' in msg
    assert 'tests_failed' in msg
    assert state['notices']


def test_confirmed_maps_to_confirmed_signal_state():
    row = {'final_state': 'CONFIRMED', 'state_vector': {}}
    assert canonical_signal_state(row) == 'CONFIRMED'


def test_notice_status_suppresses_same_episode_until_gap_passes():
    state = {'notices': {}}

    first = notice_status(state, 'buy:BILL:ACTIONABLE', '2026-05-12T01:21:57Z', 240, episode_gap_minutes=90)
    assert first == 'notify'
    record_notice_observation(state, 'buy:BILL:ACTIONABLE', '2026-05-12T01:21:57Z', first, notified=True)

    second = notice_status(state, 'buy:BILL:ACTIONABLE', '2026-05-12T02:10:45Z', 240, episode_gap_minutes=90)
    assert second == 'same_episode'
    record_notice_observation(state, 'buy:BILL:ACTIONABLE', '2026-05-12T02:10:45Z', second, notified=False)

    third = notice_status(state, 'buy:BILL:ACTIONABLE', '2026-05-12T04:10:45Z', 240, episode_gap_minutes=90)
    assert third == 'notify'
