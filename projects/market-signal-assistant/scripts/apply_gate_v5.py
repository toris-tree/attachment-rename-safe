#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_CHANGE_CLASSES = {"config-only", "invariant-only"}
FORBIDDEN_CHANGE_CLASSES = {"algorithm-change", "algorithm_change", "mixed"}
ALLOWED_TARGETS = {
    "config/invariants.json",
    "config/sentinel_policy.json",
}
RUNS_DIR = ROOT / "apply-gate" / "runs"
BACKUP_DIR = ROOT / "backups" / "apply-gate"
OUTCOMES_DIR = ROOT / "outcomes"
REVIEWS_DIR = ROOT / "reviews"
PATCHES_DIR = ROOT / "proposals" / "patches"


def runs_dir(root: Path) -> Path:
    return root / "apply-gate" / "runs"


def backup_dir(root: Path) -> Path:
    return root / "backups" / "apply-gate"


def outcomes_dir(root: Path) -> Path:
    return root / "outcomes"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def ts() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def read_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"expected object JSON: {path}")
    return data


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def relpath(path: Path, root: Path) -> str:
    return str(path.resolve().relative_to(root.resolve()))


def proposal_id(proposal: dict[str, Any], proposal_path: Path) -> str:
    for key in ("proposal_id", "id"):
        val = proposal.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return proposal_path.stem


def finding_classes(proposal: dict[str, Any], manifest: dict[str, Any] | None = None) -> set[str]:
    out: set[str] = set()
    for finding in proposal.get("findings") or []:
        if isinstance(finding, dict):
            val = finding.get("change_classification") or finding.get("change_class") or finding.get("risk_class")
            if isinstance(val, str) and val.strip():
                out.add(val.strip())
    if manifest:
        for key in ("change_classes", "risk_classes"):
            vals = manifest.get(key) or []
            if isinstance(vals, list):
                out.update(str(v).strip() for v in vals if str(v).strip())
    return out


def load_manifest(root: Path, pid: str) -> tuple[Path | None, dict[str, Any] | None]:
    p = root / "proposals" / "patches" / pid / "manifest.json"
    if not p.exists():
        return None, None
    return p, read_json(p)


def latest_approved_review(root: Path, pid: str) -> Path | None:
    paths = sorted((root / "reviews").glob(f"review-{pid}-*.json"))
    for p in reversed(paths):
        try:
            r = read_json(p)
        except Exception:
            continue
        if r.get("proposal_id") == pid and r.get("decision") == "approved":
            return p
    return None


def successful_history(root: Path, classes: set[str], min_history: int) -> tuple[bool, list[Path]]:
    successes: list[Path] = []
    if not (root / "outcomes").exists():
        return False, []
    for p in sorted((root / "outcomes").glob("outcome-*.json")):
        try:
            o = read_json(p)
        except Exception:
            continue
        if o.get("outcome") != "accepted" or o.get("tests_passed") is not True:
            continue
        oc = o.get("change_classes") or o.get("change_class") or []
        if isinstance(oc, str):
            oc_set = {oc}
        elif isinstance(oc, list):
            oc_set = {str(x) for x in oc}
        else:
            oc_set = set()
        if classes and classes.issubset(oc_set):
            successes.append(p)
    return len(successes) >= min_history, successes[-min_history:]


def load_apply_plan(root: Path, pid: str) -> tuple[Path | None, dict[str, Any] | None]:
    p = root / "proposals" / "patches" / pid / "apply_plan.json"
    if not p.exists():
        return None, None
    return p, read_json(p)


