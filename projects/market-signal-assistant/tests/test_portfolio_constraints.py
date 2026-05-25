"""Tests for live/portfolio_constraints.py.

Covers:
  TestLoadConstraints          — defaults, file override, partial override, bad file
  TestLoadSectorMap            — missing file, valid file, bad JSON, _note key dropped
  TestComputePortfolioExposure — weights, sector aggregation, override, unknown, empty
  TestCheckCandidateConstraints — ok, block_add (weight), block_add (sector), warn (risk),
                                   sector_unknown skips sector rule, ticker not held ok
  TestCheckHoldingsConstraints  — no violations, weight breach, dollar risk breach, sector breach
  TestApplyConstraintDowngrade  — block_add downgrades advice group, warn appends note, ok no change
  TestFormatConstraintSummary   — all within limits, violations, sector table, unknown tickers
  TestIntegration               — end-to-end: compute → check_holdings → format
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# Module under test
from live.portfolio_constraints import (
    _DEFAULTS,
    _SECTOR_MAP_FILE,
    _CONSTRAINTS_FILE,
    apply_constraint_downgrade,
    check_candidate_constraints,
    check_holdings_constraints,
    compute_portfolio_exposure,
    format_constraint_summary,
    load_constraints,
    load_sector_map,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_position(
    ticker: str,
    market_value: float = 10_000.0,
    dollar_risk: float = 500.0,
    sector: str | None = "Technology",
) -> dict:
    return {
        "ticker": ticker,
        "market_value": market_value,
        "dollar_risk_to_invalidation": dollar_risk,
        "sector": sector,
    }


def _default_constraints() -> dict:
    return dict(_DEFAULTS)


# ---------------------------------------------------------------------------
# TestLoadConstraints
# ---------------------------------------------------------------------------

class TestLoadConstraints(unittest.TestCase):

    def test_returns_defaults_when_file_missing(self):
        with patch.object(Path, "exists", return_value=False):
            cfg = load_constraints()
        self.assertEqual(cfg["max_position_weight_pct"], 25.0)
        self.assertEqual(cfg["max_sector_exposure_pct"], 50.0)
        self.assertEqual(cfg["max_single_position_dollar_risk"], 2000.0)
        self.assertTrue(cfg["block_add_language_on_breach"])

    def test_file_values_override_defaults(self):
        overrides = {"max_position_weight_pct": 20.0, "max_sector_exposure_pct": 40.0}
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(overrides, f)
            tmp = Path(f.name)
        with patch.object(Path, "exists", return_value=True), \
             patch("live.portfolio_constraints._CONSTRAINTS_FILE", tmp):
            cfg = load_constraints()
        tmp.unlink(missing_ok=True)
        self.assertEqual(cfg["max_position_weight_pct"], 20.0)
        self.assertEqual(cfg["max_sector_exposure_pct"], 40.0)
        # Non-overridden key stays as default
        self.assertEqual(cfg["max_single_position_dollar_risk"], 2000.0)

    def test_unknown_keys_in_file_are_ignored(self):
        data = {"max_position_weight_pct": 15.0, "invented_key": 99}
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(data, f)
            tmp = Path(f.name)
        with patch("live.portfolio_constraints._CONSTRAINTS_FILE", tmp):
            cfg = load_constraints()
        tmp.unlink(missing_ok=True)
        self.assertNotIn("invented_key", cfg)
        self.assertEqual(cfg["max_position_weight_pct"], 15.0)

    def test_invalid_json_falls_back_to_defaults(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            f.write("NOT JSON {{{")
            tmp = Path(f.name)
        with patch("live.portfolio_constraints._CONSTRAINTS_FILE", tmp):
            cfg = load_constraints()
        tmp.unlink(missing_ok=True)
        self.assertEqual(cfg, _DEFAULTS)

    def test_non_dict_json_falls_back_to_defaults(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump([1, 2, 3], f)
            tmp = Path(f.name)
        with patch("live.portfolio_constraints._CONSTRAINTS_FILE", tmp):
            cfg = load_constraints()
        tmp.unlink(missing_ok=True)
        self.assertEqual(cfg, _DEFAULTS)


# ---------------------------------------------------------------------------
# TestLoadSectorMap
# ---------------------------------------------------------------------------

class TestLoadSectorMap(unittest.TestCase):

    def test_returns_empty_dict_when_file_missing(self):
        with patch.object(Path, "exists", return_value=False):
            result = load_sector_map()
        self.assertEqual(result, {})

    def test_loads_valid_sector_map(self):
        data = {"NVDA": "Technology", "C": "Financials", "KO": "Consumer Staples"}
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(data, f)
            tmp = Path(f.name)
        with patch("live.portfolio_constraints._SECTOR_MAP_FILE", tmp):
            result = load_sector_map()
        tmp.unlink(missing_ok=True)
        self.assertEqual(result["NVDA"], "Technology")
        self.assertEqual(result["C"], "Financials")

    def test_keys_are_uppercased(self):
        data = {"nvda": "Technology", "googl": "Technology"}
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(data, f)
            tmp = Path(f.name)
        with patch("live.portfolio_constraints._SECTOR_MAP_FILE", tmp):
            result = load_sector_map()
        tmp.unlink(missing_ok=True)
        self.assertIn("NVDA", result)
        self.assertIn("GOOGL", result)
        self.assertNotIn("nvda", result)

    def test_note_key_is_dropped(self):
        data = {"_note": "this is documentation", "AAPL": "Technology"}
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(data, f)
            tmp = Path(f.name)
        with patch("live.portfolio_constraints._SECTOR_MAP_FILE", tmp):
            result = load_sector_map()
        tmp.unlink(missing_ok=True)
        self.assertNotIn("_NOTE", result)
        self.assertIn("AAPL", result)

    def test_invalid_json_returns_empty(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            f.write("{bad json")
            tmp = Path(f.name)
        with patch("live.portfolio_constraints._SECTOR_MAP_FILE", tmp):
            result = load_sector_map()
        tmp.unlink(missing_ok=True)
        self.assertEqual(result, {})


# ---------------------------------------------------------------------------
# TestComputePortfolioExposure
# ---------------------------------------------------------------------------

class TestComputePortfolioExposure(unittest.TestCase):

    def test_weights_sum_to_100(self):
        positions = [
            _make_position("NVDA", market_value=15_000),
            _make_position("C", market_value=10_000, sector="Financials"),
            _make_position("KO", market_value=5_000, sector="Consumer Staples"),
        ]
        exp = compute_portfolio_exposure(positions)
        total = sum(p["weight_pct"] for p in exp["positions"].values())
        self.assertAlmostEqual(total, 100.0, places=1)

    def test_total_portfolio_value_correct(self):
        positions = [
            _make_position("NVDA", market_value=14_000),
            _make_position("TSLA", market_value=11_000, sector="Consumer"),
        ]
        exp = compute_portfolio_exposure(positions)
        self.assertAlmostEqual(exp["total_portfolio_value"], 25_000.0, places=2)

    def test_sector_exposure_aggregated_correctly(self):
        positions = [
            _make_position("NVDA", market_value=10_000, sector="Technology"),
            _make_position("GOOGL", market_value=10_000, sector="Technology"),
            _make_position("C", market_value=10_000, sector="Financials"),
        ]
        exp = compute_portfolio_exposure(positions)
        self.assertAlmostEqual(exp["sector_exposure"]["Technology"], 66.67, places=1)
        self.assertAlmostEqual(exp["sector_exposure"]["Financials"], 33.33, places=1)

    def test_unknown_sector_in_row_goes_to_unknown_list(self):
        positions = [
            _make_position("XYZ", market_value=5_000, sector=None),
            _make_position("NVDA", market_value=5_000, sector="Technology"),
        ]
        exp = compute_portfolio_exposure(positions)
        self.assertIn("XYZ", exp["sector_unknown_tickers"])
        self.assertNotIn("XYZ", exp["sector_exposure"])

    def test_sector_map_override_fills_unknown_sector(self):
        positions = [
            _make_position("FLY", market_value=5_000, sector=None),
            _make_position("NVDA", market_value=5_000, sector="Technology"),
        ]
        exp = compute_portfolio_exposure(
            positions, sector_map_override={"FLY": "Industrials"}
        )
        self.assertNotIn("FLY", exp["sector_unknown_tickers"])
        self.assertIn("Industrials", exp["sector_exposure"])

    def test_max_weight_ticker_identified(self):
        positions = [
            _make_position("NVDA", market_value=20_000),
            _make_position("KO", market_value=5_000, sector="Consumer Staples"),
        ]
        exp = compute_portfolio_exposure(positions)
        self.assertEqual(exp["max_weight_ticker"], "NVDA")
        self.assertAlmostEqual(exp["max_weight_pct"], 80.0, places=1)

    def test_max_dollar_risk_ticker_identified(self):
        positions = [
            _make_position("NVDA", market_value=10_000, dollar_risk=1_500),
            _make_position("TSLA", market_value=10_000, dollar_risk=3_000, sector="Consumer"),
        ]
        exp = compute_portfolio_exposure(positions)
        self.assertEqual(exp["max_dollar_risk_ticker"], "TSLA")
        self.assertEqual(exp["max_dollar_risk"], 3_000.0)

    def test_empty_positions_returns_zero_totals(self):
        exp = compute_portfolio_exposure([])
        self.assertEqual(exp["total_portfolio_value"], 0.0)
        self.assertEqual(exp["positions"], {})
        self.assertEqual(exp["sector_exposure"], {})

    def test_row_sector_takes_priority_over_override(self):
        """Row-level sector (from holdings_analysis) should win over sector_map_override."""
        positions = [_make_position("NVDA", sector="Technology")]
        exp = compute_portfolio_exposure(
            positions, sector_map_override={"NVDA": "Industrials"}
        )
        self.assertEqual(exp["positions"]["NVDA"]["sector"], "Technology")

    def test_unknown_sector_label_treated_as_unknown(self):
        positions = [_make_position("NVDA", sector="Unknown")]
        exp = compute_portfolio_exposure(positions)
        self.assertIn("NVDA", exp["sector_unknown_tickers"])


# ---------------------------------------------------------------------------
# TestCheckCandidateConstraints
# ---------------------------------------------------------------------------

class TestCheckCandidateConstraints(unittest.TestCase):

    def _exposure_with(self, weight_pct: float = 10.0, dollar_risk: float = 500.0,
                       sector: str = "Technology", sector_pct: float = 10.0) -> dict:
        return {
            "positions": {
                "NVDA": {
                    "weight_pct": weight_pct,
                    "dollar_risk": dollar_risk,
                    "sector": sector,
                    "sector_known": True,
                }
            },
            "sector_exposure": {sector: sector_pct},
            "sector_unknown_tickers": [],
        }

    def test_ok_when_no_violations(self):
        exposure = self._exposure_with(weight_pct=10.0, dollar_risk=500.0, sector_pct=10.0)
        result = check_candidate_constraints("NVDA", "Technology", exposure, _default_constraints())
        self.assertEqual(result["verdict"], "ok")
        self.assertEqual(result["violations"], [])
        self.assertEqual(result["constraint_note"], "")

    def test_block_add_when_position_overweight(self):
        exposure = self._exposure_with(weight_pct=27.0, sector_pct=27.0)
        result = check_candidate_constraints("NVDA", "Technology", exposure, _default_constraints())
        self.assertEqual(result["verdict"], "block_add")
        rules = [v["rule"] for v in result["violations"]]
        self.assertIn("max_position_weight_pct", rules)

    def test_block_add_when_sector_overexposed(self):
        # NVDA is not held; sector is at 55%
        exposure = {
            "positions": {},
            "sector_exposure": {"Technology": 55.0},
            "sector_unknown_tickers": [],
        }
        result = check_candidate_constraints("NEW_TICKER", "Technology", exposure, _default_constraints())
        self.assertEqual(result["verdict"], "block_add")
        rules = [v["rule"] for v in result["violations"]]
        self.assertIn("max_sector_exposure_pct", rules)

    def test_warn_when_dollar_risk_breached(self):
        exposure = self._exposure_with(weight_pct=10.0, dollar_risk=2_500.0, sector_pct=10.0)
        result = check_candidate_constraints("NVDA", "Technology", exposure, _default_constraints())
        self.assertEqual(result["verdict"], "warn")
        rules = [v["rule"] for v in result["violations"]]
        self.assertIn("max_single_position_dollar_risk", rules)

    def test_sector_unknown_skips_sector_rule(self):
        exposure = {
            "positions": {},
            "sector_exposure": {"Technology": 60.0},  # over limit, but not for this ticker's sector
            "sector_unknown_tickers": [],
        }
        result = check_candidate_constraints("XYZ", None, exposure, _default_constraints())
        # No sector rule applied; ticker not held → no violations
        self.assertEqual(result["verdict"], "ok")
        self.assertFalse(result["sector_known"])

    def test_new_ticker_not_in_holdings_ok(self):
        exposure = {
            "positions": {"NVDA": {"weight_pct": 10.0, "dollar_risk": 500.0, "sector": "Technology", "sector_known": True}},
            "sector_exposure": {"Technology": 10.0},
            "sector_unknown_tickers": [],
        }
        # FLY is a completely new candidate
        result = check_candidate_constraints("FLY", "Industrials", exposure, _default_constraints())
        self.assertEqual(result["verdict"], "ok")

    def test_block_add_disabled_by_config_gives_warn_instead(self):
        constraints = dict(_DEFAULTS)
        constraints["block_add_language_on_breach"] = False
        exposure = self._exposure_with(weight_pct=27.0, sector_pct=27.0)
        result = check_candidate_constraints("NVDA", "Technology", exposure, constraints)
        self.assertEqual(result["verdict"], "warn")

    def test_constraint_note_populated_on_violation(self):
        exposure = self._exposure_with(weight_pct=27.0, sector_pct=27.0)
        result = check_candidate_constraints("NVDA", "Technology", exposure, _default_constraints())
        self.assertTrue(len(result["constraint_note"]) > 0)
        self.assertIn("NVDA", result["constraint_note"])

    def test_sector_exposure_pct_returned(self):
        exposure = {
            "positions": {},
            "sector_exposure": {"Technology": 35.0},
            "sector_unknown_tickers": [],
        }
        result = check_candidate_constraints("NEW", "Technology", exposure, _default_constraints())
        self.assertEqual(result["sector_exposure_pct"], 35.0)


# ---------------------------------------------------------------------------
# TestCheckHoldingsConstraints
# ---------------------------------------------------------------------------

class TestCheckHoldingsConstraints(unittest.TestCase):

    def test_no_violations_when_all_within_limits(self):
        exposure = {
            "positions": {
                "NVDA": {"weight_pct": 20.0, "dollar_risk": 1_000.0},
                "C": {"weight_pct": 15.0, "dollar_risk": 500.0},
            },
            "sector_exposure": {"Technology": 20.0, "Financials": 15.0},
        }
        violations = check_holdings_constraints(exposure, _default_constraints())
        self.assertEqual(violations, [])

    def test_weight_violation_detected(self):
        exposure = {
            "positions": {"NVDA": {"weight_pct": 27.5, "dollar_risk": 500.0}},
            "sector_exposure": {"Technology": 27.5},
        }
        violations = check_holdings_constraints(exposure, _default_constraints())
        rules = [v["rule"] for v in violations]
        self.assertIn("max_position_weight_pct", rules)

    def test_dollar_risk_violation_detected(self):
        exposure = {
            "positions": {"TSLA": {"weight_pct": 10.0, "dollar_risk": 3_500.0}},
            "sector_exposure": {"Consumer": 10.0},
        }
        violations = check_holdings_constraints(exposure, _default_constraints())
        rules = [v["rule"] for v in violations]
        self.assertIn("max_single_position_dollar_risk", rules)

    def test_sector_violation_detected(self):
        exposure = {
            "positions": {},
            "sector_exposure": {"Technology": 60.0},
        }
        violations = check_holdings_constraints(exposure, _default_constraints())
        rules = [v["rule"] for v in violations]
        self.assertIn("max_sector_exposure_pct", rules)

    def test_multiple_violations_reported(self):
        exposure = {
            "positions": {
                "NVDA": {"weight_pct": 28.0, "dollar_risk": 2_500.0},
                "C": {"weight_pct": 10.0, "dollar_risk": 100.0},
            },
            "sector_exposure": {"Technology": 55.0},
        }
        violations = check_holdings_constraints(exposure, _default_constraints())
        rules = [v["rule"] for v in violations]
        self.assertIn("max_position_weight_pct", rules)
        self.assertIn("max_single_position_dollar_risk", rules)
        self.assertIn("max_sector_exposure_pct", rules)

    def test_empty_exposure_returns_no_violations(self):
        exposure = {"positions": {}, "sector_exposure": {}}
        violations = check_holdings_constraints(exposure, _default_constraints())
        self.assertEqual(violations, [])


# ---------------------------------------------------------------------------
# TestApplyConstraintDowngrade
# ---------------------------------------------------------------------------

class TestApplyConstraintDowngrade(unittest.TestCase):

    def _candidate(self, advice_group: str = "ACTIONABLE WATCH",
                   suggested_action: str = "review for manual entry") -> dict:
        return {
            "ticker": "NVDA",
            "advice_group": advice_group,
            "suggested_action": suggested_action,
        }

    def _block_add_result(self, note: str = "NVDA already at 27.0% weight (limit 25%)") -> dict:
        return {
            "verdict": "block_add",
            "constraint_note": note,
            "violations": [{"rule": "max_position_weight_pct", "severity": "block_add", "message": note}],
            "sector": "Technology",
            "sector_known": True,
            "sector_exposure_pct": 27.0,
        }

    def _warn_result(self, note: str = "NVDA has $2500 at risk (limit $2000)") -> dict:
        return {
            "verdict": "warn",
            "constraint_note": note,
            "violations": [{"rule": "max_single_position_dollar_risk", "severity": "warn", "message": note}],
            "sector": "Technology",
            "sector_known": True,
            "sector_exposure_pct": 20.0,
        }

    def _ok_result(self) -> dict:
        return {
            "verdict": "ok",
            "constraint_note": "",
            "violations": [],
            "sector": "Technology",
            "sector_known": True,
            "sector_exposure_pct": 20.0,
        }

    def test_block_add_downgrades_actionable_watch(self):
        row = apply_constraint_downgrade(self._candidate("ACTIONABLE WATCH"), self._block_add_result())
        self.assertEqual(row["advice_group"], "WATCH / WAIT")
        self.assertEqual(row["advice_group_original"], "ACTIONABLE WATCH")

    def test_block_add_sets_portfolio_limit_in_action(self):
        row = apply_constraint_downgrade(self._candidate(), self._block_add_result())
        self.assertIn("[PORTFOLIO LIMIT]", row["suggested_action"])

    def test_block_add_on_non_actionable_does_not_change_group(self):
        row = apply_constraint_downgrade(self._candidate("WATCH / WAIT"), self._block_add_result())
        self.assertEqual(row["advice_group"], "WATCH / WAIT")
        self.assertNotIn("advice_group_original", row)

    def test_warn_does_not_change_advice_group(self):
        row = apply_constraint_downgrade(self._candidate("ACTIONABLE WATCH"), self._warn_result())
        self.assertEqual(row["advice_group"], "ACTIONABLE WATCH")

    def test_warn_appends_caution_to_suggested_action(self):
        row = apply_constraint_downgrade(self._candidate(), self._warn_result())
        self.assertIn("[PORTFOLIO CAUTION:", row["suggested_action"])
        self.assertIn("review for manual entry", row["suggested_action"])

    def test_ok_does_not_change_advice_or_action(self):
        row = apply_constraint_downgrade(self._candidate(), self._ok_result())
        self.assertEqual(row["advice_group"], "ACTIONABLE WATCH")
        self.assertEqual(row["suggested_action"], "review for manual entry")

    def test_constraint_metadata_always_added(self):
        for verdict, result_fn in [("ok", self._ok_result), ("warn", self._warn_result), ("block_add", self._block_add_result)]:
            with self.subTest(verdict=verdict):
                row = apply_constraint_downgrade(self._candidate(), result_fn())
                self.assertIn("constraint_verdict", row)
                self.assertIn("constraint_note", row)
                self.assertIn("constraint_violations", row)
                self.assertIn("constraint_sector", row)
                self.assertIn("constraint_sector_known", row)

    def test_original_row_is_not_mutated(self):
        candidate = self._candidate()
        original_group = candidate["advice_group"]
        apply_constraint_downgrade(candidate, self._block_add_result())
        self.assertEqual(candidate["advice_group"], original_group)


# ---------------------------------------------------------------------------
# TestFormatConstraintSummary
# ---------------------------------------------------------------------------

class TestFormatConstraintSummary(unittest.TestCase):

    def test_all_within_limits_message(self):
        exposure = {"sector_exposure": {}, "sector_unknown_tickers": []}
        lines = format_constraint_summary(exposure, [], _default_constraints())
        self.assertTrue(any("all within limits" in line for line in lines))

    def test_violation_count_shown(self):
        exposure = {"sector_exposure": {}, "sector_unknown_tickers": []}
        violations = [
            {"rule": "max_position_weight_pct", "message": "NVDA: 27% weight exceeds 25% limit"},
        ]
        lines = format_constraint_summary(exposure, violations, _default_constraints())
        self.assertTrue(any("1 limit breach" in line for line in lines))

    def test_violation_message_in_output(self):
        exposure = {"sector_exposure": {}, "sector_unknown_tickers": []}
        violations = [
            {"rule": "max_position_weight_pct", "message": "NVDA: 27% weight exceeds 25% limit"},
        ]
        lines = format_constraint_summary(exposure, violations, _default_constraints())
        full = "\n".join(lines)
        self.assertIn("NVDA", full)
        self.assertIn("[WARN]", full)

    def test_sector_table_shown(self):
        exposure = {
            "sector_exposure": {"Technology": 42.0, "Financials": 28.0},
            "sector_unknown_tickers": [],
        }
        lines = format_constraint_summary(exposure, [], _default_constraints())
        full = "\n".join(lines)
        self.assertIn("Technology", full)
        self.assertIn("42.0%", full)
        self.assertIn("Financials", full)

    def test_sector_limit_breach_flagged_in_table(self):
        exposure = {
            "sector_exposure": {"Technology": 60.0},
            "sector_unknown_tickers": [],
        }
        lines = format_constraint_summary(exposure, [], _default_constraints())
        full = "\n".join(lines)
        self.assertIn("[LIMIT]", full)

    def test_unknown_tickers_shown(self):
        exposure = {
            "sector_exposure": {},
            "sector_unknown_tickers": ["FLY", "RKLB"],
        }
        lines = format_constraint_summary(exposure, [], _default_constraints())
        full = "\n".join(lines)
        self.assertIn("FLY", full)
        self.assertIn("RKLB", full)

    def test_no_sector_table_when_empty(self):
        exposure = {"sector_exposure": {}, "sector_unknown_tickers": []}
        lines = format_constraint_summary(exposure, [], _default_constraints())
        self.assertFalse(any("Sector exposure:" in line for line in lines))


# ---------------------------------------------------------------------------
# TestIntegration
# ---------------------------------------------------------------------------

class TestIntegration(unittest.TestCase):
    """End-to-end: compute_portfolio_exposure → check_holdings_constraints → format."""

    def test_overweight_position_flows_through_to_format(self):
        positions = [
            _make_position("NVDA", market_value=27_000, dollar_risk=1_500, sector="Technology"),
            _make_position("C", market_value=10_000, dollar_risk=300, sector="Financials"),
        ]
        constraints = _default_constraints()  # max_position_weight_pct=25
        exposure = compute_portfolio_exposure(positions)
        violations = check_holdings_constraints(exposure, constraints)

        # NVDA is 73% of portfolio → should trigger weight violation
        self.assertTrue(any(v["rule"] == "max_position_weight_pct" for v in violations))

        lines = format_constraint_summary(exposure, violations, constraints)
        full = "\n".join(lines)
        self.assertIn("NVDA", full)
        self.assertIn("[WARN]", full)

    def test_clean_portfolio_shows_all_within_limits(self):
        positions = [
            _make_position("A", market_value=10_000, dollar_risk=400, sector="Technology"),
            _make_position("B", market_value=10_000, dollar_risk=400, sector="Financials"),
            _make_position("C", market_value=10_000, dollar_risk=400, sector="Consumer"),
            _make_position("D", market_value=10_000, dollar_risk=400, sector="Industrials"),
            _make_position("E", market_value=10_000, dollar_risk=400, sector="Consumer Staples"),
        ]
        constraints = _default_constraints()
        exposure = compute_portfolio_exposure(positions)
        violations = check_holdings_constraints(exposure, constraints)
        self.assertEqual(violations, [])
        lines = format_constraint_summary(exposure, violations, constraints)
        self.assertTrue(any("all within limits" in line for line in lines))

    def test_candidate_check_blocked_by_sector_overexposure(self):
        positions = [
            _make_position("NVDA", market_value=15_000, sector="Technology"),
            _make_position("GOOGL", market_value=15_000, sector="Technology"),
            _make_position("PL", market_value=10_000, sector="Technology"),
            _make_position("C", market_value=10_000, sector="Financials"),
        ]
        constraints = _default_constraints()
        exposure = compute_portfolio_exposure(positions)
        # Technology is 80% → over 50% limit
        result = check_candidate_constraints("MSFT", "Technology", exposure, constraints)
        self.assertEqual(result["verdict"], "block_add")

    def test_downgrade_applied_by_sector_overexposure(self):
        positions = [
            _make_position("NVDA", market_value=20_000, sector="Technology"),
            _make_position("GOOGL", market_value=20_000, sector="Technology"),
            _make_position("C", market_value=5_000, sector="Financials"),
        ]
        constraints = _default_constraints()
        exposure = compute_portfolio_exposure(positions)
        candidate = {
            "ticker": "MSFT",
            "advice_group": "ACTIONABLE WATCH",
            "suggested_action": "review for manual entry",
        }
        result = check_candidate_constraints("MSFT", "Technology", exposure, constraints)
        if result["verdict"] == "block_add":
            downgraded = apply_constraint_downgrade(candidate, result)
            self.assertEqual(downgraded["advice_group"], "WATCH / WAIT")
            self.assertIn("[PORTFOLIO LIMIT]", downgraded["suggested_action"])


if __name__ == "__main__":
    unittest.main()
