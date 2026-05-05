from live.data_provider_consensus import _price_provider_conflict


def test_news_provider_flaky_does_not_block_price_consensus():
    health = {
        'status': 'FLAKY',
        'providers': [
            {'provider': 'gdelt', 'status': 'FLAKY'},
            {'provider': 'yahoo_chart', 'status': 'OK'},
        ],
    }

    assert _price_provider_conflict(health, ['yahoo_chart', 'stooq']) is False


def test_flaky_price_provider_blocks_price_consensus():
    health = {
        'status': 'FLAKY',
        'providers': [
            {'provider': 'yahoo_chart', 'status': 'FLAKY'},
        ],
    }

    assert _price_provider_conflict(health, ['yahoo_chart', 'stooq']) is True
