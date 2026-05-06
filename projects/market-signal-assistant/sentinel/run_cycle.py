from __future__ import annotations
import json, subprocess, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
INVARIANTS = ROOT / "config" / "invariants.json"
DRIFT_RULES = ROOT / "config" / "drift_rules.json"
REPORTS.mkdir(exist_ok=True)

def run(cmd):
    p = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
    return {"rc": p.returncode, "out": p.stdout, "err": p.stderr}

def get(d, path):
    cur = d
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur

def match(val, rule):
    if isinstance(rule, dict):
        if "startswith" in rule:
            return isinstance(val, str) and val.startswith(rule["startswith"])
        if "contains" in rule:
            return isinstance(val, list) and rule["contains"] in val
    return val == rule

def row_matches(row, cond):
    return all(match(get(row, k), v) for k, v in cond.items())

def summarize(rows):
    metrics = {
        "symbols": len(rows),
        "final_states": {},
        "matched_rules": {},
        "why_not": {},
        "blockers": {},
        "blockers_total": 0,
        "suppressed_count": 0,
        "actionable_golden_count": 0,
    }
    for row in rows:
        fs = row.get("final_state")
        mr = row.get("matched_rule")
        metrics["final_states"][fs] = metrics["final_states"].get(fs, 0) + 1
        metrics["matched_rules"][mr] = metrics["matched_rules"].get(mr, 0) + 1
        if fs in {"GOLDEN_SUPPRESSED", "GOLDEN_ENTRY_BLOCKED", "GOLDEN_EXHAUSTED"}:
            metrics["suppressed_count"] += 1
        if fs == "ACTIONABLE_GOLDEN":
            metrics["actionable_golden_count"] += 1
        for x in row.get("why_not", []):
            metrics["why_not"][x] = metrics["why_not"].get(x, 0) + 1
        for x in row.get("blockers", []):
            metrics["blockers"][x] = metrics["blockers"].get(x, 0) + 1
            metrics["blockers_total"] += 1
    return metrics

def previous_report(current_name):
    reports = sorted(REPORTS.glob("cycle-*.json"))
    reports = [p for p in reports if p.name != current_name]
    return reports[-1] if reports else None

def apply_drift_rules(report, out_name):
    prev_path = previous_report(out_name)
    if not prev_path:
        return
    prev = json.loads(prev_path.read_text())
    report["previous_report"] = str(prev_path)

    prev_m = prev.get("metrics", {})
    cur_m = report.get("metrics", {})
    rules = json.loads(DRIFT_RULES.read_text()) if DRIFT_RULES.exists() else []

    for rule in rules:
        metric = rule["metric"]
        prev_v = int(prev_m.get(metric, 0))
        cur_v = int(cur_m.get(metric, 0))

        if "max_delta" in rule and cur_v - prev_v > int(rule["max_delta"]):
            report["findings"].append(f"drift: {rule['finding']} {metric} {prev_v}->{cur_v}")

        if "min_previous" in rule and "max_current" in rule:
            if prev_v >= int(rule["min_previous"]) and cur_v <= int(rule["max_current"]):
                report["findings"].append(f"drift: {rule['finding']} {metric} {prev_v}->{cur_v}")

def main():
    ts = int(time.time())
    out = REPORTS / f"cycle-{ts}.json"

    report = {
        "ts": ts,
        "tests": run(["python3", "scripts/run_light_tests.py"]),
        "scan": run(["python3", "live/cli.py", "scan"]),
        "findings": [],
    }

    if report["tests"]["rc"] != 0:
        report["findings"].append("tests_failed")

    if report["scan"]["rc"] != 0:
        report["findings"].append("scan_failed")
    else:
        rows = json.loads(report["scan"]["out"])
        report["metrics"] = summarize(rows)

        rules = json.loads(INVARIANTS.read_text()) if INVARIANTS.exists() else []
        for row in rows:
            for rule in rules:
                if row_matches(row, rule["condition"]["if"]):
                    report["findings"].append(f'{row["symbol"]}: {rule["condition"]["fail"]}')

    apply_drift_rules(report, out.name)

    out.write_text(json.dumps(report, indent=2) + "\n")
    print(out)
    print(json.dumps({
        "ok": not report["findings"],
        "findings": report["findings"],
        "metrics": report.get("metrics", {}),
        "previous_report": report.get("previous_report"),
    }, indent=2))
    return 0 if not report["findings"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
