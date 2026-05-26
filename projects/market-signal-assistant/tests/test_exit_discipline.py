"""Tests for MSA exit / trim / hold discipline (Step 4).

Covers:
  - Each of the 8 monitor states fires on the correct input
  - Exit events are append-only to the log
  - --brief hides raw reason codes
  - --debug shows raw reason codes
  - morning-brief shows active positions before candidates
  - trim example calculations
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------

def _today() -> str:
    return date.today().isoformat()


def _date_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def _position(
    ticker: str = "AAPL",
    entry_price: float = 100.0,
    entry_date: str | None = None,
    planned_horizon: str = "3-5d",
    shares: float | None = None,
    avg_cost: float | None = None,
) -> dict:
    return {
        "ticker": ticker,
        "entry_price": entry_price,
        "entry_date": entry_date or _date_ago(3),
        "planned_horizon": planned_horizon,
        "shares": shares,
        "avg_cost": avg_cost,
    }


def _candidate(
    current_price: float = 105.0,
    category: str = "GOOD_ENTRY_CANDIDATE",
    invalidation: float | None = 90.0,
    target: float | None = 120.0,
    trend: str = "BULLISH",
    extension_penalty: float = 0.0,
    stop_dist: float = 5.0,
    regime: str = "RISK_ON",
    volume_z: float = 0.5,
) -> dict:
    return {
        "price": {
            "latest_close": current_price,
            "trend_state": trend,
            "volume_state": "NORMAL_VOLUME",
            "volume_zscore": volume_z,
        },
        "final_candidate_category": category,
        "invalidation_price": invalidation,
        "target_price": target,
        "extension_penalty": extension_penalty,
        "stop_distance_pct": stop_dist,
        "reward_risk_ratio": 3.0,
        "regime_state": regime,
    }


def _event_risk(flag: str = "clear") -> dict:
    return {
        "flag": flag,
        "summary": "test event risk",
        "imminent": flag not in {"clear", "not_checked"},
    }


# ---------------------------------------------------------------------------
# Core state classification
# ---------------------------------------------------------------------------

class TestClassifyPositionState(unittest.TestCase):

    def _classify(self, pos, cand, er=None):
        from live.exit_discipline import classify_position_state
        return classify_position_state(pos, cand, er or _event_risk())

    # Rule 1: SELL_ADVISED_RISK_BROKEN
    def test_invalidation_breach_logs_sell_advised(self):
        """Current price below invalidation → SELL_ADVISED_RISK_BROKEN."""
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=85.0, invalidation=90.0)
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "SELL_ADVISED_RISK_BROKEN")
        self.assertEqual(result["severity"], "sell_advised")

    def test_failed_category_logs_sell_advised(self):
        """FAILED_BREAKOUT_AVOID category → SELL_ADVISED_RISK_BROKEN."""
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=102.0, invalidation=90.0,
                          category="FAILED_BREAKOUT_AVOID")
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "SELL_ADVISED_RISK_BROKEN")

    def test_low_quality_confirmed_logs_sell_advised(self):
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=102.0, category="LOW_QUALITY_AVOID_CONFIRMED")
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "SELL_ADVISED_RISK_BROKEN")

    def test_exactly_at_invalidation_is_sell_advised(self):
        """current_price == invalidation_price → SELL_ADVISED (≤ check)."""
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=90.0, invalidation=90.0)
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "SELL_ADVISED_RISK_BROKEN")

    # Rule 2: PLAN_EXPIRED_NO_FOLLOW_THROUGH
    def test_plan_expired_no_follow_through(self):
        """Held past horizon with no meaningful gain and no bullish trend."""
        pos = _position(entry_price=100.0, entry_date=_date_ago(8),
                        planned_horizon="3-5d")
        # 8 days > 5 days max; pnl 0.5% ≤ 1%; trend not BULLISH
        cand = _candidate(current_price=100.5, invalidation=90.0,
                          trend="BELOW_20MA")
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "PLAN_EXPIRED_NO_FOLLOW_THROUGH")
        self.assertEqual(result["severity"], "warning")

    def test_plan_expired_but_bullish_does_not_expire(self):
        """Held past horizon but BULLISH → should NOT be plan_expired (may extend)."""
        pos = _position(entry_price=100.0, entry_date=_date_ago(8),
                        planned_horizon="3-5d")
        cand = _candidate(current_price=104.0, invalidation=90.0, trend="BULLISH")
        result = self._classify(pos, cand)
        self.assertNotEqual(result["monitor_state"], "PLAN_EXPIRED_NO_FOLLOW_THROUGH")

    def test_open_holding_never_fires_plan_expired(self):
        """'open holding' has no time window — plan-expiry must never fire even long after."""
        pos = _position(entry_price=100.0, entry_date=_date_ago(365),
                        planned_horizon="open holding")
        # Flat / below-entry price, non-bullish trend — would fire PLAN_EXPIRED for a 3-5d plan
        cand = _candidate(current_price=100.5, invalidation=90.0, trend="BELOW_20MA")
        result = self._classify(pos, cand)
        self.assertNotEqual(result["monitor_state"], "PLAN_EXPIRED_NO_FOLLOW_THROUGH",
                             msg="open holding plan must not trigger plan-expiry")

    def test_open_holding_large_gain_alone_does_not_trim(self):
        """Large cost-basis gain alone must NOT trigger trim for an open/legacy holding.

        Gain-from-cost is not extension evidence — a 60% gain bought 3 years ago
        says nothing about whether the position is technically overextended today.
        """
        pos = _position(entry_price=100.0, entry_date=_date_ago(500),
                        planned_horizon="open holding")
        # Big gain but healthy technicals — should NOT be CAUTION trim
        cand = _candidate(current_price=175.0, invalidation=120.0,
                          extension_penalty=20.0, target=None,
                          trend="BULLISH", category="GOOD_ENTRY_CANDIDATE")
        result = self._classify(pos, cand)
        self.assertNotEqual(result["monitor_state"], "TAKE_PARTIAL_PROFIT_CONSIDER",
                            msg="gain-from-cost alone must not trigger trim on open holdings")

    def test_open_holding_technical_breakdown_triggers_trim(self):
        """Genuine technical deterioration AND overextension → TAKE_PARTIAL_PROFIT with neutral language."""
        pos = _position(entry_price=100.0, entry_date=_date_ago(400),
                        planned_horizon="open holding")
        # Both deterioration (ROLLOVER_RISK) and high extension penalty
        cand = _candidate(current_price=175.0, invalidation=120.0,
                          extension_penalty=20.0, target=None,
                          category="ROLLOVER_RISK", trend="BELOW_20MA")
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "TAKE_PARTIAL_PROFIT_CONSIDER")
        self.assertNotIn("planned target", result["exit_reason_plain"],
                         msg="open-hold trim reason must not claim a planned target was hit")
        self.assertIn("entry cost", result["exit_reason_plain"])

    # Rule 3: EARLY_EXIT_WARNING
    def test_early_exit_warning_deteriorating_below_entry(self):
        """Below entry, above invalidation, ROLLOVER_RISK category → EARLY_EXIT_WARNING."""
        pos = _position(entry_price=100.0, entry_date=_date_ago(2),
                        planned_horizon="3-5d")
        cand = _candidate(current_price=97.0, invalidation=90.0,
                          category="ROLLOVER_RISK", trend="BULLISH")
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "EARLY_EXIT_WARNING")
        self.assertEqual(result["severity"], "warning")

    def test_early_exit_warning_below_20ma(self):
        """Below entry, BELOW_20MA trend → EARLY_EXIT_WARNING."""
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=97.0, invalidation=90.0,
                          trend="BELOW_20MA")
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "EARLY_EXIT_WARNING")

    def test_early_exit_warning_hostile_regime(self):
        """Below entry, PANIC regime → EARLY_EXIT_WARNING."""
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=96.0, invalidation=88.0,
                          regime="PANIC", trend="BELOW_20MA")
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "EARLY_EXIT_WARNING")

    def test_no_early_exit_if_not_deteriorating(self):
        """Below entry but not deteriorating → should not be EARLY_EXIT_WARNING."""
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=98.0, invalidation=90.0,
                          trend="BULLISH", regime="RISK_ON",
                          category="GOOD_ENTRY_CANDIDATE")
        result = self._classify(pos, cand)
        self.assertNotEqual(result["monitor_state"], "EARLY_EXIT_WARNING")

    # Rule 4: TAKE_PARTIAL_PROFIT_CONSIDER
    def test_take_partial_profit_target_hit(self):
        """Current price >= target → TAKE_PARTIAL_PROFIT_CONSIDER."""
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=122.0, target=120.0, invalidation=90.0)
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "TAKE_PARTIAL_PROFIT_CONSIDER")
        self.assertEqual(result["severity"], "caution")

    def test_take_partial_profit_large_gain_with_extension(self):
        """Large gain + high extension_penalty → TAKE_PARTIAL_PROFIT_CONSIDER."""
        pos = _position(entry_price=100.0)
        # 9% gain, extension_penalty=20 ≥ 15
        cand = _candidate(current_price=109.0, target=130.0, invalidation=90.0,
                          extension_penalty=20.0, stop_dist=5.0)
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "TAKE_PARTIAL_PROFIT_CONSIDER")

    def test_take_partial_profit_exactly_at_target(self):
        """current_price == target → TAKE_PARTIAL_PROFIT_CONSIDER."""
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=120.0, target=120.0, invalidation=90.0)
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "TAKE_PARTIAL_PROFIT_CONSIDER")

    # Rule 5: MOVE_RISK_TO_BREAKEVEN_CONSIDER
    def test_move_risk_to_breakeven(self):
        """Meaningful gain, halfway to target → MOVE_RISK_TO_BREAKEVEN_CONSIDER."""
        pos = _position(entry_price=100.0)
        # 8% gain; target=120 → halfway at 110; current=108 ≥ 110? No…
        # Let's use: entry=100, target=115, current=108 → halfway at 107.5
        cand = _candidate(current_price=108.0, target=115.0, invalidation=93.0,
                          stop_dist=3.0)
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "MOVE_RISK_TO_BREAKEVEN_CONSIDER")
        self.assertEqual(result["severity"], "info")

    def test_no_breakeven_if_below_halfway(self):
        """Gain but less than halfway to target → NOT MOVE_RISK_TO_BREAKEVEN."""
        pos = _position(entry_price=100.0)
        # entry=100, target=130 → halfway at 115; current=104 < 115
        cand = _candidate(current_price=104.0, target=130.0, invalidation=92.0,
                          stop_dist=3.0)
        result = self._classify(pos, cand)
        self.assertNotEqual(result["monitor_state"], "MOVE_RISK_TO_BREAKEVEN_CONSIDER")

    # Rule 6: HOLD_EXTEND_3_TO_5_DAYS
    def test_hold_extend_at_horizon_bullish(self):
        """At horizon days, positive return, BULLISH trend → HOLD_EXTEND."""
        # entry_date 5 days ago, planned_horizon 3-5d → at max (5 days)
        pos = _position(entry_price=100.0, entry_date=_date_ago(5),
                        planned_horizon="3-5d")
        # 4% gain, BULLISH, no deterioration, no event risk
        cand = _candidate(current_price=104.0, target=115.0, invalidation=93.0,
                          trend="BULLISH", extension_penalty=0.0)
        result = self._classify(pos, cand, _event_risk("clear"))
        self.assertEqual(result["monitor_state"], "HOLD_EXTEND_3_TO_5_DAYS")
        self.assertEqual(result["severity"], "info")

    def test_no_extend_if_deteriorating(self):
        """At horizon, positive but deteriorating → NOT HOLD_EXTEND."""
        pos = _position(entry_price=100.0, entry_date=_date_ago(5),
                        planned_horizon="3-5d")
        cand = _candidate(current_price=104.0, trend="BULLISH",
                          category="ROLLOVER_RISK")
        result = self._classify(pos, cand)
        self.assertNotEqual(result["monitor_state"], "HOLD_EXTEND_3_TO_5_DAYS")

    # Rule 7: REVIEW_MANUALLY_EVENT_RISK
    def test_review_event_risk_when_imminent(self):
        """Event risk flag = imminent → REVIEW_MANUALLY_EVENT_RISK."""
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=103.0, trend="BULLISH")
        result = self._classify(pos, cand, _event_risk("imminent"))
        self.assertEqual(result["monitor_state"], "REVIEW_MANUALLY_EVENT_RISK")
        self.assertEqual(result["severity"], "caution")

    def test_review_event_risk_when_unknown(self):
        """Event risk flag = unknown → REVIEW_MANUALLY_EVENT_RISK."""
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=103.0, trend="BULLISH")
        result = self._classify(pos, cand, _event_risk("unknown"))
        self.assertEqual(result["monitor_state"], "REVIEW_MANUALLY_EVENT_RISK")

    def test_sell_advised_takes_priority_over_event_risk(self):
        """SELL_ADVISED rule fires before REVIEW_EVENT_RISK even if both apply."""
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=85.0, invalidation=90.0)
        result = self._classify(pos, cand, _event_risk("imminent"))
        self.assertEqual(result["monitor_state"], "SELL_ADVISED_RISK_BROKEN")

    # Rule 8: HOLD_AS_PLANNED (default)
    def test_hold_as_planned_default(self):
        """No conditions met → HOLD_AS_PLANNED."""
        pos = _position(entry_price=100.0, entry_date=_date_ago(1),
                        planned_horizon="3-5d")
        cand = _candidate(current_price=102.0, target=120.0, invalidation=93.0,
                          trend="BULLISH", extension_penalty=0.0)
        result = self._classify(pos, cand, _event_risk("clear"))
        self.assertEqual(result["monitor_state"], "HOLD_AS_PLANNED")
        self.assertEqual(result["severity"], "info")


# ---------------------------------------------------------------------------
# Result structure
# ---------------------------------------------------------------------------

class TestClassificationResultStructure(unittest.TestCase):

    def _classify(self, **kw):
        from live.exit_discipline import classify_position_state
        pos = _position(**kw)
        cand = _candidate()
        return classify_position_state(pos, cand, _event_risk())

    def test_required_keys_present(self):
        result = self._classify()
        required = {
            "monitor_state", "severity", "exit_reason_code", "exit_reason_plain",
            "action_suggestion", "ticker", "entry_price", "current_price",
            "invalidation_price", "target_price", "holding_days",
            "planned_horizon", "unrealized_pnl_pct", "trend_state",
            "volume_state", "regime_state", "event_risk_flag",
        }
        for key in required:
            self.assertIn(key, result, f"Missing key: {key}")

    def test_pnl_pct_computed(self):
        from live.exit_discipline import classify_position_state
        pos = _position(entry_price=100.0)
        cand = _candidate(current_price=110.0)
        result = classify_position_state(pos, cand, _event_risk())
        self.assertAlmostEqual(result["unrealized_pnl_pct"], 10.0, places=1)

    def test_pnl_dollars_with_shares(self):
        from live.exit_discipline import classify_position_state
        pos = _position(entry_price=100.0, shares=50.0, avg_cost=100.0)
        cand = _candidate(current_price=110.0)
        result = classify_position_state(pos, cand, _event_risk())
        self.assertAlmostEqual(result["unrealized_pnl_dollars"], 500.0, places=2)

    def test_pnl_dollars_none_without_shares(self):
        from live.exit_discipline import classify_position_state
        pos = _position(entry_price=100.0, shares=None)
        cand = _candidate(current_price=110.0)
        result = classify_position_state(pos, cand, _event_risk())
        self.assertIsNone(result["unrealized_pnl_dollars"])

    def test_notifications_flag_false(self):
        """notifications_enabled field not in classification but is in logged events."""
        from live.exit_discipline import classify_position_state, build_exit_event
        pos = _position()
        cand = _candidate()
        ec = classify_position_state(pos, cand, _event_risk())
        event = build_exit_event(pos, ec)
        self.assertFalse(event["notifications_enabled"])


# ---------------------------------------------------------------------------
# Trim examples
# ---------------------------------------------------------------------------

class TestTrimExamples(unittest.TestCase):

    def test_trim_examples_correct(self):
        from live.exit_discipline import _trim_examples
        t = _trim_examples(100)
        self.assertEqual(t["trim_25_pct"], 25)
        self.assertEqual(t["trim_50_pct"], 50)
        self.assertEqual(t["sell_all"], 100)

    def test_trim_rounds_down(self):
        from live.exit_discipline import _trim_examples
        t = _trim_examples(93)
        self.assertEqual(t["trim_25_pct"], 23)   # floor(93 * 0.25) = 23
        self.assertEqual(t["trim_50_pct"], 46)   # floor(93 * 0.50) = 46

    def test_trim_none_for_zero_shares(self):
        from live.exit_discipline import _trim_examples
        self.assertIsNone(_trim_examples(0))

    def test_trim_none_for_no_shares(self):
        from live.exit_discipline import _trim_examples
        self.assertIsNone(_trim_examples(None))


# ---------------------------------------------------------------------------
# Event logging
# ---------------------------------------------------------------------------

class TestExitEventLogging(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False)
        tmp.close()
        self._log_path = Path(tmp.name)
        # Patch the EXIT_EVENT_LOG constant
        import live.exit_discipline as ed
        self._orig = ed.EXIT_EVENT_LOG
        ed.EXIT_EVENT_LOG = self._log_path

    def tearDown(self):
        import live.exit_discipline as ed
        ed.EXIT_EVENT_LOG = self._orig
        self._log_path.unlink(missing_ok=True)

    def _count_rows(self) -> int:
        if not self._log_path.exists():
            return 0
        return sum(1 for line in self._log_path.read_text().splitlines() if line.strip())

    def test_log_creates_file(self):
        from live.exit_discipline import classify_position_state, build_exit_event, log_exit_event
        pos = _position()
        ec = classify_position_state(pos, _candidate(), _event_risk())
        event = build_exit_event(pos, ec)
        log_exit_event(event)
        self.assertTrue(self._log_path.exists())

    def test_log_is_valid_jsonl(self):
        from live.exit_discipline import classify_position_state, build_exit_event, log_exit_event
        pos = _position()
        ec = classify_position_state(pos, _candidate(), _event_risk())
        event = build_exit_event(pos, ec)
        log_exit_event(event)
        rows = [json.loads(line) for line in self._log_path.read_text().splitlines() if line.strip()]
        self.assertEqual(len(rows), 1)
        self.assertIn("monitor_state", rows[0])
        self.assertIn("ticker", rows[0])

    def test_log_is_append_only(self):
        """Logging twice appends two rows — never overwrites."""
        from live.exit_discipline import classify_position_state, build_exit_event, log_exit_event
        pos = _position()
        ec = classify_position_state(pos, _candidate(), _event_risk())
        event = build_exit_event(pos, ec)
        log_exit_event(event)
        log_exit_event(event)  # second call
        self.assertEqual(self._count_rows(), 2)

    def test_log_contains_notifications_disabled(self):
        from live.exit_discipline import classify_position_state, build_exit_event, log_exit_event
        pos = _position()
        ec = classify_position_state(pos, _candidate(), _event_risk())
        event = build_exit_event(pos, ec)
        log_exit_event(event)
        row = json.loads(self._log_path.read_text().strip())
        self.assertFalse(row["notifications_enabled"])

    def test_log_contains_logged_from_field(self):
        from live.exit_discipline import classify_position_state, build_exit_event, log_exit_event
        pos = _position()
        ec = classify_position_state(pos, _candidate(), _event_risk())
        event = build_exit_event(pos, ec, logged_from="morning-brief")
        log_exit_event(event)
        row = json.loads(self._log_path.read_text().strip())
        self.assertEqual(row["logged_from"], "morning-brief")

    def test_log_failure_does_not_raise(self):
        """log_exit_event must never raise even with a bad path."""
        import live.exit_discipline as ed
        ed.EXIT_EVENT_LOG = Path("/nonexistent/path/that/cannot/be/created.jsonl")
        from live.exit_discipline import classify_position_state, build_exit_event, log_exit_event
        pos = _position()
        ec = classify_position_state(pos, _candidate(), _event_risk())
        event = build_exit_event(pos, ec)
        log_exit_event(event)  # must not raise


# ---------------------------------------------------------------------------
# Format output: --brief hides codes, --debug shows codes
# ---------------------------------------------------------------------------

class TestFormatPositionLines(unittest.TestCase):

    def _format(self, state: str, debug: bool) -> str:
        from live.exit_discipline import classify_position_state, format_position_lines
        pos = _position(entry_price=100.0)
        cand_kwargs = {}
        if state == "SELL_ADVISED_RISK_BROKEN":
            cand_kwargs = {"current_price": 85.0, "invalidation": 90.0}
        elif state == "HOLD_AS_PLANNED":
            cand_kwargs = {"current_price": 102.0}
        ec = classify_position_state(pos, _candidate(**cand_kwargs), _event_risk())
        # Force the state for non-obvious cases
        ec["monitor_state"] = state
        lines = format_position_lines(ec, debug=debug)
        return "\n".join(lines)

    def test_brief_hides_raw_reason_codes(self):
        """--brief output must NOT contain internal code keywords."""
        text = self._format("SELL_ADVISED_RISK_BROKEN", debug=False)
        # Should NOT see these raw code patterns
        self.assertNotIn("exit_reason_code:", text)
        self.assertNotIn("internal_category:", text)
        self.assertNotIn("is_deteriorating:", text)
        self.assertNotIn("extension_penalty:", text)

    def test_brief_contains_plain_english(self):
        """--brief output contains plain-English guidance."""
        text = self._format("SELL_ADVISED_RISK_BROKEN", debug=False)
        # Should contain human-readable guidance
        self.assertIn("exit or reduce risk", text.lower())

    def test_debug_shows_raw_reason_codes(self):
        """--debug output includes raw code fields."""
        text = self._format("SELL_ADVISED_RISK_BROKEN", debug=True)
        self.assertIn("exit_reason_code:", text)
        self.assertIn("monitor_state:", text)
        self.assertIn("internal_category:", text)

    def test_debug_shows_internal_fields(self):
        text = self._format("HOLD_AS_PLANNED", debug=True)
        self.assertIn("is_deteriorating:", text)
        self.assertIn("trend:", text)
        self.assertIn("regime:", text)


# ---------------------------------------------------------------------------
# Severity ordering
# ---------------------------------------------------------------------------

class TestSeverityOrdering(unittest.TestCase):

    def test_sell_advised_lowest_order_value(self):
        """sell_advised must sort before warning, caution, info."""
        from live.exit_discipline import SEVERITY_ORDER
        self.assertLess(SEVERITY_ORDER["sell_advised"], SEVERITY_ORDER["warning"])
        self.assertLess(SEVERITY_ORDER["warning"], SEVERITY_ORDER["caution"])
        self.assertLess(SEVERITY_ORDER["caution"], SEVERITY_ORDER["info"])

    def test_all_states_have_severity(self):
        from live.exit_discipline import MONITOR_STATES, SEVERITY_FOR_STATE
        for state in MONITOR_STATES:
            self.assertIn(state, SEVERITY_FOR_STATE, f"Missing severity for {state}")

    def test_all_states_have_plain_reason(self):
        from live.exit_discipline import MONITOR_STATES, PLAIN_REASON
        for state in MONITOR_STATES:
            self.assertIn(state, PLAIN_REASON, f"Missing plain reason for {state}")
            self.assertTrue(PLAIN_REASON[state].strip())

    def test_all_states_have_action_suggestion(self):
        from live.exit_discipline import MONITOR_STATES, ACTION_SUGGESTION
        for state in MONITOR_STATES:
            self.assertIn(state, ACTION_SUGGESTION, f"Missing action for {state}")


# ---------------------------------------------------------------------------
# Morning brief: active positions shown first (structural test)
# ---------------------------------------------------------------------------

class TestMorningBriefActivePositionsFirst(unittest.TestCase):

    def test_active_positions_section_before_actionable_watch(self):
        """ACTIVE POSITIONS section must appear before ACTIONABLE WATCH in brief text."""
        from live.morning_brief import format_brief_text
        brief = {
            "generated_at": "2026-05-25T00:00:00",
            "morning_summary": {
                "actionable_count": 1,
                "watch_wait_count": 0,
                "avoid_warning_count": 0,
                "best_current_opportunity": "AAPL",
                "main_market_warning": None,
            },
            "stable_v1_behavior_summary": [],
            "active_positions": [],
            "actionable_watch": [],
            "watch_wait": [],
            "do_not_chase": [],
            "hidden_default_count": 0,
            "all_actionable_watch_names": ["AAPL"],
            "top_watch_wait_names": [],
            "do_not_chase_warnings": [],
        }
        text = format_brief_text(brief)
        pos_idx = text.index("ACTIVE POSITIONS")
        aw_idx = text.index("ACTIONABLE WATCH")
        self.assertLess(pos_idx, aw_idx,
                        "ACTIVE POSITIONS section must appear before ACTIONABLE WATCH")

    def test_no_active_positions_says_no_tracked(self):
        from live.morning_brief import format_brief_text
        brief = {
            "generated_at": "2026-05-25T00:00:00",
            "morning_summary": {},
            "stable_v1_behavior_summary": [],
            "active_positions": [],
            "actionable_watch": [],
            "watch_wait": [],
            "do_not_chase": [],
            "hidden_default_count": 0,
            "all_actionable_watch_names": [],
            "top_watch_wait_names": [],
            "do_not_chase_warnings": [],
        }
        text = format_brief_text(brief)
        self.assertIn("No tracked active positions", text)


# ---------------------------------------------------------------------------
# Horizon parsing
# ---------------------------------------------------------------------------

class TestParseHorizonDays(unittest.TestCase):

    def _parse(self, text: str) -> tuple[int, int]:
        from live.exit_discipline import _parse_horizon_days
        return _parse_horizon_days(text)

    def test_range_format(self):
        self.assertEqual(self._parse("3-5d"), (3, 5))

    def test_range_with_words(self):
        self.assertEqual(self._parse("1-3 trading days"), (1, 3))

    def test_single_day(self):
        self.assertEqual(self._parse("5d"), (5, 5))

    def test_single_no_suffix(self):
        self.assertEqual(self._parse("5"), (5, 5))

    def test_garbage_returns_default(self):
        self.assertEqual(self._parse("open holding"), (1, 3))


# ---------------------------------------------------------------------------
# Open-plan specific behaviour (Rule 6 guard + HOLD_AS_PLANNED language)
# ---------------------------------------------------------------------------

class TestOpenPlanBehaviour(unittest.TestCase):

    def _classify(self, pos, cand, er=None):
        from live.exit_discipline import classify_position_state
        return classify_position_state(pos, cand, er or _event_risk())

    def test_rule6_never_fires_for_open_holding(self):
        """Open holdings with BULLISH trend and profit must NOT produce HOLD_EXTEND_3_TO_5_DAYS."""
        pos = _position(entry_price=100.0, entry_date=_date_ago(10),
                        planned_horizon="open holding")
        # All conditions for Rule 6 satisfied except the plan type
        cand = _candidate(current_price=106.0, trend="BULLISH",
                          extension_penalty=0.0, category="GOOD_ENTRY_CANDIDATE",
                          target=None)
        result = self._classify(pos, cand)
        self.assertNotEqual(result["monitor_state"], "HOLD_EXTEND_3_TO_5_DAYS")

    def test_hold_as_planned_open_uses_honest_language(self):
        """HOLD_AS_PLANNED for an open holding must NOT say 'within the expected window'."""
        pos = _position(entry_price=100.0, entry_date=_date_ago(5),
                        planned_horizon="open holding")
        cand = _candidate(current_price=103.0, trend="BULLISH",
                          extension_penalty=0.0, category="GOOD_ENTRY_CANDIDATE",
                          target=None)
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "HOLD_AS_PLANNED")
        self.assertNotIn("expected window", result["exit_reason_plain"])
        self.assertIn("No fixed time window", result["exit_reason_plain"])

    def test_open_holding_never_fires_plan_expired(self):
        """'open holding' has no time window — plan-expiry must never fire even long after."""
        pos = _position(entry_price=100.0, entry_date=_date_ago(365),
                        planned_horizon="open holding")
        cand = _candidate(current_price=100.5, invalidation=90.0, trend="BELOW_20MA")
        result = self._classify(pos, cand)
        self.assertNotEqual(result["monitor_state"], "PLAN_EXPIRED_NO_FOLLOW_THROUGH")

    def test_open_holding_large_gain_alone_does_not_trim(self):
        """Large cost-basis gain alone must NOT trigger trim for an open/legacy holding."""
        pos = _position(entry_price=100.0, entry_date=_date_ago(500),
                        planned_horizon="open holding")
        cand = _candidate(current_price=175.0, invalidation=120.0,
                          extension_penalty=20.0, target=None,
                          trend="BULLISH", category="GOOD_ENTRY_CANDIDATE")
        result = self._classify(pos, cand)
        self.assertNotEqual(result["monitor_state"], "TAKE_PARTIAL_PROFIT_CONSIDER")

    def test_open_holding_technical_breakdown_triggers_trim(self):
        """Genuine technical deterioration AND overextension → TAKE_PARTIAL_PROFIT."""
        pos = _position(entry_price=100.0, entry_date=_date_ago(400),
                        planned_horizon="open holding")
        cand = _candidate(current_price=175.0, invalidation=120.0,
                          extension_penalty=20.0, target=None,
                          category="ROLLOVER_RISK", trend="BELOW_20MA")
        result = self._classify(pos, cand)
        self.assertEqual(result["monitor_state"], "TAKE_PARTIAL_PROFIT_CONSIDER")
        self.assertNotIn("planned target", result["exit_reason_plain"])
        self.assertIn("entry cost", result["exit_reason_plain"])


if __name__ == "__main__":
    unittest.main()
