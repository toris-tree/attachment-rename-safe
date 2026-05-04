#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
import time
from pathlib import Path
from typing import Any

try:
    import jsonschema  # type: ignore
except Exception:
    jsonschema = None

ROOT = Path(__file__).resolve().parents[1]
COUNT_KEYS = ("blockers", "suppressed", "actionable_golden", "watch")
RATIO_KEYS = ("blocker_ratio", "suppressed_ratio", "actionable_golden_ratio", "watch_ratio")
DEFAULT_POLICY = {
    "min_history_reports": 3,
    "ratio_drift_thresholds": {
        "watch_ratio": 0.25,
        "suppressed_ratio": 0.20,
        "actionable_golden_ratio": 0.10,
        "blocker_ratio": 0.10,
    },
    "count_drift_thresholds": {
        "blockers": 3,
        "suppressed": 5,
        "actionable_golden": 2,
        "watch": 5,
    },
    "max_evidence_rows_per_finding": 10,
    "algorithm_change_paths": ["scripts/score", "scripts/signal", "scripts/regime", "market_signal", "golden"],
    "auto_apply_enabled": False,
}


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def norm_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in {"1", "true", "yes", "y", "blocked", "block", "suppress", "suppressed"}


def norm_status(row: dict[str, Any]) -> str:
    for key in ("status", "decision", "action", "recommendation"):
        val = str(row.get(key, "")).strip().lower()
        if val:
            return val
    return ""

def final_state(row: dict[str, Any]) -> str:
    return str(row.get("final_state", "")).strip().upper()


def listish(row: dict[str, Any], key: str) -> list[Any]:
    val = row.get(key)
    if isinstance(val, list):
        return val
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            return [val]
    return []


def get_path(d: Any, path: str) -> Any:
    cur = d
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def match_value(val: Any, rule: Any) -> bool:
    if isinstance(rule, dict):
        if "startswith" in rule:
            return isinstance(val, str) and val.startswith(str(rule["startswith"]))
        if "contains" in rule:
            return isinstance(val, list) and rule["contains"] in val
    return val == rule


def row_matches_rule(row: dict[str, Any], cond: dict[str, Any]) -> bool:
    return all(match_value(get_path(row, key), expected) for key, expected in cond.items())


def row_symbol(row: dict[str, Any]) -> str:
    for key in ("symbol", "ticker", "asset"):
        val = str(row.get(key, "")).strip()
        if val:
            return val
    return "unknown"


def load_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(path)
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key in ("rows", "signals", "items", "watchlist"):
                if isinstance(data.get(key), list):
                    return [dict(x) for x in data[key] if isinstance(x, dict)]
            return [data]
        if isinstance(data, list):
            return [dict(x) for x in data if isinstance(x, dict)]
        raise ValueError(f"unsupported json payload in {path}")
    with path.open("r", encoding="utf-8", newline="") as f:
        return [dict(r) for r in csv.DictReader(f)]


def compute_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    counts = {k: 0 for k in COUNT_KEYS}
    for row in rows:
        status = norm_status(row)
        fs = final_state(row)
        blockers = listish(row, "blockers")
        blocked = bool(blockers) or norm_bool(row.get("blocked")) or norm_bool(row.get("blocker")) or "block" in status
        suppressed = fs in {"GOLDEN_SUPPRESSED", "GOLDEN_ENTRY_BLOCKED", "GOLDEN_EXHAUSTED"} or norm_bool(row.get("suppressed")) or "suppress" in status
        actionable = fs == "ACTIONABLE_GOLDEN" or norm_bool(row.get("actionable")) or "actionable" in status
        golden = fs == "ACTIONABLE_GOLDEN" or norm_bool(row.get("golden")) or "golden" in status
        watch = fs == "WATCH" or norm_bool(row.get("watch")) or "watch" in status
        if blocked:
            counts["blockers"] += 1
        if suppressed:
            counts["suppressed"] += 1
        if actionable and golden:
            counts["actionable_golden"] += 1
        if watch:
            counts["watch"] += 1
    denom = total or 1
    ratios = {
        "blocker_ratio": counts["blockers"] / denom,
        "suppressed_ratio": counts["suppressed"] / denom,
        "actionable_golden_ratio": counts["actionable_golden"] / denom,
        "watch_ratio": counts["watch"] / denom,
    }
    return {"total": total, "counts": counts, "ratios": ratios}


