#!/usr/bin/env python3
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]


def run(cmd, cwd, check=True):
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, check=check)


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def setup_root(base: Path, change_class="config-only", history=3, approved=True, plan=True):
    root = base / "market-signal-assistant"
    shutil.copytree(SRC / "scripts", root / "scripts")
    (root / "config").mkdir(parents=True, exist_ok=True)
    write_json(root / "config" / "sentinel_policy.json", {"threshold": 1})
    write_json(root / "config" / "invariants.json", [{"name": "x", "max": 1}])
    pid = "proposal-test"
    proposal = {
        "schema_version": "sentinel_proposal.v2",
        "proposal_id": pid,
        "ok_to_auto_apply": False,
        "manual_review_required": True,
        "findings": [{"kind": "ratio_drift", "metric": "watch_ratio", "change_class": change_class}],
    }
    write_json(root / "proposals" / f"{pid}.json", proposal)
    write_json(root / "proposals" / "patches" / pid / "manifest.json", {
        "schema_version": "sentinel_patch_manifest.v1",
        "proposal_id": pid,
        "dry_run_only": True,
        "apply_supported": False,
        "risk_classes": [change_class],
    })
    if approved:
        write_json(root / "reviews" / f"review-{pid}-1.json", {
            "schema_version": "msa.review_record.v1",
            "proposal_id": pid,
            "decision": "approved",
            "manual_review_required": True,
            "auto_apply_allowed": False,
            "apply_supported": False,
        })
    for i in range(history):
        write_json(root / "outcomes" / f"outcome-hist-{i}.json", {
            "schema_version": "msa.outcome_record.v1",
            "proposal_id": f"hist-{i}",
            "outcome": "accepted",
            "tests_passed": True,
            "change_classes": [change_class],
            "manual_review_required": True,
            "auto_apply_allowed": False,
            "apply_supported": True,
        })
    if plan:
        write_json(root / "proposals" / "patches" / pid / "candidate_policy.json", {"threshold": 2})
        source_hash = __import__("hashlib").sha256((root / "proposals" / "patches" / pid / "candidate_policy.json").read_bytes()).hexdigest()
        target_hash = __import__("hashlib").sha256((root / "config" / "sentinel_policy.json").read_bytes()).hexdigest()
        write_json(root / "proposals" / "patches" / pid / "apply_plan.json", {
            "schema_version": "msa.apply_plan.v1",
            "proposal_id": pid,
            "manual_review_required": True,
            "apply_supported": True,
            "operations": [{
                "op": "replace_file",
                "target_path": "config/sentinel_policy.json",
                "source_path": f"proposals/patches/{pid}/candidate_policy.json",
                "target_sha256_before": target_hash,
                "source_sha256": source_hash,
            }],
        })
    return root, pid


def main() -> int:
    results = []
    with tempfile.TemporaryDirectory(prefix="msa-v5-tests-") as td:
        base = Path(td)

        root, pid = setup_root(base / "case1")
        out = run([sys.executable, "scripts/apply_gate_v5.py", "--root", str(root), "evaluate", "--proposal", f"proposals/{pid}.json"], root).stdout
        ev = json.loads(out)
        results.append(("eligible_with_approved_safe_history_plan", ev["eligible"] is True))

        root2, pid2 = setup_root(base / "case2", change_class="algorithm-change")
        ev2 = json.loads(run([sys.executable, "scripts/apply_gate_v5.py", "--root", str(root2), "evaluate", "--proposal", f"proposals/{pid2}.json"], root2).stdout)
        results.append(("refuses_algorithm_change", ev2["eligible"] is False and any("algorithm" in r for r in ev2["reasons"])))

        root3, pid3 = setup_root(base / "case3", history=1)
        ev3 = json.loads(run([sys.executable, "scripts/apply_gate_v5.py", "--root", str(root3), "evaluate", "--proposal", f"proposals/{pid3}.json"], root3).stdout)
        results.append(("refuses_low_history", ev3["eligible"] is False and any("minimum successful history" in r for r in ev3["reasons"])))

        root4, pid4 = setup_root(base / "case4", approved=False)
        ev4 = json.loads(run([sys.executable, "scripts/apply_gate_v5.py", "--root", str(root4), "evaluate", "--proposal", f"proposals/{pid4}.json"], root4).stdout)
        results.append(("refuses_without_approved_review", ev4["eligible"] is False and any("approved human review" in r for r in ev4["reasons"])))

        root5, pid5 = setup_root(base / "case5")
        proc = run([sys.executable, "scripts/apply_gate_v5.py", "--root", str(root5), "execute", "--proposal", f"proposals/{pid5}.json", "--test", "python3 -m py_compile scripts/apply_gate_v5.py"], root5, check=False)
        results.append(("execute_requires_flag", proc.returncode != 0 and "requires --allow-controlled-apply" in (proc.stderr + proc.stdout)))

        root6, pid6 = setup_root(base / "case6")
        proc6 = run([sys.executable, "scripts/apply_gate_v5.py", "--root", str(root6), "execute", "--proposal", f"proposals/{pid6}.json", "--allow-controlled-apply", "--test", "python3 -m py_compile scripts/apply_gate_v5.py"], root6, check=False)
        new_policy = json.loads((root6 / "config" / "sentinel_policy.json").read_text())
        runs = list((root6 / "apply-gate" / "runs").glob("*.json"))
        results.append(("controlled_apply_succeeds_and_records", proc6.returncode == 0 and new_policy["threshold"] == 2 and len(runs) == 1))

        root7, pid7 = setup_root(base / "case7")
        bad = root7 / "proposals" / "patches" / pid7 / "candidate_policy.json"
        bad.write_text("{bad json", encoding="utf-8")
        ev7 = json.loads(run([sys.executable, "scripts/apply_gate_v5.py", "--root", str(root7), "evaluate", "--proposal", f"proposals/{pid7}.json"], root7).stdout)
        results.append(("refuses_invalid_json_source", ev7["eligible"] is False and any("source JSON invalid" in r for r in ev7["reasons"])))

    failed = [name for name, ok in results if not ok]
    for name, ok in results:
        print(("PASS" if ok else "FAIL") + " " + name)
    print(f"PASS {len(results)-len(failed)}/{len(results)} apply gate v5 tests")
    return 1 if failed else 0

if __name__ == "__main__":
    raise SystemExit(main())
