from __future__ import annotations

import unittest
from unittest.mock import patch

from live import alert_candidates as ac


class AlertCandidatesTests(unittest.TestCase):
    def candidate_row(self, ticker: str, category: str, score: float, **overrides):
        row = {
            'ticker': ticker,
            'final_candidate_category': category,
            'final_score': score,
            'liquidity_score': 80.0,
            'suggested_entry_price': 100.0,
            'invalidation_price': 95.0,
            'target_price': 110.0,
            'reward_risk_ratio': 2.2,
            'stop_distance_pct': 5.0,
            'extension_penalty': 0.0,
            'rollover_penalty': 0.0,
            'failed_breakout_penalty': 0.0,
            'hostile_regime_flag': False,
            'confirmed_bad_liquidity_flag': False,
            'confirmed_failed_setup_flag': False,
            'speculative_momentum_flag': False,
            'suggested_watch_action': 'wait for confirmation',
            'reasons': ['market regime supportive', 'trend still constructive'],
            'cautions': [],
            'market_regime': {'market_regime_state': 'SUPPORTIVE'},
            'price': {'latest_close': 101.0, 'atr14': 4.0, 'avg_dollar_volume_20': 100_000_000},
        }
        row.update(overrides)
        return row

    def live_row(self, final_state='TRIGGERED', execution_state='CLEAN', confidence=55.0):
        return {
            'symbol': 'X',
            'final_state': final_state,
            'execution_state': execution_state,
            'confidence': confidence,
            'created_at': '2026-05-21T12:00:00Z',
            'narrative_summary': 'stub',
        }

    def run_collect(self, rows, watch=None, hold=None, radar=None, live=None, positions=None, existing_keys=None, day_count=0):
        watch = set(watch or [])
        hold = set(hold or [])
        radar = set(radar or [])
        live = live or {}
        positions = positions or {}
        existing_keys = existing_keys or set()

        def fake_eval(ticker):
            return rows[ticker]

        with patch.object(ac, '_watchlist_symbols', return_value=watch), \
             patch.object(ac, '_holding_symbols', return_value=hold), \
             patch.object(ac, '_candidate_radar_symbols', return_value=radar), \
             patch.object(ac, '_latest_live_rows', return_value=live), \
             patch.object(ac, 'evaluate_live_candidate', side_effect=fake_eval), \
             patch.object(ac, '_event_risk_summary', return_value={'flag': 'clear', 'summary': 'clear', 'imminent': False}), \
             patch.object(ac, 'load_active_positions', return_value=positions), \
             patch.object(ac, '_existing_day_keys', return_value=existing_keys), \
             patch.object(ac, '_day_selected_count', return_value=day_count):
            return ac.collect_alert_candidates(write_log=False)

    def test_candidate_radar_names_enter_pool(self):
        rows = {'PL': self.candidate_row('PL', 'GOOD_ENTRY_CANDIDATE', 82.9)}
        report = self.run_collect(rows, radar={'PL'}, live={'PL': self.live_row()})
        tickers = {r['ticker'] for r in report['all_candidates']}
        self.assertIn('PL', tickers)

    def test_watchlist_and_holdings_still_scanned(self):
        rows = {
            'FLY': self.candidate_row('FLY', 'GOOD_STOCK_WATCH_PULLBACK', 72.0),
            'BILL': self.candidate_row('BILL', 'ROLLOVER_RISK', 66.0),
        }
        report = self.run_collect(rows, watch={'FLY'}, hold={'BILL'}, live={'FLY': self.live_row(), 'BILL': self.live_row()})
        tickers = {r['ticker'] for r in report['all_candidates']}
        self.assertEqual(tickers, {'FLY', 'BILL'})

    def test_duplicate_ticker_merges_to_source_both(self):
        rows = {'FLY': self.candidate_row('FLY', 'GOOD_STOCK_WATCH_PULLBACK', 70.0)}
        report = self.run_collect(rows, watch={'FLY'}, radar={'FLY'}, live={'FLY': self.live_row(final_state='CONFIRMED')})
        candidate = next(r for r in report['all_candidates'] if r['ticker'] == 'FLY')
        self.assertEqual(candidate['source'], 'both')

    def test_actionable_requires_good_entry_candidate(self):
        rows = {'RXO': self.candidate_row('RXO', 'BREAKOUT_CONFIRMATION_PENDING', 81.0)}
        report = self.run_collect(rows, radar={'RXO'}, live={'RXO': self.live_row(final_state='CONFIRMED')})
        self.assertFalse(any(r['ticker'] == 'RXO' and r['alert_tier'] == 'ACTIONABLE_CANDIDATE' for r in report['selected']))

    def test_confirmed_clean_candidate_catches_fly_style_setup(self):
        rows = {
            'FLY': self.candidate_row('FLY', 'GOOD_STOCK_WATCH_PULLBACK', 64.9, reward_risk_ratio=2.1)
        }
        report = self.run_collect(rows, radar={'FLY'}, live={'FLY': self.live_row(final_state='CONFIRMED', execution_state='CLEAN', confidence=67.0)})
        selected = [r for r in report['selected'] if r['ticker'] == 'FLY']
        self.assertEqual(selected[0]['alert_tier'], 'CONFIRMED_CLEAN_CANDIDATE')

    def test_reward_risk_below_two_blocks_actionable(self):
        rows = {'PL': self.candidate_row('PL', 'GOOD_ENTRY_CANDIDATE', 82.9, reward_risk_ratio=1.7)}
        report = self.run_collect(rows, radar={'PL'}, live={'PL': self.live_row()})
        suppressed = next(r for r in report['suppressed'] if r['ticker'] == 'PL')
        self.assertEqual(suppressed['suppression_reason'], 'reward_risk_below_2')

    def test_missing_invalidation_blocks_actionable(self):
        rows = {'PL': self.candidate_row('PL', 'GOOD_ENTRY_CANDIDATE', 82.9, invalidation_price=None)}
        report = self.run_collect(rows, radar={'PL'}, live={'PL': self.live_row()})
        suppressed = next(r for r in report['suppressed'] if r['ticker'] == 'PL')
        self.assertEqual(suppressed['suppression_reason'], 'missing_invalidation')

    def test_rollover_only_alerts_as_owned_or_watch_warning(self):
        rows = {'BILL': self.candidate_row('BILL', 'ROLLOVER_RISK', 66.0)}
        report = self.run_collect(rows, hold={'BILL'}, live={'BILL': self.live_row()})
        selected = next(r for r in report['selected'] if r['ticker'] == 'BILL')
        self.assertEqual(selected['alert_tier'], 'HOLDING_RISK_WARNING')

    def test_max_three_per_day_cap_enforced(self):
        rows = {'PL': self.candidate_row('PL', 'GOOD_ENTRY_CANDIDATE', 82.9)}
        report = self.run_collect(rows, radar={'PL'}, live={'PL': self.live_row()}, day_count=3)
        suppressed = next(r for r in report['suppressed'] if r['ticker'] == 'PL')
        self.assertEqual(suppressed['suppression_reason'], 'max_3_per_day_cap')

    def test_max_one_immediate_alert_per_run_enforced(self):
        rows = {
            'PL': self.candidate_row('PL', 'GOOD_ENTRY_CANDIDATE', 82.9),
            'AKAM': self.candidate_row('AKAM', 'GOOD_ENTRY_CANDIDATE', 80.1),
        }
        report = self.run_collect(rows, radar={'PL', 'AKAM'}, live={'PL': self.live_row(), 'AKAM': self.live_row()})
        selected = {r['ticker'] for r in report['selected']}
        suppressed = {r['ticker']: r['suppression_reason'] for r in report['suppressed']}
        self.assertEqual(len(selected), 1)
        self.assertIn('max_1_immediate_per_run', suppressed.values())

    def test_suppressed_candidates_are_logged_when_enabled(self):
        rows = {
            'PL': self.candidate_row('PL', 'GOOD_ENTRY_CANDIDATE', 82.9),
            'AKAM': self.candidate_row('AKAM', 'GOOD_ENTRY_CANDIDATE', 80.1),
        }
        logged = []
        def fake_eval(ticker):
            return rows[ticker]
        with patch.object(ac, '_watchlist_symbols', return_value=set()), \
             patch.object(ac, '_holding_symbols', return_value=set()), \
             patch.object(ac, '_candidate_radar_symbols', return_value={'PL', 'AKAM'}), \
             patch.object(ac, '_latest_live_rows', return_value={'PL': self.live_row(), 'AKAM': self.live_row()}), \
             patch.object(ac, 'evaluate_live_candidate', side_effect=fake_eval), \
             patch.object(ac, '_event_risk_summary', return_value={'flag': 'clear', 'summary': 'clear', 'imminent': False}), \
             patch.object(ac, 'load_active_positions', return_value={}), \
             patch.object(ac, '_existing_day_keys', return_value=set()), \
             patch.object(ac, '_day_selected_count', return_value=0), \
             patch.object(ac, '_append_jsonl', side_effect=lambda path, row: logged.append(row)):
            ac.collect_alert_candidates(write_log=True)
        self.assertEqual(len(logged), 2)
        self.assertTrue(any(r['suppression_reason'] == 'max_1_immediate_per_run' for r in logged))

    def test_candidate_quality_final_score_is_primary_display_score(self):
        rows = {'PL': self.candidate_row('PL', 'GOOD_ENTRY_CANDIDATE', 82.9)}
        report = self.run_collect(rows, radar={'PL'}, live={'PL': self.live_row(confidence=55.0)})
        selected = next(r for r in report['selected'] if r['ticker'] == 'PL')
        self.assertEqual(selected['candidate_quality_score'], 82.9)
        self.assertEqual(selected['final_score'], 82.9)
        self.assertEqual(selected['old_live_score'], 55.0)

    def test_no_real_notification_is_sent_in_dry_run(self):
        rows = {'PL': self.candidate_row('PL', 'GOOD_ENTRY_CANDIDATE', 82.9)}
        report = self.run_collect(rows, radar={'PL'}, live={'PL': self.live_row()})
        selected = next(r for r in report['selected'] if r['ticker'] == 'PL')
        self.assertFalse(selected['alert_sent'])


if __name__ == '__main__':
    unittest.main()
