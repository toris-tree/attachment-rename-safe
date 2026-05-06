from __future__ import annotations

from live.data_provider_consensus import _price_provider_conflict
from live.price_context import compute_price_context
import live.price_context as pricectx


def test_price_context_blocks_without_provider_data(monkeypatch):
    monkeypatch.setattr(pricectx, 'fetch_candles', lambda symbol, timeframe='1d', limit=80: [])

    ctx = compute_price_context('MSFT').to_dict()

    assert ctx['has_data'] is False
    assert ctx['trend_state'] == 'NO_DATA'
    assert ctx['volume_state'] == 'NO_DATA'
    assert ctx['blockers'] == ['no_candles']


def test_news_provider_flakiness_does_not_block_price_consensus():
    health = {
        'providers': [
            {'provider': 'gdelt', 'status': 'FLAKY'},
            {'provider': 'yahoo_chart', 'status': 'OK'},
        ]
    }

    assert _price_provider_conflict(health, ['yahoo_chart', 'stooq']) is False


def test_price_provider_flakiness_blocks_price_consensus():
    health = {'providers': [{'provider': 'yahoo_chart', 'status': 'FLAKY'}]}

    assert _price_provider_conflict(health, ['yahoo_chart', 'stooq']) is True
