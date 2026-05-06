#!/usr/bin/env python3
"""Sentinel read-only meta-auditor CLI."""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sentinel.monitor.system_health import compute_health
from sentinel.v2_review import build_review, format_escalation, write_packet


def main(argv=None):
    p = argparse.ArgumentParser(description="Sentinel meta-auditor")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("health")
    review = sub.add_parser("review-v2")
    review.add_argument("--write-packet", action="store_true")
    review.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    if args.cmd == "review-v2":
        packet = build_review(ROOT)
        packet_path = write_packet(packet, ROOT) if args.write_packet else None
        if args.json:
            print(json.dumps(packet, indent=2, sort_keys=True))
        else:
            msg = format_escalation(packet, packet_path)
            print(msg or "No Sentinel 2.0 escalation.")
        return 0
    print(json.dumps(compute_health(), indent=2))
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
