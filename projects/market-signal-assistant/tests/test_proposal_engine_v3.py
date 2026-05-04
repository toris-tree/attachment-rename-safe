from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import proposal_engine_v3 as p  # noqa: E402


def write_proposal(root: Path, findings: list[dict]) -> Path:
    (root / "proposals").mkdir(parents=True, exist_ok=True)
    path = root / "proposals" / "proposal-test.json"
    path.write_text(json.dumps({
        "schema_version": "sentinel_proposal.v2",
        "created_at": "2026-01-01T00:00:00Z",
        "ok_to_auto_apply": False,
        "manual_review_required": True,
        "risk_class": "config-only",
        "source_report": "reports/cycle-test.json",
        "findings": findings,
        "changes": [],
        "test_plan": [],
    }), encoding="utf-8")
    return path


def test_generates_manifest_and_candidate_files(tmp_path: Path) -> None:
    proposal = write_proposal(tmp_path, [{
        "kind": "ratio_drift",
        "metric": "watch_ratio",
        "severity": "warn",
        "confidence": "normal",
        "evidence": [{"row_index": 0, "symbol": "AAA"}],
    }])
    manifest_path = p.generate(proposal, tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["dry_run_only"] is True
    assert manifest["apply_supported"] is False
    assert manifest["candidate_count"] == 1
    candidate = json.loads(Path(manifest["candidate_paths"][0]).read_text(encoding="utf-8"))
    assert candidate["change_class"] == "config-only"
    assert candidate["evidence_rows"][0]["symbol"] == "AAA"
    assert candidate["algorithm_logic_changed"] is False


def test_refuses_auto_apply_true(tmp_path: Path) -> None:
    proposal = write_proposal(tmp_path, [])
    obj = json.loads(proposal.read_text(encoding="utf-8"))
    obj["ok_to_auto_apply"] = True
    proposal.write_text(json.dumps(obj), encoding="utf-8")
    try:
        p.generate(proposal, tmp_path)
    except SystemExit as e:
        assert "ok_to_auto_apply" in str(e)
    else:
        raise AssertionError("expected unsafe proposal refusal")


def test_invariant_finding_maps_to_invariant_only(tmp_path: Path) -> None:
    proposal = write_proposal(tmp_path, [{
        "kind": "invariant_violation",
        "metric": "actionable_golden",
        "severity": "fail",
        "confidence": "high",
        "evidence": [{"row_index": 2, "symbol": "GOLD"}],
    }])
    manifest_path = p.generate(proposal, tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    candidate = json.loads(Path(manifest["candidate_paths"][0]).read_text(encoding="utf-8"))
    assert candidate["change_class"] == "invariant-only"
    assert candidate["target_file"] == "config/invariants.json"
    assert candidate["ok_to_auto_apply"] is False


def test_algorithm_finding_has_no_apply_path(tmp_path: Path) -> None:
    proposal = write_proposal(tmp_path, [{
        "kind": "algorithm_review",
        "metric": "signal_score",
        "severity": "warn",
        "confidence": "low",
        "evidence": [{"row_index": 1, "symbol": "SIG"}],
    }])
    manifest_path = p.generate(proposal, tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    candidate = json.loads(Path(manifest["candidate_paths"][0]).read_text(encoding="utf-8"))
    assert candidate["change_class"] == "algorithm-change"
    assert candidate["risk_class"] == "algorithm-change"
    assert candidate["apply_supported"] is False
    assert candidate["manual_review_required"] is True
    assert candidate["algorithm_logic_changed"] is False
