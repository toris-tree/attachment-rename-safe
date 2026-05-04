#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REVIEWS_DIR = ROOT / 'reviews'
OUTCOMES_DIR = ROOT / 'outcomes'
STAGED_DIR = ROOT / 'proposals' / 'staged'
PATCHES_DIR = ROOT / 'proposals' / 'patches'


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def load_json(path: Path) -> dict[str, Any]:
    with path.open('r', encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f'expected object JSON: {path}')
    return data


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    with tmp.open('w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write('\n')
    tmp.replace(path)


def proposal_id_from_path(proposal_path: Path) -> str:
    data = load_json(proposal_path)
    for key in ('proposal_id', 'id'):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return proposal_path.stem


def derive_risk_summary(proposal: dict[str, Any]) -> dict[str, Any]:
    findings = proposal.get('findings') or proposal.get('proposal_findings') or []
    if not isinstance(findings, list):
        findings = []
    change_classes: list[str] = []
    for f in findings:
        if isinstance(f, dict):
            cc = f.get('change_classification') or f.get('change_class') or f.get('risk_class')
            if isinstance(cc, str):
                change_classes.append(cc)
    return {
        'finding_count': len(findings),
        'change_classes': sorted(set(change_classes)),
        'algorithm_change_present': 'algorithm-change' in change_classes or 'algorithm_change' in change_classes,
    }


def record_review(proposal_path: Path, decision: str, reviewer: str, notes: str) -> Path:
    proposal = load_json(proposal_path)
    proposal_id = proposal_id_from_path(proposal_path)
    auto_apply = bool(proposal.get('ok_to_auto_apply', False))
    if auto_apply:
        raise SystemExit('refusing review record: proposal ok_to_auto_apply is true')
    record = {
        'schema_version': 'msa.review_record.v1',
        'created_at': now_iso(),
        'proposal_id': proposal_id,
        'proposal_path': str(proposal_path),
        'decision': decision,
        'reviewer': reviewer,
        'manual_review_required': True,
        'auto_apply_allowed': False,
        'apply_supported': False,
        'notes': notes,
        'risk_summary': derive_risk_summary(proposal),
    }
    manifest = PATCHES_DIR / proposal_id / 'manifest.json'
    if manifest.exists():
        record['patch_manifest_path'] = str(manifest)
    out = REVIEWS_DIR / f'review-{proposal_id}-{int(datetime.now(timezone.utc).timestamp())}.json'
    atomic_write_json(out, record)
    return out


def stage_patches(proposal_id: str) -> Path:
    src = PATCHES_DIR / proposal_id
    if not src.exists() or not src.is_dir():
        raise SystemExit(f'patch candidate directory not found: {src}')
    dst = STAGED_DIR / proposal_id
    if dst.exists():
        raise SystemExit(f'stage directory already exists; refusing overwrite: {dst}')
    shutil.copytree(src, dst)
    safety = {
        'schema_version': 'msa.staged_patch.v1',
        'created_at': now_iso(),
        'proposal_id': proposal_id,
        'dry_run_only': True,
        'manual_review_required': True,
        'auto_apply_allowed': False,
        'apply_supported': False,
        'note': 'Staged for human inspection only. This controller does not apply patches.',
    }
    atomic_write_json(dst / 'STAGED_SAFETY.json', safety)
    return dst


def record_outcome(proposal_id: str, outcome: str, tests_passed: bool, test_summary: str, lessons: list[str]) -> Path:
    record = {
        'schema_version': 'msa.outcome_record.v1',
        'created_at': now_iso(),
        'proposal_id': proposal_id,
        'outcome': outcome,
        'tests_passed': bool(tests_passed),
        'test_summary': test_summary,
        'manual_review_required': True,
        'auto_apply_allowed': False,
        'apply_supported': False,
        'lessons': lessons,
    }
    out = OUTCOMES_DIR / f'outcome-{proposal_id}-{int(datetime.now(timezone.utc).timestamp())}.json'
    atomic_write_json(out, record)
    return out


def summarize_learning(limit: int) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    if OUTCOMES_DIR.exists():
        for path in sorted(OUTCOMES_DIR.glob('outcome-*.json'))[-limit:]:
            try:
                rows.append(load_json(path))
            except Exception:
                continue
    accepted = sum(1 for r in rows if r.get('outcome') == 'accepted')
    rejected = sum(1 for r in rows if r.get('outcome') == 'rejected')
    tests_failed = sum(1 for r in rows if r.get('tests_passed') is False)
    return {
        'schema_version': 'msa.review_learning_summary.v1',
        'created_at': now_iso(),
        'sample_size': len(rows),
        'accepted': accepted,
        'rejected': rejected,
        'tests_failed': tests_failed,
        'auto_apply_allowed': False,
        'apply_supported': False,
    }


def main() -> int:
    p = argparse.ArgumentParser(description='MSA Sentinel V4 review controller')
    sub = p.add_subparsers(dest='cmd', required=True)

    r = sub.add_parser('review')
    r.add_argument('--proposal', required=True)
    r.add_argument('--decision', required=True, choices=['approved', 'rejected', 'needs_changes', 'superseded'])
    r.add_argument('--reviewer', default='human')
    r.add_argument('--notes', default='')

    s = sub.add_parser('stage')
    s.add_argument('--proposal-id', required=True)

    o = sub.add_parser('outcome')
    o.add_argument('--proposal-id', required=True)
    o.add_argument('--outcome', required=True, choices=['accepted', 'rejected', 'rolled_back', 'no_action', 'unknown'])
    o.add_argument('--tests-passed', action='store_true')
    o.add_argument('--test-summary', default='')
    o.add_argument('--lesson', action='append', default=[])

    l = sub.add_parser('learning-summary')
    l.add_argument('--limit', type=int, default=20)

    args = p.parse_args()
    if args.cmd == 'review':
        out = record_review(Path(args.proposal), args.decision, args.reviewer, args.notes)
        print(out)
    elif args.cmd == 'stage':
        out = stage_patches(args.proposal_id)
        print(out)
    elif args.cmd == 'outcome':
        out = record_outcome(args.proposal_id, args.outcome, args.tests_passed, args.test_summary, args.lesson)
        print(out)
    elif args.cmd == 'learning-summary':
        print(json.dumps(summarize_learning(args.limit), indent=2, sort_keys=True))
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