def validate_apply_plan(root: Path, plan: dict[str, Any], pid: str) -> list[str]:
    reasons: list[str] = []
    if plan.get("schema_version") != "msa.apply_plan.v1":
        reasons.append("apply_plan schema_version must be msa.apply_plan.v1")
    if plan.get("proposal_id") != pid:
        reasons.append("apply_plan proposal_id mismatch")
    if plan.get("manual_review_required") is not True:
        reasons.append("apply_plan manual_review_required must be true")
    if plan.get("apply_supported") is not True:
        reasons.append("apply_plan apply_supported must be true")
    ops = plan.get("operations")
    if not isinstance(ops, list) or not ops:
        reasons.append("apply_plan operations must be a non-empty list")
        return reasons
    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            reasons.append(f"operation {i} must be object")
            continue
        if op.get("op") != "replace_file":
            reasons.append(f"operation {i} op must be replace_file")
        target = str(op.get("target_path", ""))
        source = str(op.get("source_path", ""))
        if target not in ALLOWED_TARGETS:
            reasons.append(f"operation {i} target not allowed: {target}")
        if target.startswith("/") or ".." in Path(target).parts:
            reasons.append(f"operation {i} target path unsafe: {target}")
        if source.startswith("/") or ".." in Path(source).parts:
            reasons.append(f"operation {i} source path unsafe: {source}")
        tpath = root / target
        spath = root / source
        try:
            tpath.resolve().relative_to(root.resolve())
            spath.resolve().relative_to(root.resolve())
        except ValueError:
            reasons.append(f"operation {i} path escapes project root")
        if not tpath.exists():
            reasons.append(f"operation {i} target missing: {target}")
        if not spath.exists():
            reasons.append(f"operation {i} source missing: {source}")
        if tpath.suffix != ".json" or spath.suffix != ".json":
            reasons.append(f"operation {i} only JSON file replacements are allowed")
        if tpath.exists() and str(op.get("target_sha256_before", "")).strip():
            actual = sha256_file(tpath)
            if actual != op["target_sha256_before"]:
                reasons.append(f"operation {i} target_sha256_before mismatch")
        if spath.exists() and str(op.get("source_sha256", "")).strip():
            actual = sha256_file(spath)
            if actual != op["source_sha256"]:
                reasons.append(f"operation {i} source_sha256 mismatch")
        if spath.exists():
            try:
                json.loads(spath.read_text(encoding="utf-8"))
            except Exception as e:
                reasons.append(f"operation {i} source JSON invalid: {e}")
    return reasons


def run_tests(root: Path, commands: list[str]) -> tuple[bool, list[dict[str, Any]]]:
    results: list[dict[str, Any]] = []
    for cmd in commands:
        proc = subprocess.run(cmd, cwd=root, shell=True, text=True, capture_output=True)
        results.append({
            "command": cmd,
            "returncode": proc.returncode,
            "stdout_tail": proc.stdout[-4000:],
            "stderr_tail": proc.stderr[-4000:],
        })
        if proc.returncode != 0:
            return False, results
    return True, results


def evaluate(root: Path, proposal_path: Path, min_history: int) -> dict[str, Any]:
    proposal = read_json(proposal_path)
    pid = proposal_id(proposal, proposal_path)
    manifest_path, manifest = load_manifest(root, pid)
    classes = finding_classes(proposal, manifest)
    reasons: list[str] = []

    if proposal.get("ok_to_auto_apply") is not False:
        reasons.append("proposal ok_to_auto_apply must remain false")
    if proposal.get("manual_review_required") is not True:
        reasons.append("proposal manual_review_required must be true")
    if not classes:
        reasons.append("proposal has no change classes")
    if classes & FORBIDDEN_CHANGE_CLASSES:
        reasons.append("algorithm or mixed change classes are forbidden")
    if not classes.issubset(ALLOWED_CHANGE_CLASSES):
        reasons.append(f"only {sorted(ALLOWED_CHANGE_CLASSES)} are eligible")

    review_path = latest_approved_review(root, pid)
    if review_path is None:
        reasons.append("no approved human review record found")

    hist_ok, hist_paths = successful_history(root, classes, min_history)
    if not hist_ok:
        reasons.append(f"minimum successful history not met: need {min_history}")

    plan_path, plan = load_apply_plan(root, pid)
    if plan is None:
        reasons.append("no explicit apply_plan.json found")
    else:
        reasons.extend(validate_apply_plan(root, plan, pid))

    return {
        "schema_version": "msa.apply_gate_evaluation.v1",
        "created_at": now_iso(),
        "proposal_id": pid,
        "proposal_path": str(proposal_path),
        "eligible": not reasons,
        "reasons": reasons,
        "change_classes": sorted(classes),
        "approved_review_path": str(review_path) if review_path else None,
        "successful_history_paths": [str(p) for p in hist_paths],
        "min_history_required": min_history,
        "manifest_path": str(manifest_path) if manifest_path else None,
        "apply_plan_path": str(plan_path) if plan_path else None,
        "auto_apply_allowed": False,
        "controlled_apply_requires_execute_flag": True,
    }


