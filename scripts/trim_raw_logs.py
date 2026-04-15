#!/usr/bin/env python3
import argparse
from pathlib import Path


def trim_file(path: Path, tail: int):
    if not path.exists():
        return False
    lines = path.read_text(encoding='utf-8', errors='ignore').splitlines()
    if len(lines) <= tail:
        return False
    path.write_text('\n'.join(lines[-tail:]) + '\n', encoding='utf-8')
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tail', type=int, default=300)
    ap.add_argument('--file', action='append', default=[])
    args = ap.parse_args()

    changed = []
    for f in args.file:
        p = Path(f)
        # skip pinned/security/audit files by filename hint
        name = p.name.lower()
        if any(k in name for k in ['pinned', 'security', 'audit', 'failure']):
            continue
        if trim_file(p, args.tail):
            changed.append(str(p))
    print('\n'.join(changed))


if __name__ == '__main__':
    main()
