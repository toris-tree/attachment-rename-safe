#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ALGORITHM_CLASSES = {"algorithm-change", "mixed"}
SAFE_CLASSES = {"config-only", "narrative-only", "invariant-only"}


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def latest(root: Path, directory: str, pattern: str) -> Path:
    paths = sorted((root / directory).glob(pattern))
    if not paths:
        raise SystemExit(f"no files match {directory}/{pattern}")
    return paths[-1]


def digest_obj(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def proposal_id_from_path(path: Path) -> str:
    stem = path.stem
    return stem if stem else f"proposal-{int(time.time())}"


def normalize_evidence(finding: dict[str, Any]) -> list[dict[str, Any]]:
    evidence = finding.get("evidence") or []
    if not isinstance(evidence, list):
        return []
    out: list[dict[str, Any]] = []
    for item in evidence:
        if isinstance(item, dict):
            out.append(item)
    return out


def infer_change_class(finding: dict[str, Any]) -> str:
    kind = str(finding.get("kind", ""))
    metric = str(finding.get("metric", ""))
    if kind == "drift_history_low":
        return "narrative-only"
    if kind == "invariant_violation":
        return "invariant-only"
    if kind in {"count_drift", "ratio_drift"}:
        return "config-only"
    if "algorithm" in kind or "score" in metric or "signal" in metric:
        return "algorithm-change"
    return "config-only"


def target_for_change(change_class: str, finding: dict[str, Any]) -> str:
    if change_class == "narrative-only":
        return "reports/"
    if change_class == "invariant-only":
        return "config/invariants.json"
    if change_class == "algorithm-change":
        return "scripts/"
    return "config/sentinel_policy.json"


def cause_hypothesis(finding: dict[str, Any], change_class: str) -> str:
    kind = str(finding.get("kind", "unknown"))
    metric = str(finding.get("metric", "sentinel"))
    if kind == "drift_history_low":
        return "Not enough prior reports exist to establish a stable drift baseline. Continue observing before changing thresholds."
    if kind == "invariant_violation":
        return f"The current cycle violated an explicit invariant for {metric}; review whether the invariant threshold or upstream input shape is wrong before changing logic."
    if kind in {"count_drift", "ratio_drift"}:
        return f"The {metric} distribution changed versus history. This may be market regime movement, input-shape drift, or an overly tight Sentinel threshold; do not change signal logic from this finding alone."
    if change_class == "algorithm-change":
        return "The finding may require algorithm review. This candidate is evidence-only and cannot be auto-applied."
    return "The finding needs manual review with supporting evidence before any bounded config or narrative change."


def candidate_fix(change_class: str, target_file: str, finding: dict[str, Any]) -> dict[str, Any]:
    metric = str(finding.get("metric", "sentinel"))
    if change_class == "config-only":
        return {
            "type": "dry_run_config_review",
            "target_file": target_file,
            "intent": f"Review Sentinel threshold/policy for {metric}; no automatic value is selected.",
            "allowed_next_action": "manual edit only after evidence review",
            "forbidden_next_action": "do not change scoring/regime/signal code",
        }
    if change_class == "invariant-only":
        return {
            "type": "dry_run_invariant_review",
            "target_file": target_file,
            "intent": f"Review invariant for {metric}; preserve algorithm behavior unless separately approved.",
            "allowed_next_action": "manual invariant edit only after evidence review",
            "forbidden_next_action": "do not relax invariant to hide a real failure",
        }
    if change_class == "narrative-only":
        return {
            "type": "dry_run_observation_note",
            "target_file": target_file,
            "intent": "Record observation; gather more history before corrective action.",
            "allowed_next_action": "append report note only",
            "forbidden_next_action": "do not modify policy or algorithm",
        }
    return {
        "type": "dry_run_algorithm_review",
        "target_file": target_file,
        "intent": "Algorithm-related review candidate. Evidence only; no patch operation is generated.",
        "allowed_next_action": "manual design review only",
        "forbidden_next_action": "no auto-apply and no generated code mutation",
    }


def build_candidate(proposal: dict[str, Any], finding: dict[str, Any], index: int, patch_dir: Path) -> dict[str, Any]:
    evidence = normalize_evidence(finding)
    change_class = infer_change_class(finding)
    target_file = target_for_change(change_class, finding)
    risk_class = "algorithm-change" if change_class == "algorithm-change" else change_class
    candidate = {
        "schema_version": "sentinel_patch_candidate.v1",
        "created_at": utc_now(),
        "dry_run_only": True,
        "apply_supported": False,
        "ok_to_auto_apply": False,
        "manual_review_required": True,
        "source_proposal": proposal.get("source_proposal") or proposal.get("source_report") or "unknown",
        "finding_index": index,
        "finding_kind": finding.get("kind", "unknown"),
        "metric": finding.get("metric"),
        "severity": finding.get("severity"),
        "confidence": finding.get("confidence"),
        "change_class": change_class,
        "risk_class": risk_class,
        "algorithm_logic_changed": False,
        "target_file": target_file,
        "evidence_rows": evidence,
        "evidence_digest": digest_obj(evidence),
        "cause_hypothesis": cause_hypothesis(finding, change_class),
        "candidate_fix": candidate_fix(change_class, target_file, finding),
        "test_plan": [
            "python3 scripts/validate_sentinel_artifacts.py --latest",
            "python3 scripts/proposal_engine_v3.py --latest --root .",
            "python3 tests/run_proposal_engine_v3_tests.py",
            "confirm dry_run_only=true and apply_supported=false in every patch candidate",
        ],
    }
    filename = f"finding-{index:03d}-{str(finding.get('kind','unknown')).replace('/','_')}.candidate.json"
    candidate_path = patch_dir / filename
    candidate["candidate_path"] = str(candidate_path)
    return candidate


def generate(proposal_path: Path, root: Path = ROOT) -> Path:
    proposal = read_json(proposal_path)
    if proposal.get("ok_to_auto_apply") is not False:
        raise SystemExit("refusing unsafe proposal: ok_to_auto_apply must be false")
    if proposal.get("manual_review_required") is not True:
        raise SystemExit("refusing unsafe proposal: manual_review_required must be true")
    findings = proposal.get("findings") or []
    if not isinstance(findings, list):
        raise SystemExit("invalid proposal: findings must be a list")

    pid = proposal_id_from_path(proposal_path)
    patch_dir = root / "proposals" / "patches" / pid
    patch_dir.mkdir(parents=True, exist_ok=True)

    candidates: list[dict[str, Any]] = []
    for idx, finding in enumerate(findings):
        if not isinstance(finding, dict):
            continue
        candidate = build_candidate(proposal, finding, idx, patch_dir)
        write_json(Path(candidate["candidate_path"]), candidate)
        candidates.append(candidate)

    manifest = {
        "schema_version": "sentinel_patch_manifest.v1",
        "created_at": utc_now(),
        "dry_run_only": True,
        "apply_supported": False,
        "ok_to_auto_apply": False,
        "manual_review_required": True,
        "source_proposal_path": str(proposal_path),
        "candidate_count": len(candidates),
        "candidate_paths": [c["candidate_path"] for c in candidates],
        "risk_classes": sorted({str(c["risk_class"]) for c in candidates}),
        "algorithm_candidate_count": sum(1 for c in candidates if c["risk_class"] in ALGORITHM_CLASSES),
        "notes": [
            "Patch candidates are evidence packages, not executable patches.",
            "There is intentionally no apply path in this engine.",
            "Algorithm-change candidates require manual review and separate approval.",
        ],
    }
    manifest_path = patch_dir / "manifest.json"
    write_json(manifest_path, manifest)
    return manifest_path


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate dry-run Sentinel V3 patch candidates from a validated proposal.")
    ap.add_argument("--root", default=str(ROOT), help="market-signal-assistant project root")
    ap.add_argument("--proposal", help="proposal JSON path")
    ap.add_argument("--latest", action="store_true", help="use latest proposals/proposal-*.json")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    proposal_path = latest(root, "proposals", "proposal-*.json") if args.latest else Path(args.proposal or "")
    if not proposal_path:
        raise SystemExit("use --latest or --proposal")
    manifest = generate(proposal_path.resolve(), root)
    print(f"patch_manifest={manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
