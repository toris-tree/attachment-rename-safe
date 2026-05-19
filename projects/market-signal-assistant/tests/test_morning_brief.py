import unittest
from unittest.mock import patch

from live.morning_brief import build_morning_brief


class MorningBriefTests(unittest.TestCase):
    def row(self, ticker, category, score, **overrides):
        row = {
            'ticker': ticker,
            'final_candidate_category': category,
            'final_score': score,
            'suggested_watch_action': 'review',
            'suggested_entry_price': 100.0,
            'invalidation_price': 95.0,
            'target_price': 120.0,
            'reward_risk_ratio': 2.0,
            'reasons': ['market regime supportive'],
            'cautions': [],
            'price': {'latest_close': 101.0},
            'speculative_momentum_flag': False,
            'classification_reason_codes': [],
        }
        row.update(overrides)
        return row

    @patch('live.morning_brief.holding_symbols', return_value=[])
    @patch('live.morning_brief.watchlist_symbols', return_value=[])
    def test_actionable_watch_remains_good_entry_only(self, _watchlist, _holdings):
        rows = [
            self.row('AAPL', 'GOOD_ENTRY_CANDIDATE', 88.2, reward_risk_ratio=2.4),
            self.row('MSFT', 'BREAKOUT_CONFIRMATION_PENDING', 95.0),
            self.row('IONQ', 'SPECULATIVE_MOMENTUM_HIGH_RISK', 97.0, speculative_momentum_flag=True),
        ]
        brief = build_morning_brief(rows)
        self.assertEqual(brief['all_actionable_watch_names'], ['AAPL'])
        self.assertEqual(brief['morning_summary']['actionable_count'], 1)

    @patch('live.morning_brief.holding_symbols', return_value=[])
    @patch('live.morning_brief.watchlist_symbols', return_value=[])
    def test_actionable_ranking_uses_score_then_reward_risk_then_distance(self, _watchlist, _holdings):
        rows = [
            self.row('AAA', 'GOOD_ENTRY_CANDIDATE', 90.0, reward_risk_ratio=2.0, price={'latest_close': 108.0}),
            self.row('BBB', 'GOOD_ENTRY_CANDIDATE', 90.0, reward_risk_ratio=3.0, price={'latest_close': 110.0}),
            self.row('CCC', 'GOOD_ENTRY_CANDIDATE', 89.0, reward_risk_ratio=5.0),
            self.row('DDD', 'GOOD_ENTRY_CANDIDATE', 90.0, reward_risk_ratio=3.0, price={'latest_close': 101.0}),
        ]
        brief = build_morning_brief(rows)
        self.assertEqual(brief['all_actionable_watch_names'], ['DDD', 'BBB', 'AAA'])

    @patch('live.morning_brief.holding_symbols', return_value=['QQQ'])
    @patch('live.morning_brief.watchlist_symbols', return_value=['SPY', 'PL'])
    def test_watch_wait_category_priority_and_watchlist_preference(self, _watchlist, _holdings):
        rows = [
            self.row('NVDA', 'GREAT_STOCK_BAD_ENTRY', 95.0, reward_risk_ratio=4.0),
            self.row('PL', 'HOSTILE_REGIME_REVIEW', 70.0),
            self.row('SPY', 'GREAT_STOCK_BAD_ENTRY', 60.0),
            self.row('QQQ', 'BREAKOUT_CONFIRMATION_PENDING', 55.0),
            self.row('AMD', 'GOOD_STOCK_WATCH_PULLBACK', 92.0),
            self.row('META', 'QUALITY_UNKNOWN_MOMENTUM_OK', 91.0),
            self.row('IONQ', 'SPECULATIVE_MOMENTUM_HIGH_RISK', 93.0),
        ]
        brief = build_morning_brief(rows)
        self.assertEqual(
            brief['top_watch_wait_names'],
            ['QQQ', 'SPY', 'PL', 'AMD', 'META'],
        )
        self.assertEqual(brief['watch_wait'][0]['priority_tag'], 'NORMAL WATCH')
        self.assertEqual(brief['watch_wait'][2]['priority_tag'], 'LOW PRIORITY WATCH')

    @patch('live.morning_brief.holding_symbols', return_value=['RKLB'])
    @patch('live.morning_brief.watchlist_symbols', return_value=['PL'])
    def test_avoid_suppresses_noisy_low_priority_names(self, _watchlist, _holdings):
        rows = [
            self.row('RKLB', 'MOMENTUM_EXTENDED_DO_NOT_CHASE', 42.0),
            self.row('PL', 'BAD_LIQUIDITY_AVOID', 40.0, primary_avoid_reason='BAD_LIQUIDITY'),
            self.row('AAPL', 'ROLLOVER_RISK', 30.0),
            self.row('SMALL', 'ROLLOVER_RISK', 20.0),
            self.row('SEVR', 'FAILED_BREAKOUT_AVOID', 10.0, classification_reason_codes=['CONFIRMED_FAILED_BREAKOUT']),
            self.row('HIGH', 'ROLLOVER_RISK', 70.0),
        ]
        brief = build_morning_brief(rows)
        self.assertIn('RKLB — MOMENTUM_EXTENDED_DO_NOT_CHASE', brief['do_not_chase_warnings'])
        self.assertIn('PL — BAD_LIQUIDITY_AVOID', brief['do_not_chase_warnings'])
        self.assertIn('AAPL — ROLLOVER_RISK', brief['do_not_chase_warnings'])
        self.assertIn('SEVR — FAILED_BREAKOUT_AVOID', brief['do_not_chase_warnings'])
        self.assertIn('HIGH — ROLLOVER_RISK', brief['do_not_chase_warnings'])
        self.assertNotIn('SMALL — ROLLOVER_RISK', brief['do_not_chase_warnings'])
        self.assertTrue(all(item['priority_tag'] == 'AVOID WARNING' for item in brief['do_not_chase']))

    @patch('live.morning_brief.holding_symbols', return_value=[])
    @patch('live.morning_brief.watchlist_symbols', return_value=[])
    def test_max_section_limits(self, _watchlist, _holdings):
        rows = [self.row(f'A{i}', 'GOOD_ENTRY_CANDIDATE', 90 - i) for i in range(5)]
        rows += [self.row(f'W{i}', 'GOOD_STOCK_WATCH_PULLBACK', 80 - i) for i in range(8)]
        rows += [self.row(f'Z{i}', 'ROLLOVER_RISK', 70 - i) for i in range(8)]
        brief = build_morning_brief(rows)
        self.assertEqual(len(brief['actionable_watch']), 3)
        self.assertEqual(len(brief['watch_wait']), 5)
        self.assertEqual(len(brief['do_not_chase']), 5)


if __name__ == '__main__':
    unittest.main()
