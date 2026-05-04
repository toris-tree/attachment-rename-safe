#!/usr/bin/env python3
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]


def run(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, check=True)


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')


def main() -> int:
    results = []
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / 'market-signal-assistant'
        shutil.copytree(SRC / 'scripts', root / 'scripts')
        proposal_id = 'proposal-test-1'
        proposal = {
            'proposal_id': proposal_id,
            'ok_to_auto_apply': False,
            'findings': [
                {'finding_id': 'f1', 'change_classification': 'config-only'},
                {'finding_id': 'f2', 'change_classification': 'algorithm-change'},
            ],
        }
        write_json(root / 'proposals' / 'proposal-test-1.json', proposal)
        write_json(root / 'proposals' / 'patches' / proposal_id / 'manifest.json', {
            'proposal_id': proposal_id,
            'dry_run_only': True,
            'apply_supported': False,
        })
        (root / 'proposals' / 'patches' / proposal_id / 'candidate.patch').write_text('diff --git a/x b/x\n', encoding='utf-8')

        # 1 review record
        out = run([sys.executable, 'scripts/review_controller_v4.py', 'review', '--proposal', 'proposals/proposal-test-1.json', '--decision', 'approved', '--reviewer', 'test', '--notes', 'ok'], root).stdout.strip()
        record = json.loads(Path(out).read_text(encoding='utf-8'))
        results.append(('review_record_safety', record['auto_apply_allowed'] is False and record['apply_supported'] is False and record['manual_review_required'] is True))
        results.append(('review_detects_algorithm_change', record['risk_summary']['algorithm_change_present'] is True))

        # 2 stage copies only and safety marker exists
        out = run([sys.executable, 'scripts/review_controller_v4.py', 'stage', '--proposal-id', proposal_id], root).stdout.strip()
        staged = Path(out)
        safety = json.loads((staged / 'STAGED_SAFETY.json').read_text(encoding='utf-8'))
        results.append(('stage_is_dry_run_only', safety['dry_run_only'] is True and safety['apply_supported'] is False))
        results.append(('stage_preserves_candidate', (staged / 'candidate.patch').exists()))

        # 3 outcome + learning summary
        out = run([sys.executable, 'scripts/review_controller_v4.py', 'outcome', '--proposal-id', proposal_id, '--outcome', 'accepted', '--tests-passed', '--test-summary', 'ok', '--lesson', 'config-only useful'], root).stdout.strip()
        outcome = json.loads(Path(out).read_text(encoding='utf-8'))
        results.append(('outcome_safety', outcome['auto_apply_allowed'] is False and outcome['apply_supported'] is False))
        summary = json.loads(run([sys.executable, 'scripts/review_controller_v4.py', 'learning-summary'], root).stdout)
        results.append(('learning_summary_counts', summary['sample_size'] == 1 and summary['accepted'] == 1))

        # 4 refuses unsafe proposal
        write_json(root / 'proposals' / 'proposal-unsafe.json', {'proposal_id': 'unsafe', 'ok_to_auto_apply': True})
        proc = subprocess.run([sys.executable, 'scripts/review_controller_v4.py', 'review', '--proposal', 'proposals/proposal-unsafe.json', '--decision', 'approved'], cwd=root, text=True, capture_output=True)
        results.append(('refuses_auto_apply_true', proc.returncode != 0 and 'ok_to_auto_apply is true' in (proc.stderr + proc.stdout)))

    failed = [name for name, ok in results if not ok]
    for name, ok in results:
        print(('PASS' if ok else 'FAIL') + ' ' + name)
    print(f'PASS {len(results)-len(failed)}/{len(results)} review controller v4 tests')
    return 1 if failed else 0

if __name__ == '__main__':
    raise SystemExit(main())
