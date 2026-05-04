#!/usr/bin/env python3
from __future__ import annotations

import tempfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import test_proposal_engine_v3 as t  # noqa: E402

TESTS = [
    t.test_generates_manifest_and_candidate_files,
    t.test_refuses_auto_apply_true,
    t.test_invariant_finding_maps_to_invariant_only,
    t.test_algorithm_finding_has_no_apply_path,
]


def main() -> int:
    passed = 0
    with tempfile.TemporaryDirectory(prefix="msa-v3-tests-") as d:
        base = Path(d)
        for fn in TESTS:
            case_dir = base / fn.__name__
            case_dir.mkdir(parents=True, exist_ok=True)
            fn(case_dir)
            print(f"PASS {fn.__name__}")
            passed += 1
    print(f"PASS {passed}/{len(TESTS)} proposal engine v3 tests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
