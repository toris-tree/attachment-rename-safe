#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

try:
    import jsonschema  # type: ignore
except Exception:
    jsonschema = None

ROOT = Path(__file__).resolve().parents[1]


def validate(obj: dict, schema_path: Path) -> None:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    if jsonschema is None:
        missing = [k for k in schema.get("required", []) if k not in obj]
        if missing:
            raise SystemExit(f"FAIL {schema_path.name}: missing {missing}")
        if schema_path.name.startswith("proposal") and obj.get("ok_to_auto_apply") is not False:
            raise SystemExit("FAIL proposal: ok_to_auto_apply must be false")
        return
    jsonschema.validate(obj, schema)


def latest(directory: str, pattern: str, schema_version: str | None = None) -> Path:
    paths = sorted((ROOT / directory).glob(pattern))
    if schema_version is not None:
        compatible: list[Path] = []
        for path in paths:
            try:
                obj = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if obj.get("schema_version") == schema_version:
                compatible.append(path)
        paths = compatible
    if not paths:
        suffix = f" with schema_version={schema_version}" if schema_version else ""
        raise SystemExit(f"no files match {directory}/{pattern}{suffix}")
    return paths[-1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--latest", action="store_true")
    ap.add_argument("--report")
    ap.add_argument("--proposal")
    args = ap.parse_args()
    report = latest("reports", "cycle-*.json", "sentinel_report.v2") if args.latest else Path(args.report or "")
    proposal = latest("proposals", "proposal-*.json", "sentinel_proposal.v2") if args.latest else Path(args.proposal or "")
    if not report or not proposal:
        raise SystemExit("use --latest or pass --report and --proposal")
    r = json.loads(report.read_text(encoding="utf-8"))
    p = json.loads(proposal.read_text(encoding="utf-8"))
    validate(r, ROOT / "schemas/report_schema.json")
    validate(p, ROOT / "schemas/proposal_schema.json")
    if p.get("ok_to_auto_apply") is not False:
        raise SystemExit("FAIL: proposal allowed auto-apply")
    if p.get("risk_class") in {"algorithm-change", "mixed"} and not p.get("manual_review_required"):
        raise SystemExit("FAIL: risky proposal lacks manual review")
    print(f"OK report={report}")
    print(f"OK proposal={proposal}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