def evidence_for(rows: list[dict[str, Any]], finding_key: str, limit: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        status = norm_status(row)
        fs = final_state(row)
        match = False
        if finding_key == "blockers":
            match = bool(listish(row, "blockers")) or norm_bool(row.get("blocked")) or norm_bool(row.get("blocker")) or "block" in status
        elif finding_key == "suppressed":
            match = fs in {"GOLDEN_SUPPRESSED", "GOLDEN_ENTRY_BLOCKED", "GOLDEN_EXHAUSTED"} or norm_bool(row.get("suppressed")) or "suppress" in status
        elif finding_key == "actionable_golden":
            match = fs == "ACTIONABLE_GOLDEN" or ((norm_bool(row.get("actionable")) or "actionable" in status) and (norm_bool(row.get("golden")) or "golden" in status))
        elif finding_key == "watch":
            match = fs == "WATCH" or norm_bool(row.get("watch")) or "watch" in status
        if match:
            out.append({
                "row_index": i,
                "symbol": row_symbol(row),
                "status": status,
                "selected_fields": {k: row.get(k) for k in sorted(row.keys())[:12]},
            })
        if len(out) >= limit:
            break
    return out


def prior_reports(report_dir: Path) -> list[dict[str, Any]]:
    reports: list[dict[str, Any]] = []
    for path in sorted(report_dir.glob("cycle-*.json")):
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(obj.get("metrics"), dict):
            obj["_path"] = str(path)
            reports.append(obj)
    return reports


def average_prior_metrics(reports: list[dict[str, Any]]) -> dict[str, Any] | None:
    usable = [r.get("metrics", {}) for r in reports if isinstance(r.get("metrics"), dict)]
    if not usable:
        return None
    counts = {k: 0.0 for k in COUNT_KEYS}
    ratios = {k: 0.0 for k in RATIO_KEYS}
    total = 0.0
    n = len(usable)
    for m in usable:
        total += float(m.get("total", 0) or 0)
        c = m.get("counts", {}) or {}
        r = m.get("ratios", {}) or {}
        for key in COUNT_KEYS:
            counts[key] += float(c.get(key, 0) or 0)
        for key in RATIO_KEYS:
            ratios[key] += float(r.get(key, 0) or 0)
    return {
        "total": total / n,
        "counts": {k: counts[k] / n for k in COUNT_KEYS},
        "ratios": {k: ratios[k] / n for k in RATIO_KEYS},
    }


def detect_drift(metrics: dict[str, Any], history: list[dict[str, Any]], policy: dict[str, Any], rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    min_history = int(policy.get("min_history_reports", 3))
    drift = {"history_count": len(history), "min_history_reports": min_history, "checks": []}
    if len(history) < min_history:
        return ([{
            "kind": "drift_history_low",
            "severity": "info",
            "confidence": "low",
            "message": f"Only {len(history)} prior reports; drift findings are suppressed until {min_history} exist.",
            "evidence": [],
        }], drift)
    baseline = average_prior_metrics(history[-min_history:])
    if not baseline:
        return [], drift
    findings: list[dict[str, Any]] = []
    count_thresholds = policy.get("count_drift_thresholds", {}) or {}
    ratio_thresholds = policy.get("ratio_drift_thresholds", {}) or {}
    evidence_limit = int(policy.get("max_evidence_rows_per_finding", 10))
    for key in COUNT_KEYS:
        cur = float((metrics.get("counts") or {}).get(key, 0) or 0)
        prev = float((baseline.get("counts") or {}).get(key, 0) or 0)
        delta = cur - prev
        threshold = float(count_thresholds.get(key, math.inf))
        drift["checks"].append({"type": "count", "key": key, "current": cur, "baseline": prev, "delta": delta, "threshold": threshold})
        if abs(delta) >= threshold:
            findings.append({
                "kind": "count_drift",
                "metric": key,
                "severity": "warn",
                "confidence": "normal",
                "message": f"{key} changed by {delta:.2f} versus {min_history}-report baseline.",
                "evidence": evidence_for(rows, key, evidence_limit),
            })
    ratio_to_count = {
        "blocker_ratio": "blockers",
        "suppressed_ratio": "suppressed",
        "actionable_golden_ratio": "actionable_golden",
        "watch_ratio": "watch",
    }
    for key in RATIO_KEYS:
        cur = float((metrics.get("ratios") or {}).get(key, 0) or 0)
        prev = float((baseline.get("ratios") or {}).get(key, 0) or 0)
        delta = cur - prev
        threshold = float(ratio_thresholds.get(key, math.inf))
        drift["checks"].append({"type": "ratio", "key": key, "current": cur, "baseline": prev, "delta": delta, "threshold": threshold})
        if abs(delta) >= threshold:
            findings.append({
                "kind": "ratio_drift",
                "metric": key,
                "severity": "warn",
                "confidence": "normal",
                "message": f"{key} changed by {delta:.2%} versus {min_history}-report baseline.",
                "evidence": evidence_for(rows, ratio_to_count[key], evidence_limit),
            })
    return findings, drift


def invariant_findings(metrics: dict[str, Any], rows: list[dict[str, Any]], invariants: Any, policy: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    evidence_limit = int(policy.get("max_evidence_rows_per_finding", 10))
    limits = invariants.get("limits", {}) if isinstance(invariants, dict) else {}
    for metric, limit_key in (("actionable_golden", "max_actionable_golden"), ("blockers", "max_blockers")):
        if limit_key in limits:
            cur = int((metrics.get("counts") or {}).get(metric, 0) or 0)
            max_allowed = int(limits[limit_key])
            if cur > max_allowed:
                findings.append({
                    "kind": "invariant_violation",
                    "metric": metric,
                    "severity": "fail",
                    "confidence": "high",
                    "message": f"{metric}={cur} exceeds {limit_key}={max_allowed}.",
                    "evidence": evidence_for(rows, metric, evidence_limit),
                })

    row_rules = invariants if isinstance(invariants, list) else invariants.get("rules", []) if isinstance(invariants, dict) else []
    for rule in row_rules:
        if not isinstance(rule, dict) or rule.get("type") not in {None, "row_check"}:
            continue
        condition = rule.get("condition", {})
        if_cond = condition.get("if", {}) if isinstance(condition, dict) else {}
        fail = condition.get("fail", rule.get("name", "invariant_violation")) if isinstance(condition, dict) else rule.get("name", "invariant_violation")
        evidence = []
        for i, row in enumerate(rows):
            if isinstance(if_cond, dict) and row_matches_rule(row, if_cond):
                evidence.append({
                    "row_index": i,
                    "symbol": row_symbol(row),
                    "status": norm_status(row) or final_state(row),
                    "selected_fields": {k: row.get(k) for k in sorted(row.keys())[:12]},
                })
            if len(evidence) >= evidence_limit:
                break
        if evidence:
            findings.append({
                "kind": "invariant_violation",
                "metric": str(fail),
                "severity": "fail",
                "confidence": "high",
                "message": f"Invariant {rule.get('name', fail)} failed: {fail}.",
                "evidence": evidence,
            })
    return findings


def validate_schema(obj: dict[str, Any], schema_path: Path) -> None:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    if jsonschema is None:
        missing = [k for k in schema.get("required", []) if k not in obj]
        if missing:
            raise ValueError(f"schema validation failed; missing {missing}")
        if schema_path.name.startswith("proposal") and obj.get("ok_to_auto_apply") is not False:
            raise ValueError("proposal ok_to_auto_apply must be false")
        return
    jsonschema.validate(obj, schema)


def classify_risk(changes: list[dict[str, Any]], policy: dict[str, Any]) -> str:
    classes = set()
    algorithm_markers = tuple(str(x) for x in policy.get("algorithm_change_paths", []))
    for change in changes:
        path = str(change.get("target_file", ""))
        ctype = str(change.get("change_class", ""))
        if ctype:
            classes.add(ctype)
        elif any(marker in path for marker in algorithm_markers):
            classes.add("algorithm-change")
        elif path.startswith("config/"):
            classes.add("config-only")
        elif path.startswith("docs/") or path.endswith(".md"):
            classes.add("narrative-only")
        elif "invariant" in path:
            classes.add("invariant-only")
        else:
            classes.add("config-only")
    if not classes:
        return "narrative-only"
    if "algorithm-change" in classes:
        return "algorithm-change" if len(classes) == 1 else "mixed"
    return next(iter(classes)) if len(classes) == 1 else "mixed"


def build_proposal(report: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    findings = report.get("findings", []) or []
    changes: list[dict[str, Any]] = []
    for finding in findings:
        kind = finding.get("kind")
        metric = finding.get("metric", "sentinel")
        if kind == "drift_history_low":
            changes.append({
                "change_class": "narrative-only",
                "target_file": "reports/",
                "summary": "Keep collecting history before acting on drift.",
                "patch_candidate": None,
            })
        elif kind == "invariant_violation":
            changes.append({
                "change_class": "invariant-only",
                "target_file": "config/invariants.json",
                "summary": f"Review invariant threshold for {metric}; do not change scoring logic.",
                "patch_candidate": None,
            })
        else:
            changes.append({
                "change_class": "config-only",
                "target_file": "config/sentinel_policy.json",
                "summary": f"Review Sentinel threshold for {metric}; do not change scoring logic.",
                "patch_candidate": None,
            })
    risk_class = classify_risk(changes, policy)
    return {
        "schema_version": "sentinel_proposal.v2",
        "created_at": utc_now(),
        "ok_to_auto_apply": False,
        "manual_review_required": True,
        "risk_class": risk_class,
        "source_report": report.get("source", {}).get("report_path"),
        "findings": findings,
        "changes": changes,
        "test_plan": [
            "python3 scripts/validate_sentinel_artifacts.py --latest",
            "python3 -m pytest -q tests/test_sentinel_hardened.py",
            "confirm ok_to_auto_apply remains false",
            "confirm algorithm-change proposals require manual review",
        ],
    }


def run(input_path: Path, root: Path = ROOT) -> tuple[Path, Path]:
    loaded_policy = load_json(root / "config/sentinel_policy.json", {})
    policy = {**DEFAULT_POLICY, **loaded_policy}
    invariants = load_json(root / "config/invariants.json", {})
    rows = load_rows(input_path)
    metrics = compute_metrics(rows)
    history = prior_reports(root / "reports")
    drift_findings, drift = detect_drift(metrics, history, policy, rows)
    inv_findings = invariant_findings(metrics, rows, invariants, policy)
    findings = inv_findings + drift_findings
    status = "FAIL" if any(f.get("severity") == "fail" for f in findings) else ("WARN" if any(f.get("severity") == "warn" for f in findings) else "OK")
    cycle = int(time.time())
    report_path = root / "reports" / f"cycle-{cycle}.json"
    report = {
        "schema_version": "sentinel_report.v2",
        "created_at": utc_now(),
        "status": status,
        "source": {"input_path": str(input_path), "report_path": str(report_path)},
        "summary": {"finding_count": len(findings), "note": "observe-only; algorithm unchanged"},
        "metrics": metrics,
        "findings": findings,
        "drift": drift,
        "invariants": invariants,
    }
    validate_schema(report, root / "schemas/report_schema.json")
    write_json(report_path, report)
    proposal = build_proposal(report, policy)
    proposal_path = root / "proposals" / f"proposal-{cycle}.json"
    validate_schema(proposal, root / "schemas/proposal_schema.json")
    write_json(proposal_path, proposal)
    return report_path, proposal_path


def main() -> int:
    ap = argparse.ArgumentParser(description="Hardened observe-only Sentinel runner")
    ap.add_argument("--input", required=True, help="CSV or JSON rows from current market cycle")
    ap.add_argument("--root", default=str(ROOT), help="market-signal-assistant project root")
    args = ap.parse_args()
    report, proposal = run(Path(args.input), Path(args.root))
    print(f"report={report}")
    print(f"proposal={proposal}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
