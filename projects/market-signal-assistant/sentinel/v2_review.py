#!/usr/bin/env python3
"""Sentinel 2.0 review-first analyzer.

This module turns raw Sentinel findings into a review packet with persistence,
classification, evidence, and next-step commands. It never applies changes.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
POLICY_PATH = ROOT / "config" / "sentinel_v2_policy.json"
PACKETS = ROOT / "sentinel" / "escalations"

DEFAULT_POLICY: dict[str, Any] = {
    "schema_version": "sentinel_v2_policy.v1",
    "enabled": True,
    "review_first": True,
    "auto_apply_enabled": False,
    "history_reports": 12,
    "escalation_cooldown_minutes": 180,
    "rules": {},
}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_reports(root: Path = ROOT, limit: int | None = None) -> list[tuple[Path, dict[str, Any]]]:
    paths = sorted((root / "reports").glob("cycle-*.json"))
    if limit:
        paths = paths[-limit:]
    out: list[tuple[Path, dict[str, Any]]] = []
    for p in paths:
        data = read_json(p, None)
        if isinstance(data, dict):
            out.append((p, data))
    return out


def normalize_finding(finding: str) -> str:
    text = str(finding).strip()
    if text.startswith("drift:"):
        parts = text.split()
        return parts[1] if len(parts) > 1 else text
    if ":" in text:
        return text.split(":", 1)[1].strip()
    return text


def _metric_from_finding(finding: str) -> str | None:
    m = re.search(r"\b([a-zA-Z_]+)\s+[-0-9]+->[-0-9]+", finding)
    return m.group(1) if m else None


def _timeline(history: list[tuple[Path, dict[str, Any]]], normalized: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path, report in history:
        findings = [str(x) for x in report.get("findings", []) or []]
        matched = [f for f in findings if normalize_finding(f) == normalized]
        metrics = report.get("metrics", {}) if isinstance(report.get("metrics"), dict) else {}
        rows.append({
            "report": path.name,
            "ts": report.get("ts"),
            "present": bool(matched),
            "findings": matched,
            "tests_rc": (report.get("tests") or {}).get("rc") if isinstance(report.get("tests"), dict) else None,
            "scan_rc": (report.get("scan") or {}).get("rc") if isinstance(report.get("scan"), dict) else None,
            "blockers_total": metrics.get("blockers_total"),
            "suppressed_count": metrics.get("suppressed_count"),
            "actionable_golden_count": metrics.get("actionable_golden_count"),
            "final_states": metrics.get("final_states", {}),
        })
    return rows


def _consecutive_present(timeline: list[dict[str, Any]]) -> int:
    n = 0
    for row in reversed(timeline):
        if row.get("present"):
            n += 1
        else:
            break
    return n


def _recent_present_count(timeline: list[dict[str, Any]], window: int = 4) -> int:
    return sum(1 for row in timeline[-window:] if row.get("present"))


def _rule(policy: dict[str, Any], normalized: str) -> dict[str, Any]:
    rules = policy.get("rules", {}) if isinstance(policy.get("rules"), dict) else {}
    base = rules.get(normalized, {}) if isinstance(rules.get(normalized, {}), dict) else {}
    return {
        "severity": base.get("severity", "unknown"),
        "action_required": bool(base.get("action_required", True)),
        "persistence_required": int(base.get("persistence_required", 1)),
        "intent": base.get("intent", f"Review Sentinel finding: {normalized}"),
    }


def _next_commands(normalized: str, latest_report: str) -> list[str]:
    common = [
        f"python3 sentinel/propose.py reports/{latest_report}",
        "python3 scripts/run_light_tests.py",
        "python3 sentinel/run_cycle.py",
    ]
    if normalized == "tests_failed":
        return ["python3 scripts/run_light_tests.py", f"python3 -c \"import json; d=json.load(open('reports/{latest_report}')); print((d.get('tests') or {{}}).get('err','')[-4000:])\""]
    if normalized == "scan_failed":
        return ["python3 live/cli.py scan", f"python3 -c \"import json; d=json.load(open('reports/{latest_report}')); print((d.get('scan') or {{}}).get('err','')[-4000:])\""] + common
    if normalized == "blocker_spike":
        return [
            f"python3 -c \"import json; d=json.load(open('reports/{latest_report}')); print(json.dumps((d.get('metrics') or {{}}).get('blockers',{{}}), indent=2))\"",
            "python3 live/cli.py scan | python3 -m json.tool | sed -n '1,220p'",
        ] + common
    return common


def build_review(root: Path = ROOT) -> dict[str, Any]:
    policy = read_json(root / "config" / "sentinel_v2_policy.json", DEFAULT_POLICY)
    if not bool(policy.get("enabled", True)):
        return {"action_required": False, "reason": "sentinel_v2_disabled"}
    history_limit = int(policy.get("history_reports", 12))
    history = load_reports(root, history_limit)
    if not history:
        return {"action_required": False, "reason": "no_reports"}

    latest_path, latest = history[-1]
    latest_findings = [str(x) for x in latest.get("findings", []) or []]
    metrics = latest.get("metrics", {}) if isinstance(latest.get("metrics"), dict) else {}
    items: list[dict[str, Any]] = []

    for finding in latest_findings:
        normalized = normalize_finding(finding)
        rule = _rule(policy, normalized)
        timeline = _timeline(history, normalized)
        consecutive = _consecutive_present(timeline)
        recent_count = _recent_present_count(timeline)
        persistence_required = max(1, int(rule["persistence_required"]))
        persistent = consecutive >= persistence_required or recent_count >= persistence_required
        action_required = bool(rule["action_required"]) and persistent
        if normalized in {"tests_failed", "scan_failed"}:
            action_required = True
            persistent = True
        items.append({
            "finding": finding,
            "normalized": normalized,
            "severity": rule["severity"],
            "intent": rule["intent"],
            "metric": _metric_from_finding(finding),
            "persistent": persistent,
            "consecutive_reports": consecutive,
            "recent_count_4": recent_count,
            "persistence_required": persistence_required,
            "action_required": action_required,
            "timeline": timeline,
            "next_commands": _next_commands(normalized, latest_path.name),
        })

    packet = {
        "schema_version": "sentinel_review_packet.v2",
        "created_at": now_iso(),
        "source_report": str(latest_path),
        "latest_report": latest_path.name,
        "review_first": True,
        "auto_apply_enabled": False,
        "action_required": any(item["action_required"] for item in items),
        "summary": {
            "findings_count": len(items),
            "action_required_count": sum(1 for item in items if item["action_required"]),
            "tests_rc": (latest.get("tests") or {}).get("rc") if isinstance(latest.get("tests"), dict) else None,
            "scan_rc": (latest.get("scan") or {}).get("rc") if isinstance(latest.get("scan"), dict) else None,
            "metrics": {
                "final_states": metrics.get("final_states", {}),
                "blockers_total": metrics.get("blockers_total"),
                "suppressed_count": metrics.get("suppressed_count"),
                "actionable_golden_count": metrics.get("actionable_golden_count"),
            },
        },
        "items": items,
        "operator_policy": "No auto-apply. Generate evidence and investigation steps; human/assistant review before user alert or code/config change.",
    }
    return packet


def write_packet(packet: dict[str, Any], root: Path = ROOT) -> Path | None:
    if not packet.get("items"):
        return None
    source = str(packet.get("latest_report") or "unknown").replace("/", "_")
    out = root / "sentinel" / "escalations" / f"packet-{source}-{int(time.time())}.json"
    write_json(out, packet)
    return out


def format_escalation(packet: dict[str, Any], packet_path: Path | None = None) -> str:
    action_items = [item for item in packet.get("items", []) if item.get("action_required")]
    if not action_items:
        return ""
    lines = [
        "Market Signal Assistant — Sentinel 2.0 review needed",
        "",
        "Sentinel found an issue that passed the review-first escalation gate. It did not apply changes.",
        f"Report: {packet.get('latest_report')}",
    ]
    if packet_path:
        lines.append(f"Review packet: {packet_path.relative_to(ROOT)}")
    lines.append("")
    for item in action_items[:5]:
        lines.append(f"- {item['normalized']} [{item['severity']}]: {item['intent']}")
        lines.append(f"  persistence: consecutive={item['consecutive_reports']} recent4={item['recent_count_4']} required={item['persistence_required']}")
    lines.extend([
        "",
        "Next: assistant reviews packet/evidence first. Message Sam only if user attention or approval is needed.",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build Sentinel 2.0 review-first packet")
    ap.add_argument("--json", action="store_true", help="print packet JSON")
    ap.add_argument("--write-packet", action="store_true", help="write packet when findings exist")
    args = ap.parse_args(argv)
    packet = build_review(ROOT)
    packet_path = write_packet(packet, ROOT) if args.write_packet else None
    if args.json:
        print(json.dumps(packet, indent=2, sort_keys=True))
    else:
        msg = format_escalation(packet, packet_path)
        if msg:
            print(msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
