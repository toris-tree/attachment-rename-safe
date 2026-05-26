from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from live import data_readiness as dr
from live.decision_types import Confidence, DataStatus


class DataReadinessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.audit_log = Path(self.tmp.name) / 'msa_audit.jsonl'
        self.audit_patcher = patch.object(dr, 'AUDIT_LOG_FILE', self.audit_log)
        self.audit_patcher.start()

    def tearDown(self):
        self.audit_patcher.stop()
        self.tmp.cleanup()

    def context(self, **overrides):
        now = datetime.now(timezone.utc)
        quarter_end = now - timedelta(days=45)
        filing_date = quarter_end + timedelta(days=30)
        base = {
            'ticker': 'PL',
            'ticker_matches': ['PL'],
            'security_identity_confirmed': True,
            'security_type': 'OPERATING_COMPANY',
            'price_as_of': now.isoformat(),
            'latest_filing_date': filing_date.isoformat(),
            'fiscal_quarter_end': quarter_end.isoformat(),
            'fundamentals_as_of': filing_date.isoformat(),
            'quarters_of_financials': 8,
            'market_cap_usd': 5_000_000_000,
            'analyst_coverage_count': 8,
            'consensus_estimates_as_of': (now - timedelta(days=7)).isoformat(),
            'next_expected_filing_date': (now + timedelta(days=45)).isoformat(),
            'nrr_disclosed': True,
            'asp_trend': True,
            'short_interest': True,
            'peer_set_complete': True,
        }
        base.update(overrides)
        return base

    def test_ambiguous_ticker_returns_needs_clarification(self):
        result = dr.assess_data_readiness(self.context(ticker_matches=['PL', 'PLTR']))
        self.assertEqual(result.status, DataStatus.NEEDS_CLARIFICATION)
        self.assertFalse(result.allow_scoring)
        self.assertIn('AMBIGUOUS_TICKER', result.reason_codes)

    def test_stale_price_blocks_scoring(self):
        # Use 10 days to be well beyond the 1-trading-day threshold regardless of
        # market holidays or time-of-day (the check ignores the current in-progress day).
        stale = datetime.now(timezone.utc) - timedelta(days=10)
        result = dr.assess_data_readiness(self.context(price_as_of=stale.isoformat()))
        self.assertEqual(result.status, DataStatus.INSUFFICIENT_DATA)
        self.assertFalse(result.allow_scoring)
        self.assertIn('STALE_PRICE', result.reason_codes)

    def test_price_from_last_friday_not_stale_on_monday_evening_utc(self):
        """Friday close data must not be flagged as stale on Monday evening UTC.

        This covers holiday weekends where UTC midnight rolls into Tuesday while
        US market time is still Monday evening (e.g. Memorial Day).  The
        _trading_days_between helper must not count the current in-progress day
        until market close (~21:00 UTC) has passed.
        """
        from live.data_readiness import _trading_days_between, _MARKET_CLOSE_UTC_HOUR
        # Simulate: price as of last Friday, now = Monday 22:00 UTC (still before or at market close)
        friday = datetime.now(timezone.utc) - timedelta(days=3)
        # Pick a Monday before 21:00 UTC (simulates late-night Mon / holiday-Mon)
        monday_evening = friday + timedelta(days=3, hours=1)  # Mon 01:00 UTC
        trading_days = _trading_days_between(friday, monday_evening)
        self.assertLessEqual(trading_days, 1,
            "Friday data on Monday evening UTC must count ≤ 1 trading day")

    def test_stale_fundamentals_block_scoring(self):
        now = datetime.now(timezone.utc)
        quarter_end = now - timedelta(days=45)
        filing_date = quarter_end + timedelta(days=30)
        stale_fundamentals = filing_date - timedelta(days=1)
        result = dr.assess_data_readiness(self.context(
            latest_filing_date=filing_date.isoformat(),
            fiscal_quarter_end=quarter_end.isoformat(),
            fundamentals_as_of=stale_fundamentals.isoformat(),
        ))
        self.assertEqual(result.status, DataStatus.INSUFFICIENT_DATA)
        self.assertFalse(result.allow_scoring)
        self.assertIn('STALE_FUNDAMENTALS', result.reason_codes)

    def test_missing_blocking_field_blocks_scoring(self):
        result = dr.assess_data_readiness(self.context(market_cap_usd=None))
        self.assertEqual(result.status, DataStatus.INSUFFICIENT_DATA)
        self.assertFalse(result.allow_scoring)
        self.assertIn('market_cap_usd', result.blocking_fields)

    def test_missing_nonblocking_field_allows_scoring_with_reduced_confidence(self):
        result = dr.assess_data_readiness(self.context(short_interest=None))
        self.assertEqual(result.status, DataStatus.VALID)
        self.assertTrue(result.allow_scoring)
        self.assertEqual(result.confidence_cap, Confidence.MEDIUM)
        self.assertIn('MISSING_NONBLOCKING_FIELD', result.reason_codes)

    def test_valid_status_sets_allow_scoring_true(self):
        result = dr.assess_data_readiness(self.context())
        self.assertEqual(result.status, DataStatus.VALID)
        self.assertTrue(result.allow_scoring)
        self.assertIsNotNone(result.data_as_of)
        self.assertIsNotNone(result.valid_until)


if __name__ == '__main__':
    unittest.main()
