#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/tori/.openclaw/workspace')
LEARNINGS_DIR = ROOT / '.learnings'
SIA_DIR = ROOT / 'self_improving_agent'
STATE_DIR = ROOT / 'runtime/local/sia-low-token-bridge'
STATE_PATH = STATE_DIR / 'state.json'
LOG_PATH = STATE_DIR / 'bridge.jsonl'

ENTRY_RE = re.compile(r'^## \[(?P<id>[^\]]+)\]\s*(?P<kind>.*)$', re.M)
SECTION_RE = re.compile(r'^###\s+(?P<name>.+)$', re.M)


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding='utf-8'))
        except Exception:
            return {}
    return {}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def append_log(row: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open('a', encoding='utf-8') as f:
        f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n')


def clip(text: str, limit: int = 900) -> str:
    text = ' '.join(text.strip().split())
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + '…'


def section(block: str, name: str) -> str:
    # Extract text from a markdown ### section until next ### or end.
    m = re.search(rf'^###\s+{re.escape(name)}\s*$', block, re.M)
    if not m:
        return ''
    start = m.end()
    next_m = SECTION_RE.search(block, start)
    end = next_m.start() if next_m else len(block)
    return block[start:end].strip()


def iter_entries(path: Path):
    text = path.read_text(encoding='utf-8', errors='replace')
    matches = list(ENTRY_RE.finditer(text))
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        block = text[start:end].strip()
        entry_id = m.group('id').strip()
        kind = m.group('kind').strip()
        digest = hashlib.sha256(block.encode('utf-8')).hexdigest()
        summary = section(block, 'Summary')
        details = section(block, 'Details')
        action = section(block, 'Suggested Action')
        message = clip(f'{entry_id} {kind}. Summary: {summary}. Details: {details}. Suggested Action: {action}')
        yield {
            'source_file': str(path),
            'entry_id': entry_id,
            'kind': kind,
            'digest': digest,
            'summary': summary,
            'details': details,
            'lesson': summary or details or message,
            'action': action,
            'message': message,
        }


def safe_arg(text: str, limit: int = 700) -> str:
    return clip(text, limit).replace('\n', ' ')


def feed_sia(entry: dict, dry_run: bool) -> dict:
    kind = (entry.get('kind') or 'learning').strip() or 'learning'
    pattern_key = 'learnings_' + re.sub(r'[^a-z0-9_]+', '_', entry['entry_id'].lower()).strip('_')
    trigger = safe_arg(entry['entry_id'], 160)
    lesson = safe_arg(entry.get('lesson') or entry.get('message') or 'Learning captured from .learnings entry')
    action = safe_arg(entry.get('action') or 'Review this captured learning before similar future work.')
    cmd = [
        'python3', 'main.py', 'learn-log',
        pattern_key,
        kind,
        'persistent',
        'learnings-bridge',
        '0.90',
        trigger,
        lesson,
        action,
    ]
    if dry_run:
        return {'dry_run': True, 'cmd_preview': cmd[:6] + ['...']}
    proc = subprocess.run(
        cmd,
        cwd=str(SIA_DIR),
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    return {
        'returncode': proc.returncode,
        'stdout': proc.stdout.strip(),
        'stderr': proc.stderr.strip(),
    }


def main(argv: list[str]) -> int:
    dry_run = '--dry-run' in argv
    max_events = 20
    for arg in argv:
        if arg.startswith('--max='):
            max_events = int(arg.split('=', 1)[1])

    state = load_state()
    seen = set(state.get('seen_digests', []))
    processed = []

    for path in sorted(LEARNINGS_DIR.glob('*.md')):
        for entry in iter_entries(path):
            if entry['digest'] in seen:
                continue
            result = feed_sia(entry, dry_run=dry_run)
            row = {
                'ts': now_iso(),
                'dry_run': dry_run,
                'entry': entry,
                'result': result,
            }
            append_log(row)
            processed.append(row)
            if not dry_run:
                seen.add(entry['digest'])
            if len(processed) >= max_events:
                break
        if len(processed) >= max_events:
            break

    if not dry_run:
        state['seen_digests'] = sorted(seen)
        state['last_run'] = now_iso()
        save_state(state)

    print(json.dumps({'processed': len(processed), 'dry_run': dry_run, 'log': str(LOG_PATH)}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