def execute(root: Path, proposal_path: Path, min_history: int, allow_controlled_apply: bool, test_commands: list[str]) -> Path:
    ev = evaluate(root, proposal_path, min_history)
    pid = ev["proposal_id"]
    run_id = f"apply-gate-{pid}-{ts()}"
    run_path = runs_dir(root) / f"{run_id}.json"
    if not ev["eligible"]:
        ev.update({"executed": False, "result": "refused"})
        write_json(run_path, ev)
        raise SystemExit(f"refused: {run_path}")
    if not allow_controlled_apply:
        ev.update({"executed": False, "result": "refused_missing_execute_flag"})
        write_json(run_path, ev)
        raise SystemExit(f"refused: controlled apply requires --allow-controlled-apply; {run_path}")

    pre_ok, pre_results = run_tests(root, test_commands)
    if not pre_ok:
        ev.update({"executed": False, "result": "refused_pre_tests_failed", "pre_test_results": pre_results})
        write_json(run_path, ev)
        raise SystemExit(f"refused: pre-tests failed; {run_path}")

    plan_path, plan = load_apply_plan(root, pid)
    assert plan is not None
    applied: list[dict[str, Any]] = []
    backup_root = backup_dir(root) / pid / str(ts())
    try:
        for op in plan["operations"]:
            target = root / op["target_path"]
            source = root / op["source_path"]
            backup = backup_root / op["target_path"]
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup)
            shutil.copy2(source, target)
            applied.append({
                "target_path": op["target_path"],
                "backup_path": str(backup),
                "new_sha256": sha256_file(target),
            })
        post_ok, post_results = run_tests(root, test_commands)
        if not post_ok:
            for item in reversed(applied):
                shutil.copy2(item["backup_path"], root / item["target_path"])
            ev.update({
                "executed": True,
                "result": "rolled_back_post_tests_failed",
                "pre_test_results": pre_results,
                "post_test_results": post_results,
                "applied": applied,
            })
            write_json(run_path, ev)
            raise SystemExit(f"rolled back: post-tests failed; {run_path}")
    except Exception as e:
        for item in reversed(applied):
            try:
                shutil.copy2(item["backup_path"], root / item["target_path"])
            except Exception:
                pass
        ev.update({"executed": True, "result": "rolled_back_exception", "error": str(e), "applied": applied})
        write_json(run_path, ev)
        raise

    ev.update({
        "executed": True,
        "result": "applied",
        "pre_test_results": pre_results,
        "post_test_results": post_results,
        "applied": applied,
        "backup_root": str(backup_root),
    })
    write_json(run_path, ev)
    outcome = {
        "schema_version": "msa.outcome_record.v1",
        "created_at": now_iso(),
        "proposal_id": pid,
        "outcome": "accepted",
        "tests_passed": True,
        "test_summary": "apply_gate_v5 pre/post tests passed",
        "manual_review_required": True,
        "auto_apply_allowed": False,
        "apply_supported": True,
        "controlled_apply": True,
        "change_classes": ev["change_classes"],
        "apply_gate_run_path": str(run_path),
        "lessons": ["controlled config/invariant apply succeeded through V5 gate"],
    }
    write_json(outcomes_dir(root) / f"outcome-{pid}-{ts()}.json", outcome)
    return run_path


def main() -> int:
    ap = argparse.ArgumentParser(description="MSA Sentinel V5 controlled apply gate")
    ap.add_argument("--root", default=str(ROOT))
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("evaluate")
    e.add_argument("--proposal", required=True)
    e.add_argument("--min-history", type=int, default=3)

    x = sub.add_parser("execute")
    x.add_argument("--proposal", required=True)
    x.add_argument("--min-history", type=int, default=3)
    x.add_argument("--allow-controlled-apply", action="store_true")
    x.add_argument("--test", action="append", default=[])

    args = ap.parse_args()
    root = Path(args.root).resolve()
    if args.cmd == "evaluate":
        print(json.dumps(evaluate(root, (root / args.proposal).resolve() if not Path(args.proposal).is_absolute() else Path(args.proposal), args.min_history), indent=2, sort_keys=True))
    elif args.cmd == "execute":
        tests = args.test or ["python3 -m py_compile scripts/apply_gate_v5.py"]
        proposal_path = (root / args.proposal).resolve() if not Path(args.proposal).is_absolute() else Path(args.proposal)
        out = execute(root, proposal_path, args.min_history, args.allow_controlled_apply, tests)
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
