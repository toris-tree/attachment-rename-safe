from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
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
        self.tax_context = self.root / 'config/tax_lot_context.json'
        self.legacy.parent.mkdir(parents=True, exist_ok=True)
        self.legacy.write_text(json.dumps({'holdings': []}))
        self.tax_context.parent.mkdir(parents=True, exist_ok=True)
        self.tax_context.write_text(json.dumps({'tax_lot_context': {}, 'holdings': {}}))
        self.tax_context_patcher = patch.object(ha, 'TAX_LOT_CONTEXT_PATH', self.tax_context)
        self.tax_context_patcher.start()

    def tearDown(self):
        self.tax_context_patcher.stop()
        self.tmp.cleanup()

    def candidate_row(self, ticker='PL', latest=50.0, prev=48.0, invalidation=45.0, target=60.0, category='GOOD_ENTRY_CANDIDATE', extension_penalty=0.0):
        daily_change = (latest - prev) if latest is not None and prev is not None else None
        daily_change_pct = (((latest / prev) - 1.0) * 100.0) if latest is not None and prev not in (None, 0) else None
        now = datetime.now(timezone.utc)
        quarter_end = now - timedelta(days=45)
        filing_date = quarter_end + timedelta(days=30)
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
                'as_of': now.isoformat(),
                'ma20': latest * 0.95 if latest is not None else None,
                'ma50': latest * 0.90 if latest is not None else None,
                'atr14': 2.0,
                'avg_dollar_volume_20': 100_000_000,
                'volume_zscore': 1.0,
            },
            'invalidation_price': invalidation,
            'target_price': target,
            'ticker_matches': [ticker],
            'security_identity_confirmed': True,
            'security_type': 'OPERATING_COMPANY',
            'latest_filing_date': filing_date.isoformat(),
            'fiscal_quarter_end': quarter_end.isoformat(),
            'fundamentals_as_of': filing_date.isoformat(),
            'quarters_of_financials': 8,
            'market_cap_usd': 5_000_000_000,
            'analyst_coverage_count': 10,
            'consensus_estimates_as_of': (now - timedelta(days=7)).isoformat(),
            'next_expected_filing_date': (now + timedelta(days=45)).isoformat(),
            'nrr_disclosed': True,
            'asp_trend': True,
            'short_interest': True,
            'peer_set_complete': True,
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

    def test_partial_upsert_preserves_existing_shares(self):
        self.upsert('PL', 100, 40.0)
        with patch.object(hs, 'HOLDINGS_EVENTS_PATH', self.events), \
             patch.object(hs, 'HOLDINGS_SNAPSHOT_PATH', self.snapshot), \
             patch.object(hs, 'LEGACY_HOLDINGS_PATH', self.legacy):
            hs.holdings_upsert('PL', avg_cost=42.5)
        snapshot = json.loads(self.snapshot.read_text())
        row = next(r for r in snapshot['holdings'] if r['ticker'] == 'PL')
        self.assertEqual(row['shares'], 100.0)
        self.assertEqual(row['avg_cost'], 42.5)

    def test_partial_upsert_allows_new_holding_with_only_shares(self):
        with patch.object(hs, 'HOLDINGS_EVENTS_PATH', self.events), \
             patch.object(hs, 'HOLDINGS_SNAPSHOT_PATH', self.snapshot), \
             patch.object(hs, 'LEGACY_HOLDINGS_PATH', self.legacy):
            hs.holdings_upsert('PL', shares=25)
        snapshot = json.loads(self.snapshot.read_text())
        row = next(r for r in snapshot['holdings'] if r['ticker'] == 'PL')
        self.assertEqual(row['shares'], 25.0)
        self.assertIsNone(row['avg_cost'])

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

    def test_taxable_short_term_gain_defers_trim_when_risk_not_excessive(self):
        holding = {'ticker': 'PL', 'shares': 3000, 'avg_cost': 40.0, 'account': 'taxable', 'purchase_date': '2026-05-01'}
        with patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row(latest=61.0, target=60.0, extension_penalty=20.0, category='MOMENTUM_EXTENDED_DO_NOT_CHASE')):
            with patch.object(ha, '_holding_period_bucket', return_value='taxable_short_term_gain'):
                row = ha.analyze_tracked_holding('PL', holding)
        self.assertEqual(row['stock_action'], 'TRIM')
        self.assertEqual(row['portfolio_action'], 'Reduce')
        self.assertEqual(row['tax_action'], 'ST defer')
        self.assertEqual(row['final_action'], 'defer trim')
        self.assertEqual(row['status_label'], 'defer trim')
        self.assertIn('FINAL_TRIM_DEFER_FOR_TAX', row['final_reason_codes'])

    def test_taxable_short_term_gain_can_be_st_trim_ok_inside_budget(self):
        holding = {'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0, 'account': 'taxable', 'purchase_date': '2026-05-01'}
        with patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row(latest=42.0, invalidation=38.0, target=41.0, extension_penalty=20.0, category='MOMENTUM_EXTENDED_DO_NOT_CHASE')):
            with patch.object(ha, '_holding_period_bucket', return_value='taxable_short_term_gain'):
                row = ha.analyze_tracked_holding('PL', holding)
        self.assertEqual(row['stock_action'], 'TRIM')
        self.assertEqual(row['tax_action'], 'ST trim OK')
        self.assertEqual(row['final_action'], 'trim')
        self.assertEqual(row['status_label'], 'trim')

    def test_lot_context_can_override_to_lt_trim_ok(self):
        self.tax_context.write_text(json.dumps({
            'tax_lot_context': {},
            'holdings': {
                'TSLA': {
                    'lots': [
                        {'open_date': '2024-11-14', 'qty': 10, 'cost': 320.0, 'status': 'long_term_gain', 'tax_action': 'tax_clear_trim_if_needed'}
                    ]
                }
            }
        }))
        holding = {'ticker': 'TSLA', 'shares': 10, 'avg_cost': 320.0, 'account': 'taxable', 'purchase_date': '2024-11-14'}
        with patch.object(ha, 'TAX_LOT_CONTEXT_PATH', self.tax_context), \
             patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row('TSLA', latest=420.0, prev=415.0, invalidation=360.0, target=430.0, extension_penalty=20.0, category='MOMENTUM_EXTENDED_DO_NOT_CHASE')):
            row = ha.analyze_tracked_holding('TSLA', holding)
        self.assertEqual(row['tax_action'], 'LT trim OK')

    def test_tax_context_report_uses_saved_budget(self):
        self.tax_context.write_text(json.dumps({
            'tax_lot_context': {'filing_status': 'married_filing_jointly', 'short_term_gain_budget_safe': 14874.30},
            'holdings': {'NVDA': {'lots': []}}
        }))
        with patch.object(ha, 'TAX_LOT_CONTEXT_PATH', self.tax_context):
            report = ha.build_tax_context_report()
        self.assertEqual(report['tax_lot_context']['short_term_gain_budget_safe'], 14874.30)

    def test_taxable_short_term_gain_still_trims_when_risk_excessive(self):
        holding = {'ticker': 'PL', 'shares': 101, 'avg_cost': 40.0, 'account': 'taxable', 'purchase_date': '2026-05-01'}
        candidate = self.candidate_row(latest=61.0, target=60.0, extension_penalty=20.0, category='MOMENTUM_EXTENDED_DO_NOT_CHASE')
        candidate['price']['ma20'] = 50.0
        candidate['price']['ma50'] = 48.0
        candidate['price']['volume_zscore'] = 2.5
        with patch.object(ha, 'evaluate_live_candidate', return_value=candidate):
            with patch.object(ha, '_holding_period_bucket', return_value='taxable_short_term_gain'):
                row = ha.analyze_tracked_holding('PL', holding)
        self.assertEqual(row['stock_action'], 'TRIM')
        self.assertEqual(row['portfolio_action'], 'Reduce')
        self.assertEqual(row['final_action'], 'Risk trim')
        self.assertEqual(row['status_label'], 'Trim for risk control')

    def test_short_term_tax_deferral_does_not_override_hard_position_cap(self):
        snapshot = {'updated_at': 'x', 'holdings': [
            {'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0, 'purchase_date': '2026-05-01', 'account': 'taxable', 'status': 'active'},
            {'ticker': 'AMZN', 'shares': 2, 'avg_cost': 200.0, 'purchase_date': '2025-01-01', 'account': 'taxable', 'status': 'active'},
            {'ticker': 'KO', 'shares': 2, 'avg_cost': 70.0, 'purchase_date': '2025-01-01', 'account': 'taxable', 'status': 'active'},
        ]}
        rows = {
            'PL': self.candidate_row('PL', latest=61.0, target=60.0, extension_penalty=20.0, category='MOMENTUM_EXTENDED_DO_NOT_CHASE'),
            'AMZN': self.candidate_row('AMZN', latest=200.0, target=220.0),
            'KO': self.candidate_row('KO', latest=70.0, target=75.0),
        }
        with patch.object(ha, 'load_holdings_snapshot', return_value=snapshot), \
             patch.object(ha, 'evaluate_live_candidate', side_effect=lambda t: rows[t]):
            report = ha.build_holdings_summary()
        pl = next(r for r in report['holdings'] if r['ticker'] == 'PL')
        self.assertEqual(pl['stock_action'], 'TRIM')
        self.assertEqual(pl['final_action'], 'Risk trim')
        self.assertEqual(pl['status_label'], 'Trim for risk control')
        self.assertIn('hard_position_cap_exceeded', pl['excessive_risk_flags'])

    def test_short_term_tax_deferral_does_not_override_portfolio_risk_budget(self):
        snapshot = {'updated_at': 'x', 'holdings': [
            {'ticker': 'PL', 'shares': 10, 'avg_cost': 40.0, 'purchase_date': '2026-05-01', 'account': 'taxable', 'status': 'active'},
            {'ticker': 'AMZN', 'shares': 20, 'avg_cost': 200.0, 'purchase_date': '2025-01-01', 'account': 'taxable', 'status': 'active'},
            {'ticker': 'KO', 'shares': 50, 'avg_cost': 70.0, 'purchase_date': '2025-01-01', 'account': 'taxable', 'status': 'active'},
        ]}
        rows = {
            'PL': self.candidate_row('PL', latest=100.0, prev=92.0, invalidation=50.0, target=95.0, extension_penalty=20.0, category='MOMENTUM_EXTENDED_DO_NOT_CHASE'),
            'AMZN': self.candidate_row('AMZN', latest=200.0, target=220.0),
            'KO': self.candidate_row('KO', latest=70.0, target=75.0),
        }
        with patch.object(ha, 'load_holdings_snapshot', return_value=snapshot), \
             patch.object(ha, 'evaluate_live_candidate', side_effect=lambda t: rows[t]):
            report = ha.build_holdings_summary()
        pl = next(r for r in report['holdings'] if r['ticker'] == 'PL')
        self.assertEqual(pl['stock_action'], 'TRIM')
        self.assertEqual(pl['final_action'], 'Risk trim')
        self.assertEqual(pl['status_label'], 'Trim for risk control')
        self.assertIn('portfolio_risk_budget_exceeded', pl['excessive_risk_flags'])

    def test_taxable_loss_mentions_tax_loss_harvesting_review(self):
        holding = {'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0, 'account': 'taxable', 'purchase_date': '2026-01-01'}
        with patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row(latest=39.0, invalidation=35.0, target=60.0, category='GOOD_ENTRY_CANDIDATE')):
            row = ha.analyze_tracked_holding('PL', holding)
        self.assertEqual(row['stock_action'], 'HOLD')
        self.assertEqual(row['tax_action'], 'Loss review')
        self.assertEqual(row['final_action'], 'Loss review')
        self.assertEqual(row['status_label'], 'Loss review')
        self.assertIn('tax-loss harvest', row['suggested_action'])

    def test_holdings_row_exposes_separate_layer_reason_codes(self):
        holding = {'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0, 'account': 'taxable', 'purchase_date': '2026-05-01'}
        with patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row(latest=42.0, invalidation=38.0, target=41.0, extension_penalty=20.0, category='MOMENTUM_EXTENDED_DO_NOT_CHASE')):
            with patch.object(ha, '_holding_period_bucket', return_value='taxable_short_term_gain'):
                row = ha.analyze_tracked_holding('PL', holding)
        self.assertEqual(row['stock_action'], 'TRIM')
        self.assertEqual(row['portfolio_action'], 'Reduce')
        self.assertEqual(row['tax_action'], 'ST trim OK')
        self.assertEqual(row['final_action'], 'trim')
        self.assertTrue(row['stock_reason_codes'])
        self.assertEqual(row['portfolio_reason_codes'], ['PORTFOLIO_REDUCE'])
        self.assertEqual(row['tax_reason_codes'], ['TAX_SHORT_TERM_OK'])
        self.assertEqual(row['final_reason_codes'], ['FINAL_TRIM_EXECUTE'])

    def test_brief_output_has_plain_language_only(self):
        snapshot = {'updated_at': 'x', 'holdings': [{'ticker': 'PL', 'shares': 100, 'avg_cost': 40.0, 'status': 'active'}]}
        with patch.object(ha, 'load_holdings_snapshot', return_value=snapshot), \
             patch.object(ha, 'evaluate_live_candidate', return_value=self.candidate_row('PL', latest=50.0)):
            report = ha.build_holdings_summary()
            text = ha.format_holdings_summary_brief(report)
        self.assertNotIn('GOOD_ENTRY_CANDIDATE', text)
        self.assertIn('Portfolio summary:', text)
        self.assertIn('stock:', text)
        self.assertIn('portfolio:', text)
        self.assertIn('tax action:', text)
        self.assertIn('final action:', text)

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
        self.assertIn('Holdings: 100.0 shares @ $40.0 avg', text)
        self.assertIn('value ~$5,000.00', text)
        self.assertIn('weight +100.00% of tracked holdings entered so far', text)
        self.assertNotIn('stock=', text)


if __name__ == '__main__':
    unittest.main()
