from __future__ import annotations

import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import sentinel_hardened as s  # noqa: E402


def write_rows(path: Path, rows: list[dict[str, object]]) -> None:
    keys = sorted({k for row in rows for k in row})
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def seed_history(root: Path, counts: dict[str, int], total: int = 10, n: int = 3) -> None:
    (root / "reports").mkdir(parents=True, exist_ok=True)
    ratios = {
        "blocker_ratio": counts.get("blockers", 0) / total,
        "suppressed_ratio": counts.get("suppressed", 0) / total,
        "actionable_golden_ratio": counts.get("actionable_golden", 0) / total,
        "watch_ratio": counts.get("watch", 0) / total,
    }
    for i in range(n):
        (root / "reports" / f"cycle-000{i}.json").write_text(json.dumps({
            "schema_version": "sentinel_report.v2",
            "created_at": "2026-01-01T00:00:00Z",
            "status": "OK",
            "summary": {},
            "metrics": {"total": total, "counts": counts, "ratios": ratios},
            "findings": [],
        }), encoding="utf-8")


def setup_root(tmp_path: Path) -> Path:
    root = tmp_path
    for d in ["schemas", "config", "reports", "proposals"]:
        (root / d).mkdir(parents=True, exist_ok=True)
    for name in ["report_schema.json", "proposal_schema.json"]:
        (root / "schemas" / name).write_text((ROOT / "schemas" / name).read_text(encoding="utf-8"), encoding="utf-8")
    (root / "config" / "sentinel_policy.json").write_text(json.dumps({
        "min_history_reports": 3,
        "ratio_drift_thresholds": {"watch_ratio": 0.25, "suppressed_ratio": 0.20, "actionable_golden_ratio": 0.10, "blocker_ratio": 0.10},
        "count_drift_thresholds": {"blockers": 3, "suppressed": 5, "actionable_golden": 2, "watch": 5},
        "max_evidence_rows_per_finding": 5,
        "auto_apply_enabled": False,
    }), encoding="utf-8")
    return root


def test_report_and_proposal_schema_and_auto_apply_false(tmp_path: Path) -> None:
    root = setup_root(tmp_path)
    seed_history(root, {"blockers": 0, "suppressed": 0, "actionable_golden": 0, "watch": 1})
    inp = root / "rows.csv"
    write_rows(inp, [{"symbol": "AAA", "watch": "true"}, {"symbol": "BBB", "status": "ignore"}])
    report, proposal = s.run(inp, root)
    r = json.loads(report.read_text(encoding="utf-8"))
    p = json.loads(proposal.read_text(encoding="utf-8"))
    assert r["schema_version"] == "sentinel_report.v2"
    assert p["schema_version"] == "sentinel_proposal.v2"
    assert p["ok_to_auto_apply"] is False
    assert p["manual_review_required"] is True


def test_minimum_history_guard_marks_low_confidence(tmp_path: Path) -> None:
    root = setup_root(tmp_path)
    inp = root / "rows.csv"
    write_rows(inp, [{"symbol": "AAA", "watch": "true"}])
    report, _ = s.run(inp, root)
    r = json.loads(report.read_text(encoding="utf-8"))
    assert any(f["kind"] == "drift_history_low" and f["confidence"] == "low" for f in r["findings"])


def test_ratio_drift_and_evidence_blocks(tmp_path: Path) -> None:
    root = setup_root(tmp_path)
    seed_history(root, {"blockers": 0, "suppressed": 0, "actionable_golden": 0, "watch": 0}, total=10)
    inp = root / "rows.csv"
    write_rows(inp, [{"symbol": f"W{i}", "watch": "true"} for i in range(8)] + [{"symbol": "N"}])
    report, _ = s.run(inp, root)
    r = json.loads(report.read_text(encoding="utf-8"))
    ratio_findings = [f for f in r["findings"] if f.get("kind") == "ratio_drift" and f.get("metric") == "watch_ratio"]
    assert ratio_findings
    assert ratio_findings[0]["evidence"]
    assert ratio_findings[0]["evidence"][0]["symbol"].startswith("W")


def test_invariant_violation_generates_invariant_proposal(tmp_path: Path) -> None:
    root = setup_root(tmp_path)
    seed_history(root, {"blockers": 0, "suppressed": 0, "actionable_golden": 0, "watch": 0}, total=10)
    (root / "config" / "invariants.json").write_text(json.dumps({"limits": {"max_actionable_golden": 0}}), encoding="utf-8")
    inp = root / "rows.csv"
    write_rows(inp, [{"symbol": "GOLD", "actionable": "true", "golden": "true"}])
    report, proposal = s.run(inp, root)
    r = json.loads(report.read_text(encoding="utf-8"))
    p = json.loads(proposal.read_text(encoding="utf-8"))
    assert any(f["kind"] == "invariant_violation" for f in r["findings"])
    assert any(c["change_class"] == "invariant-only" for c in p["changes"])
    assert p["ok_to_auto_apply"] is False


def test_algorithm_change_classification_never_auto_apply() -> None:
    changes = [{"target_file": "scripts/signal_engine.py", "change_class": "algorithm-change"}]
    risk = s.classify_risk(changes, {"algorithm_change_paths": ["scripts/signal"]})
    proposal = s.build_proposal({"findings": [], "source": {}}, {"algorithm_change_paths": ["scripts/signal"]})
    assert risk == "algorithm-change"
    assert proposal["ok_to_auto_apply"] is False
