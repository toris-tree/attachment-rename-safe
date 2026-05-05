from scripts.pending_signal_alerts import format_grouped_holding_alert, sell_review, summarize_reason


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
