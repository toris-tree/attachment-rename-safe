from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from live import holdings_analysis as ha
from live import holdings_state as hs


class HoldingsAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.events = self.root / 'runtime/local/msa-holdings/holdings_events.jsonl'
        self.snapshot = self.root / 'runtime/local/msa-holdings/holdings_snapshot.json'
        self.legacy = self.root / 'holdings/holdings.json'
        self.legacy.parent.mkdir(parents=True, exist_ok=True)
        self.legacy.write_text(json.dumps({'holdings': []}))

    def tearDown(self):
        self.tmp.cleanup()

    def candidate_row(self, ticker='PL', latest=50.0, prev=48.0, invalidation=45.0, target=60.0, category='GOOD_ENTRY_CANDIDATE', extension_penalty=0.0):
        daily_change = (latest - prev) if latest is not None and prev is not None else None
        daily_change_pct = (((latest / prev) - 1.0) * 100.0) if latest is not None and prev not in (None, 0) else None
        return {
            'ticker': ticker,
            'final_score': 82.3,
            'final_candidate_category': category,
            'reward_risk_ratio': 2.0,
            'extension_penalty': extension_penalty,
            'rollover_penalty': 0.0,
            'failed_breakout_penalty': 0.0,
            'speculative_momentum_flag': False,
            'price': {
                'latest_close': latest,
                'prev_close': prev,
                'daily_change': daily_change,
                'daily_change_pct': daily_change_pct,
                'atr14': 2.0,
                'avg_dollar_volume_20': 100_000_000,
            },
            'invalidation_price': invalidation,
            'target_price': target,
        }

    def refresh_snapshot(self):
        with patch.object(hs, 'HOLDINGS_EVENTS_PATH', self.events), \
             patch.object(hs, 'HOLDINGS_SNAPSHOT_PATH', self.snapshot), \
             patch.object(hs, 'LEGACY_HOLDINGS_PATH', self.legacy):
            return hs.refresh_holdings_snapshot()

    def upsert(self, ticker='PL', shares=100, avg_cost=40.0):
        with patch.object(hs, 'HOLDINGS_EVENTS_PATH', self.events), \
             patch.object(hs, 'HOLDINGS_SNAPSHOT_PATH', self.snapshot), \
             patch.object(hs, 'LEGACY_HOLDINGS_PATH', self.legacy):
            return hs.holdings_upsert(ticker, shares, avg_cost, purchase_date='2026-05-21', account='taxable', notes='test')

    def test_holdings_upsert_creates_append_only_event(self):
        self.upsert('PL', 100, 40.0)
        lines = self.events.read_text().strip().splitlines()
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row['event'], 'holdings_upsert')
        self.assertEqual(row['ticker'], 'PL')

    def test_holdings_snapshot_updates_current_state(self):
        self.upsert('PL', 100, 40.0)
        snapshot = json.loads(self.snapshot.read_text())
        row = next(r for r in snapshot['holdings'] if r['ticker'] == 'PL')
        self.assertEqual(row['status'], 'active')
        self.assertEqual(row['shares'], 100.0)
        self.assertEqual(row['avg_cost'], 40.0)

    def test_market_value_calculation(self):
        holding = {'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0}
        with patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row(latest=50.0)):
            row = ha.analyze_tracked_holding('PL', holding)
        self.assertEqual(row['market_value'], 5000.0)

    def test_unrealized_pnl_calculation(self):
        holding = {'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0}
        with patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row(latest=50.0)):
            row = ha.analyze_tracked_holding('PL', holding)
        self.assertEqual(row['unrealized_pnl_dollars'], 1000.0)
        self.assertEqual(round(row['unrealized_pnl_pct'], 2), 25.0)

    def test_dollar_risk_to_invalidation_calculation(self):
        holding = {'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0}
        with patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row(latest=50.0, invalidation=45.0)):
            row = ha.analyze_tracked_holding('PL', holding)
        self.assertEqual(row['dollar_risk_to_invalidation'], 500.0)

    def test_portfolio_weight_calculation(self):
        snapshot = {'updated_at': 'x', 'holdings': [
            {'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0, 'status': 'active'},
            {'ticker': 'AMZN', 'shares': 10, 'avg_cost': 200.0, 'status': 'active'},
        ]}
        rows = {
            'PL': self.candidate_row('PL', latest=50.0),
            'AMZN': self.candidate_row('AMZN', latest=250.0),
        }
        with patch.object(ha, 'load_holdings_snapshot', return_value=snapshot), \
             patch.object(ha, 'evaluate_live_candidate', side_effect=lambda t: rows[t]):
            report = ha.build_holdings_summary()
        pl = next(r for r in report['holdings'] if r['ticker'] == 'PL')
        self.assertAlmostEqual(round(pl['position_weight_pct'], 2), 66.67)

    def test_single_holding_100_pct_gets_context_limited(self):
        snapshot = {'updated_at': 'x', 'holdings': [
            {'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0, 'status': 'active'},
        ]}
        with patch.object(ha, 'load_holdings_snapshot', return_value=snapshot), \
             patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row('PL', latest=50.0)):
            report = ha.build_holdings_summary()
            text = ha.format_holdings_summary_brief(report)
        pl = report['holdings'][0]
        self.assertTrue(pl['exposure_context_limited'])
        self.assertEqual(pl['risk_label'], 'CONTEXT_LIMITED')
        self.assertIn('Concentration context is limited because only 1 holding(s) have shares/cost entered.', report['portfolio']['concentration_flags'][0])
        self.assertIn('Exposure context is limited. Add shares/avg cost for more holdings to make position weights and concentration warnings reliable.', text)
        self.assertIn('position weight: +100.00% of tracked holdings entered so far', text)

    def test_three_holdings_use_normal_exposure_labels(self):
        snapshot = {'updated_at': 'x', 'holdings': [
            {'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0, 'status': 'active'},
            {'ticker': 'BILL', 'shares': 5, 'avg_cost': 40.0, 'status': 'active'},
            {'ticker': 'KO', 'shares': 10, 'avg_cost': 70.0, 'status': 'active'},
        ]}
        rows = {
            'PL': self.candidate_row('PL', latest=50.0),
            'BILL': self.candidate_row('BILL', latest=10.0),
            'KO': self.candidate_row('KO', latest=80.0),
        }
        with patch.object(ha, 'load_holdings_snapshot', return_value=snapshot), \
             patch.object(ha, 'evaluate_live_candidate', side_effect=lambda t: rows[t]):
            report = ha.build_holdings_summary()
        by_ticker = {r['ticker']: r for r in report['holdings']}
        self.assertFalse(report['portfolio']['exposure_context_limited'])
        self.assertEqual(by_ticker['PL']['risk_label'], 'OVERSIZED_POSITION')
        self.assertEqual(by_ticker['BILL']['risk_label'], 'SMALL_POSITION')
        self.assertEqual(by_ticker['KO']['risk_label'], 'ELEVATED_POSITION')

    def test_missing_shares_or_price_falls_back_cleanly(self):
        snapshot = {'updated_at': 'x', 'holdings': [{'ticker': 'PL', 'shares': None, 'avg_cost': None, 'status': 'active'}]}
        row = self.candidate_row('PL', latest=None)
        row['price']['latest_close'] = None
        with patch.object(ha, 'load_holdings_snapshot', return_value=snapshot), \
             patch.object(ha, 'evaluate_live_candidate', return_value=row):
            report = ha.build_holdings_summary()
        pl = report['holdings'][0]
        self.assertIsNone(pl['market_value'])
        self.assertIn('shares', pl['missing_data_fields'])
        self.assertIn('current_price', pl['missing_data_fields'])

    def test_trim_examples_produce_whole_share_counts(self):
        holding = {'ticker': 'PL', 'shares': 101, 'avg_cost': 40.0}
        with patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row(latest=61.0, target=60.0, extension_penalty=20.0, category='MOMENTUM_EXTENDED_DO_NOT_CHASE')):
            row = ha.analyze_tracked_holding('PL', holding)
        self.assertEqual(row['trim_examples']['trim_25_pct'], 25)
        self.assertEqual(row['trim_examples']['trim_50_pct'], 50)
        self.assertEqual(row['trim_examples']['sell_all'], 101)

    def test_brief_output_has_plain_language_only(self):
        snapshot = {'updated_at': 'x', 'holdings': [{'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0, 'status': 'active'}]}
        with patch.object(ha, 'load_holdings_snapshot', return_value=snapshot), \
             patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row('PL', latest=50.0)):
            report = ha.build_holdings_summary()
            text = ha.format_holdings_summary_brief(report)
        self.assertNotIn('GOOD_ENTRY_CANDIDATE', text)
        self.assertIn('Portfolio summary:', text)
        self.assertIn('suggested action:', text)

    def test_debug_exposes_raw_fields(self):
        snapshot = {'updated_at': 'x', 'holdings': [{'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0, 'status': 'active'}]}
        with patch.object(ha, 'load_holdings_snapshot', return_value=snapshot), \
             patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row('PL', latest=50.0)):
            report = ha.build_holdings_summary()
        pl = report['holdings'][0]
        self.assertIn('raw_candidate', pl)
        self.assertIn('sector', pl)
        self.assertIn('invalidation_source', pl)
        self.assertIn('missing_data_fields', pl)

    def test_holdings_close_marks_snapshot_closed(self):
        self.upsert('PL', 100, 40.0)
        with patch.object(hs, 'HOLDINGS_EVENTS_PATH', self.events), \
             patch.object(hs, 'HOLDINGS_SNAPSHOT_PATH', self.snapshot), \
             patch.object(hs, 'LEGACY_HOLDINGS_PATH', self.legacy):
            hs.holdings_close('PL', 'testing')
        snapshot = json.loads(self.snapshot.read_text())
        row = next(r for r in snapshot['holdings'] if r['ticker'] == 'PL')
        self.assertEqual(row['status'], 'closed')

    def test_position_monitor_uses_shares_when_available(self):
        snapshot = {'updated_at': 'x', 'holdings': [{'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0, 'status': 'active'}]}
        rows = {'PL': self.candidate_row('PL', latest=50.0)}
        with patch.object(ha, 'load_holdings_snapshot', return_value=snapshot), \
             patch.object(ha, 'active_holdings_map', return_value={'PL': snapshot['holdings'][0]}), \
             patch.object(ha, 'evaluate_live_candidate', side_effect=lambda t: rows[t]):
            report = ha.build_position_monitor_report({})
            text = ha.format_position_monitor_brief(report)
        self.assertIn('You own 100.0 shares at 40.0.', text)
        self.assertIn('Current value: about $5,000.00.', text)
        self.assertIn('Position weight: +100.00% of tracked holdings entered so far.', text)
        self.assertIn('Sizing context limited.', text)


if __name__ == '__main__':
    unittest.main()
