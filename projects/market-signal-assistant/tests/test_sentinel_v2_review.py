from __future__ import annotations

import json
from pathlib import Path

from sentinel import v2_review


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def base_report(ts: int, findings=None, blockers=0):
    return {
        "ts": ts,
        "tests": {"rc": 0, "out": "", "err": ""},
        "scan": {"rc": 0, "out": "[]", "err": ""},
        "findings": findings or [],
        "metrics": {
            "final_states": {"WATCH": 1},
            "blockers_total": blockers,
            "suppressed_count": 0,
            "actionable_golden_count": 0,
        },
    }


def test_single_blocker_spike_writes_packet_but_does_not_escalate(tmp_path):
    root = tmp_path
    write_json(root / "config" / "sentinel_v2_policy.json", v2_review.DEFAULT_POLICY | {
        "rules": {
            "blocker_spike": {
                "severity": "medium",
                "action_required": False,
                "persistence_required": 2,
                "intent": "review blockers",
            }
        }
    })
    write_json(root / "reports" / "cycle-1.json", base_report(1, [], 0))
    write_json(root / "reports" / "cycle-2.json", base_report(2, ["drift: blocker_spike blockers_total 0->2"], 2))
    packet = v2_review.build_review(root)
    assert packet["action_required"] is False
    assert packet["items"][0]["normalized"] == "blocker_spike"
    assert packet["items"][0]["persistent"] is False
    assert v2_review.format_escalation(packet) == ""


def test_tests_failed_escalates_immediately(tmp_path):
    root = tmp_path
    write_json(root / "config" / "sentinel_v2_policy.json", v2_review.DEFAULT_POLICY | {
        "rules": {
            "tests_failed": {
                "severity": "critical",
                "action_required": True,
                "persistence_required": 1,
                "intent": "fix tests",
            }
        }
    })
    r = base_report(1, ["tests_failed"], 0)
    r["tests"] = {"rc": 1, "out": "", "err": "boom"}
    write_json(root / "reports" / "cycle-1.json", r)
    packet = v2_review.build_review(root)
    assert packet["action_required"] is True
    msg = v2_review.format_escalation(packet)
    assert "Sentinel 2.0 review needed" in msg
    assert "tests_failed" in msg


def test_repeated_actionable_drift_escalates_when_policy_requires_persistence(tmp_path):
    root = tmp_path
    write_json(root / "config" / "sentinel_v2_policy.json", v2_review.DEFAULT_POLICY | {
        "rules": {
            "golden_disappeared": {
                "severity": "medium",
                "action_required": True,
                "persistence_required": 2,
                "intent": "check over suppression",
            }
        }
    })
    finding = "drift: golden_disappeared actionable_golden_count 1->0"
    write_json(root / "reports" / "cycle-1.json", base_report(1, [finding], 0))
    write_json(root / "reports" / "cycle-2.json", base_report(2, [finding], 0))
    packet = v2_review.build_review(root)
    assert packet["action_required"] is True
    assert packet["items"][0]["consecutive_reports"] == 2
