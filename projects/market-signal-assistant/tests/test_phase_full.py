from __future__ import annotations
import json
import tempfile
import unittest
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.init_db import init_db
from scripts.validate_matrix import validate_matrix
from common import MARKET_DB, ENGINE_DB, EVALUATOR_DB, META_DB, connect, dump_json, now_iso, sha256_text, CONFIG_DIR
from discovery.tradability_filter import evaluate_tradability
from live.data_health import evaluate_data_health
from live.execution_context import classify_execution
from live.state_machine import build_state_vector
from live.state_resolver import resolve_state
from eval.order_simulator import simulate_buy

class FullPhaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()

    def test_dbs_exist_and_wal(self):
        for db in [MARKET_DB, ENGINE_DB, EVALUATOR_DB, META_DB]:
            self.assertTrue(db.exists())
            with connect(db) as con:
                self.assertEqual(con.execute('PRAGMA journal_mode').fetchone()[0].lower(), 'wal')

    def test_required_tables(self):
        with connect(ENGINE_DB) as con:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn('state_snapshots', tables)
        self.assertIn('signals', tables)
        self.assertIn('heartbeat', tables)

    def test_matrix_valid(self):
        ok, errors, warnings = validate_matrix()
        self.assertTrue(ok, errors)

    def test_matrix_validator_catches_unsafe_ordering(self):
        matrix = json.loads((CONFIG_DIR/'state_priority_matrix.json').read_text())
        overrides = matrix['overrides']
        # put opportunity before safety
        matrix['overrides'] = [overrides[-1]] + overrides[:-1]
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as f:
            json.dump(matrix, f); path = Path(f.name)
        ok, errors, _ = validate_matrix(path)
        self.assertFalse(ok)
        self.assertTrue(any('safety' in e for e in errors))

    def test_append_only_observations(self):
        with connect(MARKET_DB) as con:
            cur = con.execute("INSERT INTO observations(observed_at,host_received_at,source,observation_type,value_json,payload_hash) VALUES (?,?,?,?,?,?)", (now_iso(), now_iso(), 'test', 'unit', dump_json({'x':1}), sha256_text('unit')))
            oid = cur.lastrowid
            with self.assertRaises(Exception):
                con.execute("UPDATE observations SET value_json=? WHERE id=?", ('{}', oid))

    def test_stale_blocks_golden(self):
        res = evaluate_data_health({'latest_candle_observed_at':'2000-01-01T00:00:00Z','max_age_minutes':30})
        self.assertFalse(res.golden_allowed)
        self.assertIn(res.status, {'BAD','STALE'})

    def test_2pct_spread_liquidity_mirage(self):
        ex = classify_execution(100.0, 102.05)
        self.assertEqual(ex.execution_state, 'LIQUIDITY_MIRAGE')
        md = {'exchange':'NASDAQ','market_cap':2_000_000_000,'avg_daily_volume':2_000_000,'etrade_supported':True,'bid':100.0,'ask':102.05}
        rules = {'allowed_exchanges':['NASDAQ'],'min_market_cap':1_000_000_000,'min_avg_daily_volume':1_000_000,'exclude_otc':True,'exclude_pink_sheets':True,'exclude_foreign_ordinary':True,'etrade_supported_only':True}
        tr = evaluate_tradability('TEST', md, rules)
        self.assertFalse(tr.tradable)
        self.assertIn('spread_liquidity_mirage', tr.reasons)

    def test_missing_bid_ask_is_data_gap_not_entry_blocked(self):
        ex = classify_execution(None, None)
        self.assertEqual(ex.execution_state, 'NOT_ASSESSED')
        self.assertIn('missing_or_invalid_bid_ask', ex.blockers)

        vector = build_state_vector('TEST', {
            'price': {'trend_state': 'BULLISH', 'volume_zscore': 3.5, 'distance_from_ma20_atr': 0.2},
            'regime': {'regime_state': 'RISK_ON', 'risk_state': 'NORMAL'},
            'execution': ex.to_dict(),
            'sector': {'relative_strength_state': 'STRONG'},
            'health': {'status': 'OK', 'data_fidelity_score': 80},
            'time_sync': {'status': 'OK'},
            'tradability': {'status': 'UNKNOWN'},
            'event': {},
            'macro': {},
        })

        self.assertIn('missing_bid_ask', vector['data_gaps'])
        self.assertIn('missing_tradability_metadata', vector['data_gaps'])
        self.assertIn('entry_quote_missing', vector['why_not'])
        self.assertIn('tradability_unknown', vector['why_not'])
        self.assertNotEqual(vector['execution_state'], 'ENTRY_BLOCKED')

    def test_unknown_ok_time_sync_does_not_add_time_blocker(self):
        vector = build_state_vector('TEST', {
            'price': {'trend_state': 'BULLISH', 'volume_zscore': 3.5, 'distance_from_ma20_atr': 0.2},
            'regime': {'regime_state': 'RISK_ON', 'risk_state': 'NORMAL'},
            'execution': {'execution_state': 'CLEAN', 'execution_quality': 95.0, 'blockers': []},
            'sector': {'relative_strength_state': 'STRONG'},
            'health': {'status': 'OK', 'data_fidelity_score': 80},
            'time_sync': {'status': 'UNKNOWN_OK'},
            'tradability': {'status': 'TRADABLE'},
            'event': {},
            'macro': {},
        })
        self.assertEqual(vector['time_sync_status'], 'UNKNOWN_OK')
        self.assertNotIn('time_sync_not_ok', vector['blockers'])

    def test_effective_fill_partial_penalty(self):
        fill = simulate_buy(1000, [(15.00, 200), (15.05, 200)])
        self.assertEqual(fill.filled_qty, 400)
        self.assertLess(fill.fill_ratio, 0.8)
        self.assertFalse(fill.championship_eligible)

if __name__ == '__main__':
    unittest.main()
